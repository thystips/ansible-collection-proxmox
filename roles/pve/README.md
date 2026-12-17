# ansible-role-proxmox-pve

Manage Proxmox VE through its API: pools, roles, groups, user accounts, ACLs,
authentication realms (LDAP/AD with bind-password and directory sync), ZFS
pools and volumes, Proxmox storage configuration, `/etc/pve/datacenter.cfg`
options and metric servers.

This role is part of the [`thystips.proxmox`](https://git.thystips.cloud/ThysTips_org/ansible-collection-proxmox)
collection and is usually invoked via the umbrella `proxmox` role
(`thystips.proxmox.proxmox`), but it can also be used standalone. On a
cluster, the API-mutating tasks run only on one configuration node: a fact
already set by the umbrella role wins; otherwise every host queries its local
`cluster/status` and the role elects a single configuration node — the first
host of `pve_group` that already belongs to the target cluster (any member
can apply cluster-wide configuration), or the first host of `pve_group` on a
greenfield cluster. Election requires all hosts of `pve_group` to run in the
same play; hosts configured in separate plays each see only their own facts
and fall back to `pve_group`'s first host.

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

MIT
