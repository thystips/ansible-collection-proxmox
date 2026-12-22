# ansible-role-proxmox-cluster

Manage Proxmox VE clustering: pre-install assertions, inter-host root SSH trust,
`/etc/hosts` entries, cluster initialization (`pvecm create`), node joins
(`pvecm add`), and HA group management (`ha-manager`).

This role is part of the [`thystips.proxmox`](https://github.com/thystips/ansible-collection-proxmox)
collection. It usually runs via the `proxmox` umbrella role
(`thystips.proxmox.proxmox`) but also works standalone.

## Two-phase operation

The role exposes two phases via `tasks_from`:

- `pre_install.yml` — cluster-wide assertions (facts present, group size, host
  membership), root SSH key exchange and client/server SSH configuration
  between cluster hosts, and `/etc/hosts` management. This phase does **not**
  require Proxmox VE packages; the umbrella role runs it *before* installing
  them.
- `pve_cluster_config.yml` — creates the cluster on the initialization node,
  joins the remaining nodes (serially), and creates/updates HA groups. Requires
  Proxmox VE packages (`pvecm`, `ha-manager`, and the `proxmox_query` module)
  installed first. The umbrella role enforces this order; standalone users must
  install the packages before running this phase.

`tasks/main.yml` runs `pre_install.yml` then `pve_cluster_config.yml` (guarded by
`pve_cluster_enabled`), which is coherent only when Proxmox VE packages are
already present.

When `pve_cluster_enabled` and `pve_manage_ssh` (default `true`) are both
enabled, the initial root SSH key exchange reads every cluster host's public key
from `hostvars` in a single pass. All hosts in `pve_group` must therefore run in
the same play batch: do not use `serial` (smaller than the group) or `--limit`
to split the group on the initial run. `pre_install.yml` asserts this before
generating or authorizing any key. Once SSH trust exists, later `serial` plays
must adapt or disable `pve_manage_ssh` (`pve_manage_ssh: false` skips all SSH
key/config management, leaving it to you).

## Variables

| Variable | Type | Default | Description |
|----------|------|---------|-------------|
| `pve_group` | string | `proxmox` | Inventory group holding the PVE cluster hosts |
| `pve_cluster_enabled` | bool | `no` | Whether the hosts form a PVE cluster |
| `pve_cluster_clustername` | string | `{{ pve_group }}` | Name of the cluster to create (an existing cluster's name cannot be changed) |
| `pve_cluster_ha_groups` | list | `[]` | HA groups to create/update via `ha-manager` (run on the init node) |
| `pve_manage_hosts_enabled` | bool | `yes` | Manage `/etc/hosts` entries for cluster hosts |
| `pve_cluster_addr0` | string | auto (default IPv4/IPv6) | Primary corosync link address |
| `pve_cluster_addr1` | string | — (commented) | Secondary corosync link address |
| `pve_cluster_addr0_priority` | int | — (commented) | Priority of link 0 |
| `pve_cluster_addr1_priority` | int | — (commented) | Priority of link 1 |
| `pve_ssh_port` | int | `22` | SSH port used between cluster hosts |
| `pve_manage_ssh` | bool | `true` | Set up root SSH keys/config between cluster hosts (initial exchange requires all `pve_group` hosts in one play batch) |

## Example usage

```yaml
- hosts: proxmox
  tasks:
    - name: Form the Proxmox cluster
      ansible.builtin.include_role:
        name: thystips.proxmox.cluster
      vars:
        pve_cluster_enabled: true
        pve_cluster_clustername: production
```

Pre-install phase only (as the umbrella role runs it):

```yaml
- name: Cluster pre-install configuration (asserts, SSH, hosts)
  ansible.builtin.include_role:
    name: thystips.proxmox.cluster
    tasks_from: pre_install.yml
```

## License

GPL-3.0-or-later — see [LICENSE](../../LICENSE).
Upstream code remains available under the MIT license in [LICENSE-MIT](../../LICENSE-MIT); imported Apache-2.0 code is documented in [LICENSE_IMPORTS](../../LICENSE_IMPORTS).
