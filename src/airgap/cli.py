#!/usr/bin/env python3
"""Copy an installable's closure to an air-gapped Nix machine."""

from __future__ import annotations

import argparse
import asyncio
import json
import logging
import os
import shlex
import subprocess
import sys
import tempfile
import time
from collections.abc import Iterable
from pathlib import Path
from typing import cast
from urllib.parse import parse_qs

import httpx

logger = logging.getLogger(__name__)


def run(*args: str, stdin: str | None = None, quiet: bool = False) -> str:
	command = (
		[args[0], "--extra-experimental-features", "nix-command flakes", *args[1:]]
		if args[0] == "nix"
		else list(args)
	)
	result = subprocess.run(
		command,
		check=True,
		input=stdin,
		text=True,
		stdout=subprocess.PIPE,
		stderr=subprocess.DEVNULL if quiet else None,
	)
	return result.stdout


CACHE_PROBE_CONCURRENCY = 32
FOD_ADD_CONCURRENCY = 8


def unique(values: Iterable[str]) -> list[str]:
	return sorted(set(values))


async def probe_batch(paths: list[str], caches: list[str]) -> dict[str, str | None]:
	limits = httpx.Limits(
		max_connections=CACHE_PROBE_CONCURRENCY,
		max_keepalive_connections=CACHE_PROBE_CONCURRENCY,
	)
	timeout = httpx.Timeout(15.0)
	semaphore = asyncio.Semaphore(CACHE_PROBE_CONCURRENCY)

	async with httpx.AsyncClient(limits=limits, timeout=timeout) as client:

		async def probe(path: str, cache: str) -> tuple[str, str, bool]:
			async with semaphore:
				store_hash = Path(path).name.split("-", 1)[0]
				url = f"{cache.rstrip('/')}/{store_hash}.narinfo"
				logger.debug("Probing %s", url)
				try:
					response = await client.get(url, follow_redirects=True)
					logger.debug("Probe response %s: HTTP %s", url, response.status_code)
					return path, cache, response.status_code == 200
				except httpx.HTTPError as error:
					logger.debug("Probe failed %s: %s", url, error)
					return path, cache, False

		logger.debug("Starting cache probe batch: %d paths, %d caches", len(paths), len(caches))
		started = time.perf_counter()
		probes = await asyncio.gather(*(probe(path, cache) for path in paths for cache in caches))
		logger.debug("Finished cache probe batch in %.2fs", time.perf_counter() - started)
	available = {(path, cache): found for path, cache, found in probes}
	return {
		path: next(
			(cache for cache in caches if available[(path, cache)]),
			None,
		)
		for path in paths
	}


def local_store_root(store: str) -> Path:
	if not store.startswith("local?") or "#" in store:
		raise ValueError("--local-store must be local?root=<absolute-path>")
	params = parse_qs(store.removeprefix("local?"), keep_blank_values=True, strict_parsing=True)
	if set(params) != {"root"} or len(params["root"]) != 1:
		raise ValueError("--local-store must be local?root=<absolute-path>")
	root = Path(params["root"][0]).expanduser()
	if not root.is_absolute():
		raise ValueError("--local-store root must be an absolute path")
	return root


async def add_fods(
	fods: list[str],
	fod_specs: dict[str, tuple[str, str, str]],
	remote_store: str | None,
	source_store_root: Path | None = None,
) -> None:
	semaphore = asyncio.Semaphore(FOD_ADD_CONCURRENCY)

	async def add_fod(fod: str) -> None:
		mode, hash_algo, name = fod_specs[fod]
		physical_path = (
			source_store_root / "nix" / "store" / Path(fod).name if source_store_root else Path(fod)
		)
		command = [
			"nix",
			"--extra-experimental-features",
			"nix-command flakes",
			"store",
			"add",
		]
		if remote_store:
			command.extend(["--store", remote_store])
		command.extend(
			["--mode", mode, "--hash-algo", hash_algo, "--name", name, str(physical_path)]
		)
		async with semaphore:
			process = await asyncio.create_subprocess_exec(
				*command,
				stdout=asyncio.subprocess.PIPE,
			)
			stdout, _ = await process.communicate()
		if process.returncode != 0:
			raise RuntimeError(f"FOD add failed: {fod}")
		added = stdout.decode().strip()
		if added != fod:
			raise RuntimeError(f"FOD path mismatch: expected {fod}, got {added}")

	await asyncio.gather(*(add_fod(fod) for fod in fods))


