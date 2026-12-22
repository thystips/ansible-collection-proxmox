# ansible-role-proxmox-pve

Manage Proxmox VE through its API: pools, roles, groups, users, ACLs,
authentication realms (LDAP/AD with bind password and directory sync), ZFS pools
and volumes, storage, `/etc/pve/datacenter.cfg` options, and metric servers.

This role is part of the [`thystips.proxmox`](https://github.com/thystips/ansible-collection-proxmox)
collection. It usually runs via the `proxmox` umbrella role
(`thystips.proxmox.proxmox`) but also works standalone.

On a cluster, API-mutating tasks run on a single configuration node: a fact set
by the umbrella role wins; otherwise each host queries its local `cluster/status`
and the role elects the first host of `pve_group` already belonging to the target
cluster (any member can apply cluster-wide configuration), or the first host of
`pve_group` on a greenfield cluster. Election requires all `pve_group` hosts in
the same play; hosts configured in separate plays see only their own facts and
fall back to the first host of `pve_group`.

## Variables

| Variable | Type | Default | Description |
|----------|------|---------|-------------|
| `pve_group` | string | `proxmox` | Inventory group holding the PVE cluster hosts |
| `pve_cluster_enabled` | bool | `no` | Whether the hosts form a PVE cluster (tasks then run only on the init node) |
| `pve_cluster_clustername` | string | `"{{ pve_group }}"` | Expected cluster name, used to detect live membership and elect the configuration node |
| `pve_pools` | list | `[]` | Pools to create/remove via `proxmox_pool` |
| `pve_roles` | list | `[]` | Roles to create/remove via `proxmox_role` |
| `pve_groups` | list | `[]` | Groups to create/remove via `proxmox_group` |
| `pve_users` | list | `[]` | User accounts to manage via `proxmox_user` |
| `pve_user_tokens` | list | `[]` | User API tokens to manage via `proxmox_user_token`; secrets of newly created tokens are exposed in the `pve_user_token_secrets` fact |
| `pve_acls` | list | `[]` | ACLs to manage via `proxmox_acl` |
| `pve_domains_cfg` | list | `[]` | Authentication realms written to `/etc/pve/domains.cfg`; entries with `sync` enabled are synced via `pveum realm sync` |
| `pve_storages` | list | `[]` | Storages to configure via `proxmox_storage` (including `prune_backups` and PBS `master_pubkey`); `zfspool` entries also create the root dataset (e.g. `rpool/data`) in an existing ZFS pool via `community.general.zfs` (the zpool on disk must already exist) |
| `pve_zfs_create_volumes` | list | `[]` | Additional ZFS volumes to create |
| `pve_datacenter_cfg` | dict | `{}` | Key/value options written to `/etc/pve/datacenter.cfg` |
| `pve_metric_servers` | list | `[]` | Metric servers (Graphite/InfluxDB) via `proxmox_metric_server` |
| `pve_no_log` | bool | `true` | Hide storage, LDAP/AD realm, and metric server output (may contain credentials) from logs |

## Example usage

```yaml
- hosts: proxmox
  tasks:
    - name: Manage Proxmox via API
      ansible.builtin.include_role:
        name: thystips.proxmox.pve
      vars:
        pve_cluster_enabled: true
        pve_pools:
          - name: production
        pve_storages:
          - name: zfs-pool
            type: zfspool
            pool: tank
            content: [images, rootdir]
```

## License

GPL-3.0-or-later — see [LICENSE](../../LICENSE).
Upstream code remains available under the MIT license in [LICENSE-MIT](../../LICENSE-MIT); imported Apache-2.0 code is documented in [LICENSE_IMPORTS](../../LICENSE_IMPORTS).
