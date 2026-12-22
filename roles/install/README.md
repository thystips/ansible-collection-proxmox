# thystips.proxmox.install

Installs Proxmox VE on Debian hosts: loads distribution variables and package
facts, configures the Proxmox (and optionally Ceph) repositories, runs
`dist-upgrade` when repository configuration changes plus optional system
upgrades, optionally pins the Proxmox default kernel, computes and installs
packages (`proxmox-ve`, iSCSI, KSM, ZFS, and Ceph packages as enabled, plus
`pve_extra_packages`), removes `os-prober` (pulled back in by PVE packages),
re-asserts the repository configuration, and removes the web UI subscription
warning.

This role is part of the [`thystips.proxmox`](https://github.com/thystips/ansible-collection-proxmox)
collection. It usually runs via the `proxmox` umbrella role
(`thystips.proxmox.proxmox`) but also works standalone.

## Two-phase usage

Like `cluster`, this role exposes two phases so the umbrella role can run other
steps between them:

| `tasks_from` | What it does |
|--------------|--------------|
| `load.yml` | Loads `vars/debian-{{ ansible_facts['distribution_release'] }}.yml` (via `load_variables.yml`) and gathers package facts. |
| `packages.yml` | Repository setup, upgrades, kernel pinning, and Proxmox VE package installation. |

Running without `tasks_from` (`tasks/main.yml`) executes `load.yml` then
`packages.yml`, which is the standalone flow.

Under the umbrella, cluster pre-installation runs between the two phases:

```yaml
- name: Load installation variables
  ansible.builtin.include_role:
    name: thystips.proxmox.install
    tasks_from: load.yml

- name: Cluster pre-install configuration (asserts, SSH, hosts)
  ansible.builtin.include_role:
    name: thystips.proxmox.cluster
    tasks_from: pre_install.yml

- name: Install Proxmox VE packages
  ansible.builtin.include_role:
    name: thystips.proxmox.install
    tasks_from: packages.yml
```

## Variables

| Variable | Type | Default | Description |
|----------|------|---------|-------------|
| `pve_run_system_upgrades` | bool | `false` | Run a full `apt-get dist-upgrade` (system upgrades) before installing |
| `pve_run_proxmox_upgrades` | bool | `true` | Install PVE packages with `state: latest` instead of `present` |
| `pve_remove_subscription_warning` | bool | `true` | Remove the subscription check wrapper in the web UI |
| `pve_extra_packages` | list | `[]` | Extra packages to install alongside Proxmox VE |
| `pve_default_kernel_version` | string | _(unset)_ | Pin `proxmox-default-kernel` to this version via apt preferences |
| `pve_zfs_enabled` | bool | `no` | Stage ZFS packages (`zfsutils-linux`, `zfs-initramfs`, `zfs-zed`) |
| `pve_ceph_enabled` | bool | `false` | Stage Ceph packages and enable the Ceph repository (see `thystips.proxmox.repository`) |
| `pve_cluster_addr0` | string | auto (default IPv4/IPv6, else `''`) | Primary cluster address exposed as a host fact by `load.yml` |

Distribution-specific keys (`pve_ceph_default_version`,
`pve_ceph_debian_component`) come from `vars/debian-*.yml`.

## Example

```yaml
- name: Install Proxmox VE (full standalone flow)
  ansible.builtin.include_role:
    name: thystips.proxmox.install
  vars:
    pve_run_system_upgrades: true
```

## License

GPL-3.0-or-later — see [LICENSE](../../LICENSE).
Upstream code remains available under the MIT license in [LICENSE-MIT](../../LICENSE-MIT); imported Apache-2.0 code is documented in [LICENSE_IMPORTS](../../LICENSE_IMPORTS).