def fod_metadata(fods: list[str], store: str | None = None) -> dict[str, dict[str, object] | None]:
	if not fods:
		return {}
	return cast(
		dict[str, dict[str, object] | None],
		json.loads(
			run(
				"nix",
				"path-info",
				*(["--store", store] if store else []),
				"--json",
				"--json-format",
				"1",
				*fods,
			)
		),
	)


def split_fods_by_metadata(
	metadata: dict[str, dict[str, object] | None],
) -> tuple[list[str], list[str]]:
	missing = [fod for fod, info in metadata.items() if info is None]
	if missing:
		raise RuntimeError("FOD metadata missing after local realization: " + ", ".join(missing))
	copyable = [
		fod for fod, info in metadata.items() if info is not None and info.get("ca") is not None
	]
	broken = [fod for fod, info in metadata.items() if info is not None and info.get("ca") is None]
	return copyable, broken


def copy_paths(
	paths: list[str],
	*,
	target: str | None = None,
	source: str | None = None,
	no_recursive: bool = False,
	no_check_sigs: bool = False,
) -> None:
	if not paths:
		return
	run(
		"nix",
		"copy",
		*(["--no-recursive"] if no_recursive else []),
		*(["--no-check-sigs"] if no_check_sigs else []),
		*(["--from", source] if source else []),
		*(["--to", target] if target else []),
		"--stdin",
		stdin="\n".join(paths) + "\n",
	)


def copy_paths_to_media(paths: list[str], media_cache: Path) -> None:
	copy_paths(
		paths,
		target=f"file://{media_cache}",
		no_check_sigs=True,
	)


def export_media(
	media: str,
	drv: str,
	fod_drvs: list[str],
	fods: list[str],
	cache_frontier: list[str],
	source_closure: set[str],
	tmp: Path,
) -> None:
	media_path = Path(media).resolve()
	if media_path.exists():
		if not media_path.is_dir():
			raise RuntimeError(f"media target is not a directory: {media_path}")
		if any(media_path.iterdir()):
			raise RuntimeError(f"media target is not empty: {media_path}")
	else:
		media_path.mkdir(parents=True)
	media_cache = media_path / "cache"
	media_cache.mkdir()
	if fod_drvs:
		print("==> Realising FODs locally")
		run(
			"nix",
			"build",
			"--out-link",
			str(tmp / "fod-root"),
			*(f"{fod_drv}^*" for fod_drv in fod_drvs),
		)
	if fods:
		print("==> Exporting FODs")
		copy_paths_to_media(fods, media_cache)
	for cache in unique([line.split("\t", 1)[0] for line in cache_frontier]):
		paths = [line.split("\t", 1)[1] for line in cache_frontier if line.startswith(f"{cache}\t")]
		if paths:
			print(f"==> Exporting trusted-cache frontier: {cache}")
			copy_paths(paths, source=cache, target=f"file://{media_cache}")
	print("==> Exporting derivation/source closure")
	copy_paths_to_media(unique(list(source_closure)), media_cache)
	manifest = {
		"format": 1,
		"root_drv": drv,
		"paths": unique(
			[
				*source_closure,
				*fods,
				*(line.split("\t", 1)[1] for line in cache_frontier),
			]
		),
	}
	(media_path / "manifest.json").write_text(
		json.dumps(manifest, indent=2, sort_keys=True) + "\n",
	)
	print(f"==> Media export complete: {media_path}")


