# thystips.proxmox.install

Installs Proxmox VE on Debian hosts: loads distribution-specific variables
and package facts, sets up the Proxmox (and optionally
Ceph) repositories, runs `dist-upgrade` when the repository configuration
changes and optional system upgrades, optionally pins the Proxmox default
kernel, computes the list of packages to install (`proxmox-ve`, iSCSI, KSM,
ZFS and Ceph packages as enabled, plus any user-specified extras) and
installs them, removes `os-prober` (pulled back in by PVE packages), then
re-asserts the repository configuration and removes the
subscription warning in the web UI.

This role is part of the [`thystips.proxmox`](https://git.thystips.cloud/ThysTips_org/ansible-collection-proxmox)
collection and is usually driven by the umbrella `proxmox` role
(`thystips.proxmox.proxmox`), but it can also be used standalone.

## Two-phase usage

Like the `cluster` role, this role is split in two phases so the umbrella
role can orchestrate other steps between them:

| `tasks_from` | What it does |
|--------------|--------------|
| `load.yml` | Loads `vars/debian-{{ ansible_facts['distribution_release'] }}.yml` (via `load_variables.yml`) and gathers package facts. |
| `packages.yml` | Repository setup, upgrades, kernel pinning and installation of the Proxmox VE packages. |

Running the role without `tasks_from` (i.e. `main.yml`) executes the full
flow: `load.yml` then `packages.yml`, which is the coherent standalone usage.

Under the umbrella, the phases are included separately so the cluster
pre-install configuration runs in between:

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
`pve_ceph_debian_component`) are provided in `vars/debian-*.yml`.

## Example

```yaml
- name: Install Proxmox VE (full standalone flow)
  ansible.builtin.include_role:
    name: thystips.proxmox.install
  vars:
    pve_run_system_upgrades: true
```
