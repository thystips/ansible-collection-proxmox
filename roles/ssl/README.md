# thystips.proxmox.ssl

Installs the PVE TLS certificate chain and private key used by `pveproxy`:
the pair is staged in `/etc/ssl` (`root:www-data`, mode `0640`), checked for
a matching public key with `openssl`, then copied into `/etc/pve/local/`
(where `pmxcfs` manages file permissions by path) and `pveproxy` is
restarted when the installed files differ.

This role is part of the [`thystips.proxmox`](https://git.thystips.cloud/ThysTips_org/ansible-collection-proxmox)
collection and is usually invoked via the umbrella `proxmox` role
(`thystips.proxmox.proxmox`), but it can also be used standalone. It does
nothing unless both `pve_ssl_private_key` and `pve_ssl_certificate` are
defined and non-empty (standalone runs exit before staging any file).

## Variables

| Variable | Type | Default | Description |
|----------|------|---------|-------------|
| `pve_ssl_private_key` | string | *(undefined, required)* | Contents of the TLS private key |
| `pve_ssl_certificate` | string | *(undefined, required)* | Contents of the TLS certificate chain |
| `pve_no_log` | bool | `true` | Hide task output (the key material must not leak into logs) |

## Example

```yaml
- name: Install PVE TLS certificate
  ansible.builtin.include_role:
    name: thystips.proxmox.ssl
  when:
    - pve_ssl_private_key | default('', true) | length > 0
    - pve_ssl_certificate | default('', true) | length > 0
```
