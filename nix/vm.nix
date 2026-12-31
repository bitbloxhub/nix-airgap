{
  inputs,
  self,
  ...
}:
{
  flake.nixosConfigurations = {
    airgap = inputs.nixpkgs.lib.nixosSystem {
      modules = [
        (
          {
            lib,
            pkgs,
            ...
          }:
          {
            environment.systemPackages = with pkgs; [
              bindfs
              git
              jq
              self.packages.x86_64-linux.default
            ];
            networking.hostName = "airgap";
            nix.settings = {
              substituters = lib.mkForce [ ];
              trusted-public-keys = lib.mkForce [
                "cache.nixos.org-1:6NCHdD59X431o0gWypbMrAURkbJ16ZPMQFGspcDShjY="
              ];
              trusted-users = lib.mkForce [ "root" ];
            };
            security.sudo.wheelNeedsPassword = false;
            services.openssh = {
              enable = true;
              settings = {
                PasswordAuthentication = false;
                PermitRootLogin = "no";
              };
            };
            system.stateVersion = "26.05";
            users.users.test = {
              extraGroups = [ "wheel" ];
              isNormalUser = true;
              openssh.authorizedKeys.keyFiles = [
                ../vm/vm-key.pub
              ];
            };
            virtualisation.vmVariant = {
              boot.growPartition = true;
              fileSystems."/".autoResize = true;
              systemd.services.shared-user = {
                after = [ "run-shared\\x2draw.mount" ];
                requires = [ "run-shared\\x2draw.mount" ];
                serviceConfig = {
                  ExecStart = [
                    "${pkgs.coreutils}/bin/mkdir -p /work"
                    "${pkgs.bindfs}/bin/bindfs --force-user=test --force-group=users /run/shared-raw /work"
                  ];
                  ExecStop = "${pkgs.fuse3}/bin/fusermount3 -u /work";
                  RemainAfterExit = true;
                  Type = "oneshot";
                };
                wantedBy = [ "multi-user.target" ];
              };
              virtualisation = {
                diskSize = 20 * 1024; # MiB, 20 GiB
                fileSystems."/".autoResize = true;
                forwardPorts = [
                  {
                    from = "host";
                    guest.port = 22;
                    host = {
                      address = "0.0.0.0";
                      port = 13964;
                    };
                  }
                ];
                graphics = false;
                # Actually isolate the guest.
                restrictNetwork = true;
                # Live working tree; run the VM from the vm/ directory.
                sharedDirectories."shared-raw" = {
                  securityModel = "none";
                  source = "$OLDPWD/..";
                  target = "/run/shared-raw";
                };
                # IMPORTANT: don't expose the host's /nix/store to the guest.
                useBootLoader = true;
              };
            };
          }
        )
      ];
      system = "x86_64-linux";
    };
    client = inputs.nixpkgs.lib.nixosSystem {
      modules = [
        (
          {
            lib,
            pkgs,
            ...
          }:
          {
            boot.growPartition = true;
            environment.systemPackages = with pkgs; [
              bindfs
              git
              jq
              self.packages.x86_64-linux.default
            ];
            fileSystems."/".autoResize = true;
            networking.hostName = "client";
            nix.settings = {
              experimental-features = [
                "nix-command"
                "flakes"
              ];
              substituters = lib.mkForce [
                "https://cache.nixos.org"
              ];
              trusted-public-keys = lib.mkForce [
                "cache.nixos.org-1:6NCHdD59X431o0gWypbMrAURkbJ16ZPMQFGspcDShjY="
              ];
              trusted-users = lib.mkForce [ "root" ];
            };
            security.sudo.wheelNeedsPassword = false;
            services.openssh = {
              enable = true;
              settings = {
                PasswordAuthentication = false;
                PermitRootLogin = "no";
              };
            };
            system.stateVersion = "26.05";
            users.users.test = {
              extraGroups = [ "wheel" ];
              isNormalUser = true;
              openssh.authorizedKeys.keyFiles = [
                ../vm/vm-key.pub
              ];
            };
            virtualisation.vmVariant = {
              boot.growPartition = true;
              fileSystems."/".autoResize = true;
              systemd.services.shared-user = {
                after = [ "run-shared\\x2draw.mount" ];
                requires = [ "run-shared\\x2draw.mount" ];
                serviceConfig = {
                  ExecStart = [
                    "${pkgs.coreutils}/bin/mkdir -p /work"
                    "${pkgs.bindfs}/bin/bindfs --force-user=test --force-group=users /run/shared-raw /work"
                  ];
                  ExecStop = "${pkgs.fuse3}/bin/fusermount3 -u /work";
                  RemainAfterExit = true;
                  Type = "oneshot";
                };
                wantedBy = [ "multi-user.target" ];
              };
              virtualisation = {
                diskSize = 20 * 1024; # MiB, 20 GiB
                fileSystems."/".autoResize = true;
                forwardPorts = [
                  {
                    from = "host";
                    guest.port = 22;
                    host = {
                      address = "127.0.0.1";
                      port = 13965;
                    };
                  }
                ];
                graphics = false;
                # Client needs unrestricted network access.
                restrictNetwork = false;
                # Live working tree; run the VM from the vm/ directory.
                sharedDirectories."shared-raw" = {
                  securityModel = "none";
                  source = "$OLDPWD/..";
                  target = "/run/shared-raw";
                };
                # IMPORTANT: don't expose the host's /nix/store to the guest.
                useBootLoader = true;
              };
            };
          }
        )
      ];
      system = "x86_64-linux";
    };
    proxy = inputs.nixpkgs.lib.nixosSystem {
      modules = [
        (
          {
            lib,
            pkgs,
            ...
          }:
          {
            boot.growPartition = true;
            environment.systemPackages = with pkgs; [
              bindfs
              git
              jq
              self.packages.x86_64-linux.default
            ];
            fileSystems."/".autoResize = true;
            networking = {
              firewall.allowedTCPPorts = [ 3128 ];
              hostName = "proxy";
            };
            nix.settings = {
              experimental-features = [
                "nix-command"
                "flakes"
              ];
              substituters = lib.mkForce [
                "https://cache.nixos.org"
              ];
              trusted-public-keys = lib.mkForce [
                "cache.nixos.org-1:6NCHdD59X431o0gWypbMrAURkbJ16ZPMQFGspcDShjY="
              ];
              trusted-users = lib.mkForce [ "root" ];
            };
            security.sudo.wheelNeedsPassword = false;
            services = {
              openssh = {
                enable = true;
                settings = {
                  PasswordAuthentication = false;
                  PermitRootLogin = "no";
                };
              };
              squid = {
                enable = true;
                # Default config allows RFC1918 clients, including the server VM.
                # Use a normal upstream resolver; Squid doesn't use the
                # systemd-resolved stub in the guest's resolv.conf.
                extraConfig = "dns_nameservers 1.1.1.1";
              };
            };
            system.stateVersion = "26.05";
            users.users.test = {
              extraGroups = [ "wheel" ];
              isNormalUser = true;
              openssh.authorizedKeys.keyFiles = [
                ../vm/vm-key.pub
              ];
            };
            virtualisation.vmVariant = {
              boot.growPartition = true;
              fileSystems."/".autoResize = true;
              systemd.services.shared-user = {
                after = [ "run-shared\\x2draw.mount" ];
                requires = [ "run-shared\\x2draw.mount" ];
                serviceConfig = {
                  ExecStart = [
                    "${pkgs.coreutils}/bin/mkdir -p /work"
                    "${pkgs.bindfs}/bin/bindfs --force-user=test --force-group=users /run/shared-raw /work"
                  ];
                  ExecStop = "${pkgs.fuse3}/bin/fusermount3 -u /work";
                  RemainAfterExit = true;
                  Type = "oneshot";
                };
                wantedBy = [ "multi-user.target" ];
              };
              virtualisation = {
                diskSize = 20 * 1024; # MiB, 20 GiB
                fileSystems."/".autoResize = true;
                forwardPorts = [
                  {
                    from = "host";
                    guest.port = 22;
                    host = {
                      address = "127.0.0.1";
                      port = 13968;
                    };
                  }
                  {
                    from = "host";
                    guest.port = 3128;
                    host = {
                      address = "127.0.0.1";
                      port = 13966;
                    };
                  }
                ];
                graphics = false;
                # Proxy VM needs unrestricted network access to reach upstream caches.
                restrictNetwork = false;
                # Live working tree; run the VM from the vm/ directory.
                sharedDirectories."shared-raw" = {
                  securityModel = "none";
                  source = "$OLDPWD/..";
                  target = "/run/shared-raw";
                };
                # IMPORTANT: don't expose the host's /nix/store to the guest.
                useBootLoader = true;
              };
            };
          }
        )
      ];
      system = "x86_64-linux";
    };
    server = inputs.nixpkgs.lib.nixosSystem {
      modules = [
        (
          {
            lib,
            pkgs,
            ...
          }:
          {
            boot.growPartition = true;
            environment.systemPackages = with pkgs; [
              bindfs
              git
              jq
              self.packages.x86_64-linux.default
            ];
            fileSystems."/".autoResize = true;
            networking = {
              enableIPv6 = false;
              firewall.extraCommands = ''
                iptables -I OUTPUT 1 -o lo -j ACCEPT
                iptables -I OUTPUT 2 -d 10.0.2.100 -p tcp --dport 13966 -j ACCEPT
                iptables -I OUTPUT 3 -m conntrack --ctstate ESTABLISHED,RELATED -j ACCEPT
                iptables -I OUTPUT 4 -j REJECT
              '';
              hostName = "server";
            };
            nix.settings = {
              experimental-features = [
                "nix-command"
                "flakes"
              ];
              substituters = lib.mkForce [
                "https://cache.nixos.org"
              ];
              trusted-public-keys = lib.mkForce [
                "cache.nixos.org-1:6NCHdD59X431o0gWypbMrAURkbJ16ZPMQFGspcDShjY="
              ];
              trusted-users = lib.mkForce [ "root" ];
            };
            programs.bash.loginShellInit = ''
              if [ "$USER" = test ]; then
                export http_proxy=http://10.0.2.100:13966
                export https_proxy=http://10.0.2.100:13966
                export HTTP_PROXY="$http_proxy"
                export HTTPS_PROXY="$https_proxy"
              fi
            '';
            security.sudo.wheelNeedsPassword = false;
            services.openssh = {
              enable = true;
              settings = {
                PasswordAuthentication = false;
                PermitRootLogin = "no";
              };
            };
            system.stateVersion = "26.05";
            users.users.test = {
              extraGroups = [ "wheel" ];
              isNormalUser = true;
              openssh.authorizedKeys.keyFiles = [ ../vm/vm-key.pub ];
            };
            virtualisation.vmVariant = {
              boot.growPartition = true;
              systemd.services.shared-user = {
                after = [ "run-shared\\x2draw.mount" ];
                requires = [ "run-shared\\x2draw.mount" ];
                serviceConfig = {
                  ExecStart = [
                    "${pkgs.coreutils}/bin/mkdir -p /work"
                    "${pkgs.bindfs}/bin/bindfs --force-user=test --force-group=users /run/shared-raw /work"
                  ];
                  ExecStop = "${pkgs.fuse3}/bin/fusermount3 -u /work";
                  RemainAfterExit = true;
                  Type = "oneshot";
                };
                wantedBy = [ "multi-user.target" ];
              };
              virtualisation = {
                diskSize = 20 * 1024; # MiB, 20 GiB
                fileSystems."/".autoResize = true;
                forwardPorts = [
                  {
                    from = "host";
                    guest.port = 22;
                    host = {
                      address = "127.0.0.1";
                      port = 13967;
                    };
                  }
                  {
                    from = "guest";
                    guest = {
                      address = "10.0.2.100";
                      port = 13966;
                    };
                    host = {
                      address = "127.0.0.1";
                      port = 13966;
                    };
                  }
                ];
                graphics = false;
                # Server may reach only the host-forwarded proxy (enforced by guest firewall).
                restrictNetwork = false;
                # Live working tree; run the VM from the vm/ directory.
                sharedDirectories."shared-raw" = {
                  securityModel = "none";
                  source = "$OLDPWD/..";
                  target = "/run/shared-raw";
                };
                # IMPORTANT: don't expose the host's /nix/store to the guest.
                useBootLoader = true;
              };
            };
          }
        )
      ];
      system = "x86_64-linux";
    };
  };
}
