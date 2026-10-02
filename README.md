# thystips.proxmox

Ansible collection to install and configure **Proxmox Virtual Environment (PVE)**
nodes and clusters on Debian servers.

This collection is the successor of the community role
[`lae.proxmox`](https://galaxy.ansible.com/lae/proxmox) (by Musee Ullah), repackaged
under the `thystips` namespace. The original role is shipped verbatim — for now — as
the `proxmox` role of this collection, so existing playbooks keep working with a
one-line change.

## Roles

| Role | Description |
|------|-------------|
| [`thystips.proxmox.proxmox`](roles/proxmox/README.md) | Full PVE installation & configuration (monolithic, imported from `lae.proxmox`). Kept as the compatibility role. |

Sub-roles (`repository`, `install`, `cluster`, …) will be extracted progressively from
the monolithic role — see [docs/architecture.md](docs/architecture.md).

## Migration from `lae.proxmox`

Change the role reference in your playbooks:

```yaml
- hosts: pve
  roles:
    # - role: lae.proxmox          # before
    - role: thystips.proxmox.proxmox  # after
```

Install the collection:

```bash
ansible-galaxy collection install git+https://git.thystips.cloud/ThysTips_org/ansible-collection-proxmox.git,feat/collection
```

Variable names (`pve_*`) are unchanged at this stage — the compatibility role consumes
them as-is. See [docs/migration.md](docs/migration.md) for the full mapping and the
deprecation roadmap.

## Requirements

- Ansible >= 2.15 (see `meta/runtime.yml`)
- Target hosts: Debian buster/bullseye/bookworm/trixie (see the role README for the
  full support matrix)

## License

MIT — see [LICENSE](LICENSE). Upstream code and module imports are also documented in
[LICENSE_IMPORTS](LICENSE_IMPORTS).