def import_media(media: str) -> None:
	media_path = Path(media).resolve()
	manifest_path = media_path / "manifest.json"
	media_cache = media_path / "cache"
	if not manifest_path.is_file():
		raise RuntimeError(f"media manifest missing: {manifest_path}")
	if not media_cache.is_dir():
		raise RuntimeError(f"media cache missing: {media_cache}")
	manifest = json.loads(manifest_path.read_text())
	if manifest.get("format") != 1:
		raise RuntimeError("unsupported media manifest format")
	root_drv = manifest.get("root_drv")
	paths = manifest.get("paths")
	if (
		not isinstance(root_drv, str)
		or not root_drv.startswith("/nix/store/")
		or not isinstance(paths, list)
		or not all(isinstance(path, str) and path.startswith("/nix/store/") for path in paths)
	):
		raise RuntimeError("invalid media manifest")
	print("==> Importing media store paths")
	copy_paths(paths, source=f"file://{media_cache}")
	print("==> Building on air-gapped machine")
	result = run("nix", "build", "--no-substitute", "--no-link", f"{root_drv}^*")
	print(result, end="")


def _main() -> None:
	parser = argparse.ArgumentParser(description=__doc__)
	parser.add_argument("installable", nargs="?")
	parser.add_argument("ssh_host", nargs="?")
	media_group = parser.add_mutually_exclusive_group()
	media_group.add_argument("--export-media", metavar="PATH")
	media_group.add_argument("--import-media", metavar="PATH")
	parser.add_argument(
		"--local-store",
		metavar="STORE-URL",
		default=None,
		help="Optional source store for connected-side downloads, e.g. local?root=/path",
	)
	parser.add_argument(
		"--trusted-cache",
		action="append",
		dest="trusted_caches",
		default=None,
		help="Trusted binary cache URL; repeat for multiple caches",
	)
	parser.add_argument(
		"--remote-out-link",
		default=None,
		help="Persistent remote result symlink path; omit for no-link",
	)
	parser.add_argument(
		"--show-build-frontier",
		action="store_true",
		help="Print derivations the remote build must realize",
	)
	parser.add_argument(
		"--show-fod-frontier",
		action="store_true",
		help="Print FOD paths in the transfer frontier",
	)
	parser.add_argument(
		"--show-cache-frontier",
		action="store_true",
		help="Print cache paths in the transfer frontier",
	)
	parser.add_argument(
		"--dry-run",
		action="store_true",
		help="Plan transfer without realizing, copying, or building",
	)
	parser.add_argument(
		"--verbose",
		action="store_true",
		help="Log cache probe URLs, responses, and failures",
	)
	args = parser.parse_args()
	if args.export_media and (not args.installable or args.ssh_host):
		parser.error("--export-media requires INSTALLABLE and no SSH_HOST")
	if args.import_media and (args.installable or args.ssh_host):
		parser.error("--import-media takes no INSTALLABLE or SSH_HOST")
	if args.local_store and (args.export_media or args.import_media):
		parser.error("--local-store is not supported with media mode")
	try:
		source_store_root = local_store_root(args.local_store) if args.local_store else None
	except ValueError as error:
		parser.error(str(error))
	if (
		not args.export_media
		and not args.import_media
		and (not args.installable or not args.ssh_host)
	):
		parser.error("INSTALLABLE and SSH_HOST required unless using media mode")
	logging.basicConfig(
		level=logging.WARNING,
		format="%(levelname)s: %(message)s",
	)
	logger.setLevel(logging.DEBUG if args.verbose else logging.WARNING)
	trusted_caches = (
		args.trusted_caches
		if args.trusted_caches is not None
		else shlex.split(os.environ.get("TRUSTED_CACHES", "https://cache.nixos.org"))
	)
	if args.import_media:
		import_media(args.import_media)
		return
	ssh_command = ["ssh"]
	if ssh_config := os.environ.get("SSH_CONFIG"):
		ssh_config = str(Path(ssh_config).resolve())
		ssh_command.extend(["-F", ssh_config])
		os.environ["NIX_SSHOPTS"] = f"-F {ssh_config}"
	local_target = args.local_store is not None and args.ssh_host == "localhost"
	remote_store = f"ssh-ng://{args.ssh_host}" if args.ssh_host and not local_target else None
	if args.ssh_host and not local_target:
		ssh_command.append(args.ssh_host)

	with tempfile.TemporaryDirectory(prefix="nix-airgap-") as tmp_name:
		tmp = Path(tmp_name)
		if not args.dry_run and not args.export_media and not local_target:
			print("==> Checking SSH")
			subprocess.run([*ssh_command, "true"], check=True)

		print("==> Evaluating")
		store_args = ["--store", args.local_store] if args.local_store else []
		if args.local_store and args.installable.endswith(".drv"):
			copy_paths([args.installable], target=args.local_store)
		derivations = json.loads(
			run("nix", *store_args, "derivation", "show", "-r", args.installable)
		)["derivations"]
		drv = (
			args.installable
			if args.installable.endswith(".drv")
			else run("nix", *store_args, "path-info", "--derivation", args.installable).strip()
		)
		root = Path(drv).name
		print(f"    drv: {drv}")

		print("==> Planning cache/FOD frontiers")
		queue = [(root, output) for output in derivations[root]["outputs"]]
		plan: set[tuple[str, str, str]] = set()
		build_drvs = {drv}
		fod_specs: dict[str, tuple[str, str, str]] = {}
		seen: set[tuple[str, str]] = set()

		while queue:
			batch = []
			while queue:
				node, output = queue.pop()
				if (node, output) in seen:
					continue
				seen.add((node, output))
				data = derivations[node]
				path = data.get("env", {}).get(output)
				if path:
					batch.append((node, output, data, path))
			cache_results = asyncio.run(
				probe_batch(
					[path for _, _, _, path in batch],
					trusted_caches,
				)
			)
			for node, output, data, path in batch:
				cache = cache_results[path]
				if cache:
					plan.add(("cache", cache, path))
					continue
				if data.get("outputs", {}).get(output, {}).get("hash") is not None:
					output_data = data["outputs"][output]
					hash_algo = output_data["hash"].split("-", 1)[0]
					fod_specs[path] = (
						output_data.get("method", "flat"),
						hash_algo,
						data["name"],
					)
					plan.add(("fod", f"/nix/store/{node}", path))
					continue
				build_drv = f"/nix/store/{node}"
				build_drvs.add(build_drv)
				for input_drv, input_data in data.get("inputs", {}).get("drvs", {}).items():
					queue.extend(
						(Path(input_drv).name, input_output)
						for input_output in input_data["outputs"]
					)
		cache_frontier = unique(
			[f"{cache}\t{path}" for kind, cache, path in plan if kind == "cache"]
		)
		fod_frontier = unique([f"{drv}\t{path}" for kind, drv, path in plan if kind == "fod"])
		fod_drvs = unique([line.split("\t", 1)[0] for line in fod_frontier])
		fods = unique([line.split("\t", 1)[1] for line in fod_frontier])
		# Transfer every derivation in the recursive evaluation graph. The
		# remote builder needs input .drv files even when their outputs come
		# from a trusted cache.
		source_inputs = unique(
			f"/nix/store/{source}"
			for data in derivations.values()
			for source in data.get("inputs", {}).get("srcs", [])
		)
		source_closure = {f"/nix/store/{node}" for node in derivations}
		if source_inputs:
			source_closure.update(
				run("nix", *store_args, "path-info", "--recursive", *source_inputs).splitlines()
			)

		print("==> Transfer plan")
		print(f"    trusted-cache frontier: {len(cache_frontier)} paths")
		print(f"    FOD frontier: {len(fods)} paths")
		print(f"    remote build frontier: {len(build_drvs)} derivations")
		if args.show_fod_frontier and args.dry_run:
			print("    FOD paths:")
			for fod in fods:
				print(f"      {'not realized':<10} {fod}")
		if args.show_cache_frontier:
			print("    cache paths:")
			cache_width = max(
				(len(entry.split("\t", 1)[0]) for entry in cache_frontier),
				default=0,
			)
			for entry in cache_frontier:
				cache, path = entry.split("\t", 1)
				print(f"      {cache:<{cache_width}} {path}")
		if args.show_build_frontier:
			print("    derivations:")
			for build_drv in sorted(build_drvs):
				print(f"      {build_drv}")

		if args.dry_run:
			print("==> Dry run: no paths transferred or built")
			return
		if args.export_media:
			export_media(
				args.export_media,
				drv,
				fod_drvs,
				fods,
				cache_frontier,
				source_closure,
				tmp,
			)
			return

		if fod_drvs:
			print("==> Realising FODs locally")
			run(
				"nix",
				"build",
				*(["--store", args.local_store] if args.local_store else []),
				"--out-link",
				str(tmp / "fod-root"),
				*(f"{fod_drv}^*" for fod_drv in fod_drvs),
			)
		if fods:
			fod_info = fod_metadata(fods, args.local_store)
			copyable_fods, broken_fods = split_fods_by_metadata(fod_info)
			if args.show_fod_frontier:
				print("    FOD paths:")
				for fod in fods:
					info = fod_info[fod]
					status = (
						"valid ca" if info is not None and info["ca"] is not None else "missing ca"
					)
					print(f"      {status:<10} {fod}")
			if copyable_fods:
				print("==> Copying FODs")
				copy_paths(
					copyable_fods,
					target=remote_store,
					source=args.local_store,
					no_recursive=True,
				)

			if broken_fods:
				# Don't nix copy broken FODs: local metadata may carry an
				# untrusted signature and ca = null. Re-add bytes to remote
				# store from .drv content-addressing metadata instead.
				print("==> Adding broken FODs to remote store")
				asyncio.run(
					add_fods(
						broken_fods,
						fod_specs,
						remote_store,
						source_store_root,
					)
				)
		for cache in unique([line.split("\t", 1)[0] for line in cache_frontier]):
			paths = [
				line.split("\t", 1)[1] for line in cache_frontier if line.startswith(f"{cache}\t")
			]
			if paths:
				print(f"==> Copying trusted-cache frontier: {cache}")
				if args.local_store:
					copy_paths(paths, source=cache, target=args.local_store)
					copy_paths(paths, source=args.local_store, target=remote_store)
				else:
					copy_paths(paths, source=cache, target=remote_store)

		print("==> Copying derivation/source closure")
		copy_paths(
			unique(list(source_closure)),
			target=remote_store,
			source=args.local_store,
			no_recursive=True,
		)

		print("==> Building on airgapped machine")
		build_flags = (
			["--out-link", args.remote_out_link] if args.remote_out_link else ["--no-link"]
		)
		if local_target:
			result = run(
				"nix",
				"build",
				"--no-substitute",
				"--print-out-paths",
				*build_flags,
				f"{drv}^*",
			)
		else:
			remote_build_flags = (
				["--out-link", shlex.quote(args.remote_out_link)]
				if args.remote_out_link
				else ["--no-link"]
			)
			result = subprocess.run(
				[
					*ssh_command,
					"nix",
					"--extra-experimental-features",
					shlex.quote("nix-command flakes"),
					"build",
					"--no-substitute",
					"--print-out-paths",
					*remote_build_flags,
					f"{drv}^*",
				],
				check=True,
				text=True,
				stdout=subprocess.PIPE,
			)
			result = result.stdout
		print(result, end="")


def main() -> None:
	try:
		_main()
	except (RuntimeError, subprocess.CalledProcessError) as error:
		if isinstance(error, subprocess.CalledProcessError):
			message = f"command failed with exit status {error.returncode}"
			status = error.returncode
		else:
			message = str(error)
			status = 1
		print(f"error: {message}", file=sys.stderr)
		raise SystemExit(status) from None


if __name__ == "__main__":
	main()
