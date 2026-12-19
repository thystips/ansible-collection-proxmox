# `thystips.proxmox` Architecture

## Overview

`thystips.proxmox` (`0.0.1-alpha.1`) repackages the upstream
[`lae.proxmox`](https://galaxy.ansible.com/lae/proxmox) role into eight
specialized sub-roles. The entry point remains:

```yaml
- role: thystips.proxmox.proxmox
```

The `proxmox` umbrella role (`roles/proxmox/tasks/main.yml`) orchestrates the
eight sub-roles with `ansible.builtin.include_role`, keeping the `pve_*`
variables and existing playbooks unchanged.

## Umbrella orchestration

`roles/proxmox/tasks/main.yml` runs these steps in order:

1. `install` (`tasks_from: load.yml`): distribution variables and package facts.
2. `cluster` (`tasks_from: pre_install.yml`): assertions, root SSH trust, and `/etc/hosts` before package installation.
3. `install` (`tasks_from: packages.yml`): includes `repository`, upgrades the system if needed, pins the kernel, and installs `proxmox-ve`.
4. `pcie`: if `pve_pcie_passthrough_enabled | bool`.
5. `kernel`: `kernel_updates.yml`, then `ipmi_watchdog.yml` (if `pve_watchdog == 'ipmi'`), `zfs.yml` (if `pve_zfs_enabled | bool`), and `kernel_module_cleanup.yml`.
6. `cluster` (`tasks_from: pve_cluster_config.yml`): if `pve_cluster_enabled | bool`.
7. `ceph`: if `pve_ceph_enabled | bool` and `inventory_hostname in groups[pve_ceph_nodes]`.
8. `pve`: access (pools, roles, groups, users, tokens, ACLs), realms, storage/ZFS, `datacenter.cfg`, and metrics.
9. `ssl`: if `pve_ssl_private_key` and `pve_ssl_certificate` are defined.

`install` and `cluster` expose phases via `tasks_from` so the umbrella can run
cluster pre-installation between variable loading and package installation.
Without `tasks_from`, their `tasks/main.yml` runs the full flow.

## Specialized sub-roles

| Sub-role | Scope |
|---|---|
| `repository` | Proxmox VE and Ceph deb822 repositories, APT keys |
| `install` | PVE package installation, upgrades, kernel pinning, subscription warning removal |
| `cluster` | SSH/hosts pre-installation, cluster creation/join (`pvecm`), HA groups |
| `kernel` | Kernel updates, reboots, IPMI/NMI watchdog, ZFS module, module cleanup |
| `pcie` | PCIe passthrough (VFIO, IOMMU, GVT-g) |
| `ceph` | Ceph monitors/managers, OSDs, CRUSH rules, pools, CephFS |
| `pve` | API configuration: access/RBAC, realms, storage, `datacenter.cfg`, metrics |
| `ssl` | `pveproxy` TLS certificates |

Each sub-role has its own `defaults/main.yml` and works standalone. See
[roles.md](roles.md) for the detailed file inventory.

## Modules and handlers

- Python modules live in `plugins/modules/`, with the shared `pvesh` utility in
  `plugins/module_utils/pvesh.py`. Tasks call modules by FQCN
  (`thystips.proxmox.<module>`).
- Handlers are defined in the sub-roles that notify them (`cluster`, `kernel`,
  `pcie`, `ssl`). `roles/proxmox/handlers/main.yml` is intentionally empty:
  duplicates in the umbrella would shadow sub-role handlers depending on load
  order.

## Evolution rules

1. Each change targets one sub-role plus tests, without breaking umbrella orchestration.
2. The umbrella role remains a `lae.proxmox`-compatible entry point.
3. Public `pve_*` variables remain supported until a deprecation is announced.
