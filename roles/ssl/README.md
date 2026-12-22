# thystips.proxmox.ssl

Installs the PVE TLS certificate chain and private key used by `pveproxy`: the
pair is staged in `/etc/ssl` (`root:www-data`, mode `0640`), checked for a
matching public key with `openssl`, copied to `/etc/pve/local/` (where `pmxcfs`
manages permissions by path), and `pveproxy` is restarted when the installed
files differ.

This role is part of the [`thystips.proxmox`](https://github.com/thystips/ansible-collection-proxmox)
collection. It usually runs via the `proxmox` umbrella role
(`thystips.proxmox.proxmox`) but also works standalone. It does nothing unless
both `pve_ssl_private_key` and `pve_ssl_certificate` are defined and non-empty
(standalone runs exit before staging any file).

## Variables

| Variable | Type | Default | Description |
|----------|------|---------|-------------|
| `pve_ssl_private_key` | string | *(undefined, required)* | Contents of the TLS private key |
| `pve_ssl_certificate` | string | *(undefined, required)* | Contents of the TLS certificate chain |
| `pve_no_log` | bool | `true` | Hide task output (key material must not leak into logs) |

## Example

```yaml
- name: Install PVE TLS certificate
  ansible.builtin.include_role:
    name: thystips.proxmox.ssl
  when:
    - pve_ssl_private_key | default('', true) | length > 0
    - pve_ssl_certificate | default('', true) | length > 0
```

## License

GPL-3.0-or-later — see [LICENSE](../../LICENSE).
Upstream code remains available under the MIT license in [LICENSE-MIT](../../LICENSE-MIT); imported Apache-2.0 code is documented in [LICENSE_IMPORTS](../../LICENSE_IMPORTS).
