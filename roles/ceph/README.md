# ansible-role-proxmox-ceph

Manage Proxmox VE Ceph integration: cluster initialization (`pveceph init`),
monitor/manager creation, OSD provisioning (via the collection's
`pve_ceph_volume` module), CRUSH rules, pools, MDS servers, Ceph filesystems,
and CephFS mounts.

This role is part of the [`thystips.proxmox`](https://github.com/thystips/ansible-collection-proxmox)
collection. It usually runs via the `proxmox` umbrella role
(`thystips.proxmox.proxmox`) but also works standalone.

## Requirements

The control node requires these collections:

- `community.general`
- `ansible.posix` (for `ansible.posix.mount`)
- `ansible.utils` (for the `ansible.utils.ipaddr` filter, which requires
  Python `netaddr` on the controller)

Managed nodes need the Proxmox VE and Ceph packages installed (the umbrella role
installs them via the `repository` and `install` sub-roles); this role only
drives the installed `pveceph`/`ceph` tooling.

## Variables

| Variable | Type | Default | Description |
|----------|------|---------|-------------|
| `pve_ceph_enabled` | bool | `false` | Whether to manage Ceph on the target nodes |
| `pve_group` | string | `proxmox` | Inventory group holding the PVE cluster hosts |
| `pve_ceph_nodes` | string | `{{ pve_group }}` | Inventory group on which Ceph is configured |
| `pve_ceph_mon_group` | string | `{{ pve_group }}` | Inventory group holding the Ceph monitors |
| `pve_ceph_mgr_group` | string | `{{ pve_ceph_mon_group }}` | Inventory group holding the Ceph managers |
| `pve_ceph_mds_group` | string | `{{ pve_group }}` | Inventory group holding the Ceph MDS servers |
| `pve_ceph_network` | string | auto (default IPv4 network) | Public Ceph network (CIDR), passed to `pveceph init --network` and used to pick monitor addresses for CephFS mounts |
| `pve_ceph_cluster_network` | string | *(undefined)* | Separate network for cluster replication, passed to `pveceph init --cluster-network` |
| `pve_ceph_osds` | list | `[]` | OSD definitions (`device`, optional `crush.device.class`, `encrypted`, `block.db`, `block.wal`) |
| `pve_ceph_pools` | list | `[]` | Pools to create via `pveceph pool create` (supports replication or erasure-coding with `k`/`m`) |
| `pve_ceph_fs` | list | `[]` | CephFS entries (`name`, `storage` (bool), `pgs`, `rule`, `mountpoint`). Mounts need gathered facts and all monitors in the play batch (no partial `--limit`/`serial`) |
| `pve_ceph_crush_rules` | list | `[]` | CRUSH rules to create/tune (`name`, optional `type`, `class`, `min_size`, `max_size`) |
| `pve_no_log` | bool | `true` | Hide sensitive output, including CephFS keys, from logs |

Set `pve_ceph_network` explicitly when the host has no `default_ipv4` fact.

## Example usage

```yaml
- hosts: proxmox
  tasks:
    - name: Manage Ceph
      ansible.builtin.include_role:
        name: thystips.proxmox.ceph
      vars:
        pve_ceph_enabled: true
        pve_ceph_osds:
          - device: /dev/sdb
        pve_ceph_pools:
          - name: rbd
        pve_ceph_fs:
          - name: cephfs
            storage: true
            pgs: 128
```

## License

GPL-3.0-or-later — see [LICENSE](../../LICENSE).
Upstream code remains available under the MIT license in [LICENSE-MIT](../../LICENSE-MIT); imported Apache-2.0 code is documented in [LICENSE_IMPORTS](../../LICENSE_IMPORTS).
