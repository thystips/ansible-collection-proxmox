# Collection Roles

`thystips.proxmox` (`0.0.1-alpha.2`) provides **9 roles**: the `proxmox`
umbrella role and eight sub-roles extracted from the monolithic `lae.proxmox`
role. The umbrella orchestrates the sub-roles with
`ansible.builtin.include_role`; each sub-role can also be used standalone.

## Umbrella role

| Role | Path | Description |
|---|---|---|
| `thystips.proxmox.proxmox` | `roles/proxmox/` | `lae.proxmox`-compatible entry point. `tasks/main.yml` includes the eight sub-roles in installation/configuration order; `defaults/main.yml` keeps the `pve_*` variables. `handlers/main.yml` is empty by design (handlers live in the sub-roles). |

## Extracted sub-roles

| Role | Scope | Main files | Modules used |
|---|---|---|---|
| `thystips.proxmox.repository` | Proxmox APT keys, PVE and Ceph deb822 repositories, `pve-enterprise` removal | `tasks/main.yml`, `defaults/main.yml`, `vars/debian-*.yml`, `files/` | — (`ansible.builtin.deb822_repository`, `ansible.builtin.copy`) |
| `thystips.proxmox.install` | Distribution variables, package facts, upgrades, kernel pinning, `proxmox-ve` and related package installation, subscription warning removal | `tasks/main.yml`, `load.yml`, `load_variables.yml`, `packages.yml`, `identify_needed_packages.yml`, `vars/debian-*.yml` | Includes `thystips.proxmox.repository` |
| `thystips.proxmox.cluster` | Pre-installation (assertions, inter-node root SSH, `/etc/hosts`), then cluster creation/join (`pvecm`) and HA groups (`ha-manager`) | `tasks/main.yml`, `pre_install.yml`, `asserts.yml`, `ssh_cluster_config.yml`, `hosts.yml`, `pve_cluster_config.yml`, `pve_add_node.yml`, `vars/`, `handlers/main.yml` | `thystips.proxmox.proxmox_query`, `ansible.posix.authorized_key` |
| `thystips.proxmox.kernel` | Kernel updates and conditional reboot, old kernel purge, IPMI/NMI watchdog, ZFS module and ZED notifications, module cleanup | `tasks/main.yml`, `kernel_updates.yml`, `ipmi_watchdog.yml`, `disable_nmi_watchdog.yml`, `zfs.yml`, `kernel_module_cleanup.yml`, `handlers/main.yml` | `thystips.proxmox.collect_kernel_info`, `community.general.modprobe` |
| `thystips.proxmox.pcie` | PCIe passthrough: VFIO, IOMMU, unsafe interrupts, GVT-g mediated devices, OVMF, driver blacklists | `tasks/main.yml`, `defaults/main.yml`, `handlers/main.yml` | — (`ansible.builtin.blockinfile`, handlers `Update GRUB` / `Update initramfs`) |
| `thystips.proxmox.ceph` | Ceph initialization (`pveceph init`), monitors/managers, OSDs, CRUSH rules, pools, MDS, CephFS and mounts | `tasks/main.yml`, `defaults/main.yml` | `thystips.proxmox.pve_ceph_volume`, `ansible.posix.mount` |
| `thystips.proxmox.pve` | PVE API configuration: access (pools, roles, groups, users, API tokens, ACLs), realms (`domains.cfg` and LDAP/AD sync), storage and ZFS volumes, `datacenter.cfg`, metric servers | `tasks/main.yml`, `access.yml`, `realms_config.yml`, `realms.yml`, `realms_sync.yml`, `storage.yml`, `datacenter.yml`, `metrics.yml` | `proxmox_query`, `proxmox_pool`, `proxmox_role`, `proxmox_group`, `proxmox_user`, `proxmox_user_token`, `proxmox_acl`, `proxmox_storage`, `proxmox_metric_server` (all FQCN `thystips.proxmox.*`), `community.general.zfs` |
| `thystips.proxmox.ssl` | `pveproxy` TLS certificate and private key (`/etc/ssl`, then `/etc/pve/local/`) | `tasks/main.yml`, `defaults/main.yml`, `handlers/main.yml` | — (handler `Restart pveproxy`) |

## Collection modules

Python modules live at the collection level in `plugins/modules/`:

| Module | Used by |
|---|---|
| `collect_kernel_info.py` | `kernel` |
| `proxmox_query.py` | `cluster`, `pve` |
| `proxmox_pool.py` | `pve` (`access.yml`) |
| `proxmox_role.py` | `pve` (`access.yml`) |
| `proxmox_group.py` | `pve` (`access.yml`) |
| `proxmox_user.py` | `pve` (`access.yml`) |
| `proxmox_user_token.py` | `pve` (`access.yml`) |
| `proxmox_acl.py` | `pve` (`access.yml`) |
| `proxmox_storage.py` | `pve` (`storage.yml`) |
| `proxmox_metric_server.py` | `pve` (`metrics.yml`) |
| `pve_ceph_volume.py` | `ceph` |

`plugins/module_utils/pvesh.py` provides the shared `pvesh` wrapper used by
`proxmox_*` modules via `ansible_collections.thystips.proxmox.plugins.module_utils.pvesh`.
