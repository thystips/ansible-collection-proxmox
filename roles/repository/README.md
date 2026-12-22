# ansible-role-proxmox-repository

Configure Proxmox VE and Ceph APT repositories (deb822) and trust Proxmox
packaging keys.

This role is part of the [`thystips.proxmox`](https://github.com/thystips/ansible-collection-proxmox)
collection. It usually runs via the `proxmox` umbrella role
(`thystips.proxmox.proxmox`) but also works standalone.

## Variables

| Variable | Type | Default | Description |
|----------|------|---------|-------------|
| `pve_repository` | dict | see `defaults/main.yml` | PVE deb822 repository definition (`uris`, `suites`, `components`, `signed_by`, `key`) |
| `pve_repository_line` | string | *(undefined)* | Legacy one-line APT source, converted to `pve_repository` format |
| `pve_ceph_enabled` | bool | `false` | Manage the Ceph APT repository |
| `pve_ceph_repository` | dict | see `defaults/main.yml` | Ceph deb822 repository definition (`uris`, `suites`, `components`, `signed_by`, `key`) |
| `pve_ceph_repository_line` | string | *(undefined)* | Legacy one-line APT source, converted to `pve_ceph_repository` format |

Defined legacy `*_line` variables take precedence over the dict variables.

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

GPL-3.0-or-later — see [LICENSE](../../LICENSE).
Upstream code remains available under the MIT license in [LICENSE-MIT](../../LICENSE-MIT); imported Apache-2.0 code is documented in [LICENSE_IMPORTS](../../LICENSE_IMPORTS).
