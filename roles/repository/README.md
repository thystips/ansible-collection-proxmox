# ansible-role-proxmox-repository

Configure Proxmox VE and Ceph APT repositories (deb822) and trust Proxmox
packaging keys.

This role is part of the [`thystips.proxmox`](https://git.thystips.cloud/ThysTips_org/ansible-collection-proxmox)
collection and is usually invoked via the umbrella `proxmox` role
(`thystips.proxmox.proxmox`), but it can also be used standalone.

## Variables

| Variable | Type | Default | Description |
|----------|------|---------|-------------|
| `pve_repository` | dict | see `defaults/main.yml` | PVE deb822 repository definition (`uris`, `suites`, `components`, `signed_by`, `key`) |
| `pve_repository_line` | string | *(undefined)* | Legacy one-line APT source, converted to `pve_repository` format |
| `pve_ceph_enabled` | bool | `false` | Manage the Ceph APT repository |
| `pve_ceph_repository` | dict | see `defaults/main.yml` | Ceph deb822 repository definition (`uris`, `suites`, `components`, `signed_by`, `key`) |
| `pve_ceph_repository_line` | string | *(undefined)* | Legacy one-line APT source, converted to `pve_ceph_repository` format |

The legacy `*_line` variables take precedence over the dict variables when
defined.

## Example usage

```yaml
- hosts: proxmox
  tasks:
    - name: Configure Proxmox repositories
      ansible.builtin.include_role:
        name: thystips.proxmox.repository
      vars:
        pve_ceph_enabled: true
```

## License

MIT
