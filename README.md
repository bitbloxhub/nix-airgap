# nix-airgap

Transfer Nix builds to an air-gapped machine.

## Modes

### Trusted caches

`nix-airgap` transfers cached outputs and builds cache misses on the air-gapped host.
`cache.nixos.org` is trusted by default. Select caches with repeated `--trusted-cache`
flags or `TRUSTED_CACHES`; either replaces the default list.

The account running `nix-airgap` need not be a Nix `trusted-user`: it transfers only CA
paths, literal sources, evaluated `.drv` files, and outputs from selected caches.

### No trusted caches (“rebuild the world”)

`nix-airgap` transfers only flake inputs and FOD/CA dependencies, then builds the
remaining graph on the air-gapped host:

```sh
TRUSTED_CACHES='' nix run .#default -- INSTALLABLE SSH_HOST
```

### Trusted import

A trusted importing user can copy the complete closure directly over SSH or via
removable media with a `file://` binary cache:

```sh
nix build .#whatever
nix copy --to ssh://airgap .#whatever

# Or use removable media:
nix copy --to file:///mnt/usb/cache .#whatever

# On the air-gapped machine:
nix copy --from file:///mnt/usb/cache --no-check-sigs /nix/store/...-result
```

This trust model makes `nix-airgap` unnecessary.

## Targets

### SSH

```sh
nix run .#default -- INSTALLABLE SSH_HOST
```

`SSH_HOST` is passed to OpenSSH and the Nix `ssh-ng` store URL. Set `SSH_CONFIG` for
custom SSH settings; it is also exported through `NIX_SSHOPTS` for Nix store operations.

### Removable media

Export transfer material on the connected machine:

```sh
nix run .#default -- INSTALLABLE --export-media /mnt/usb/nix-airgap
```

Move and mount media on the air-gapped machine, then import and build:

```sh
nix run .#default -- --import-media /mnt/usb/nix-airgap
```

## Usage

Build the CLI with Nix:

```sh
nix run .#default -- INSTALLABLE SSH_HOST
```

Example:

```sh
SSH_CONFIG=./vm/ssh_config \
  nix run .#default -- .#demo airgap
```

`INSTALLABLE` may be a flake installable or a `.drv` path.
Remote builds do not create a result link by default. Persist one explicitly:

```sh
nix run .#default -- .#demo airgap \
  --remote-out-link /home/test/result
```

The command prints resulting store paths with `--print-out-paths`.

## Planning

Use `--dry-run` to plan locally without SSH, transfers, or builds:

```sh
nix run .#default -- .#demo airgap --dry-run
```

The plan reports trusted-cache, FOD, and remote-build frontiers:

- `--show-cache-frontier` lists each path and source cache.
- `--show-fod-frontier` lists each FOD with `valid ca` or `missing ca` metadata.
- `--show-build-frontier` lists derivations left for the remote machine.

Use them together when needed:

```sh
nix run .#default -- .#demo airgap --dry-run \
  --show-cache-frontier --show-fod-frontier --show-build-frontier
```

Configure caches with either repeated flags or an environment variable:

```sh
nix run .#default -- .#demo airgap \
  --trusted-cache https://cache.nixos.org \
  --trusted-cache https://example-cache.invalid

TRUSTED_CACHES='https://cache.nixos.org https://example-cache.invalid' \
  nix run .#default -- .#demo airgap
```

## Transfer model

The planner walks the derivation graph and checks configured caches via asynchronous,
bounded HTTP narinfo probes.

- Trusted-cache outputs and healthy FODs (`ca != null`) transfer in batch with `nix copy`.
- Broken FOD metadata (`ca = null`) uses bounded concurrent `nix store add` operations,
  reconstructing CA registration from `.drv` metadata and verifying each output path.
- The evaluated `.drv` graph and sources for remote-built DRVs transfer with `nix copy`;
  remote Nix builds the output.

The FOD workaround avoids forwarding untrusted cache signatures. It addresses the
Cachix metadata issue documented in
[cachix/cachix#740](https://github.com/cachix/cachix/issues/740).

## Development

Enter the flake development shell, then use uv:

```sh
nix develop
uv lock
uv run nix-airgap --help
```

The production package uses `uv2nix` and `pyproject-nix`. The default package is
also available as `.#airgap`.

The included `vm/` and `.#demo` are development fixtures for testing the transfer flow.

To exercise the demo from the client VM:

```sh
ssh -F ssh_config client
cd /work/vm
SSH_CONFIG=./ssh_config nix run .#default -- .#demo airgap --remote-out-link /tmp/demo
```

Then inspect the result on the air-gapped VM:

```sh
ssh -F ssh_config airgap
ls -l /tmp/demo
```

Test removable-media transfer with the shared VM directory:

```sh
ssh -F ssh_config client 'cd /work && nix-airgap .#demo --export-media /work/vm/media'
ssh -F ssh_config airgap 'nix-airgap --import-media /work/vm/media'
```

Checks:

```sh
nix flake check
python3 -m py_compile src/airgap/cli.py
```

### VMs

`nix/vm.nix` defines two VM pairs:

- `airgap` + `client`: the existing isolated build target and networked client.
- `proxy` + `server`: the user-proxy test pair. `proxy` has full internet access and runs Squid on port `3128`; SSH is forwarded to `13968` and Squid is exposed on host port `13966`. `server` is forwarded to `13967` and can reach the proxy through an explicit QEMU guest-forward at `10.0.2.100:13966`, while its firewall rejects other outbound traffic. `server` has only the `test` user, matching the other VMs. That user's login environment gets `http_proxy`/`https_proxy`; the system environment (including nix-daemon) does not.

Prepare shared SSH key from repository root:

```sh
chmod 600 vm/vm-key
```

Start each VM from `vm/`, in separate terminals. The VM launcher changes into a
temporary directory, so the config uses `$OLDPWD/..` to preserve the live repository share:

```sh
cd vm
nix run ..#nixosConfigurations.airgap.config.system.build.vm
```

```sh
cd vm
nix run ..#nixosConfigurations.client.config.system.build.vm
```

```sh
cd vm
nix run ..#nixosConfigurations.proxy.config.system.build.vm
```

```sh
cd vm
nix run ..#nixosConfigurations.server.config.system.build.vm
```

All 4 VMs use `useBootLoader = true` and a 20 GiB root image. `boot.growPartition`
expands the backing image's root partition and filesystem on first boot. Restart existing
VMs with the new build; delete old qcow files only if they predate the 20 GiB image.

The repository working tree is shared from `vm/..` through a raw 9p mount at
`/run/shared-raw`, then exposed at `/work` through `bindfs` as `test:users`.
Host ownership remains determined by the user launching the VM; no host UID is configured.

From `vm/`, connect using aliases in `ssh_config`:

```sh
ssh -F ssh_config airgap
ssh -F ssh_config client
ssh -F ssh_config proxy
ssh -F ssh_config server
```

#### Test the user-proxy/local-store workflow

Start `proxy` and `server` in separate terminals. The proxy VM has internet access and
runs Squid; the server VM can reach the proxy but its firewall rejects other outbound
traffic. On the server, only `test`'s login shell gets proxy variables—the system
environment used by nix-daemon does not.

Log in as `test` (from the host, in `vm/`):

```sh
ssh -F ssh_config server
```

Check the user environment and proxy path:

```sh
printf '%s\\n' "$http_proxy" "$https_proxy"
curl -I https://cache.nixos.org
```

The proxy URL should be `http://10.0.2.100:13966`. A request bypassing the proxy should
fail, confirming that the server cannot reach the network directly:

```sh
curl --noproxy '*' --connect-timeout 5 -I https://cache.nixos.org
```

From `test`'s shell, run nix-airgap against the server itself. The local store is a
user-owned staging store; with `localhost` plus `--local-store`, nix-airgap copies into
the normal daemon-backed store and builds directly, without SSH:

```sh
cd /work
mkdir -p "$HOME/nix-airgap-local-store"
nix-airgap .#default localhost \
  --local-store "local?root=$HOME/nix-airgap-local-store" \
  --show-cache-frontier --show-fod-frontier
```

This exercises cache probing with `test`'s proxy environment, cache-path downloads into
`local?root=...`, and the subsequent copy into the normal store. A `--dry-run` is useful
for checking the probe/frontier, but does not exercise the local-store downloads or
transfer.

The shared `airgap` SSH alias works from both host and client: host connections use
`127.0.0.1:13964`; client connections use the host gateway at `10.0.2.2:13964`.
