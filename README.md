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

## Tests Molecule

Un scénario Molecule « global » (`molecule/default/`) applique le rôle
umbrella `thystips.proxmox.proxmox` complet (installation PVE, repository,
kernel, cluster pré-install, configuration API, SSL) dans un conteneur Debian
12 privilégié avec systemd (`geerlingguy/docker-debian12-ansible`).

**Prérequis** :

- Docker (daemon accessible depuis l'utilisateur courant)
- `pip install "molecule[ansible]" "molecule-plugins[docker]"`

**Lancement** :

```sh
molecule test -s default
```

⚠️ **C'est lourd** : le scénario installe un Proxmox VE complet dans le
conteneur (dist-upgrade + `proxmox-ve` et ses dépendances), comptez plusieurs
minutes par run et plusieurs Go d'images/packages téléchargés.

Le scénario v1 est volontairement **mono-nœud** avec clustering, ZFS, Ceph et
IPMI watchdog désactivés (voir `molecule/default/group_vars/all.yml`) : ces
fonctions ne sont pas utilisables dans un conteneur Docker. La structure
(`group` `pve`, vars portées de l'ancien harnais upstream Vagrant/LXC) permet
de passer à 3 nœuds comme l'upstream en ajoutant des plateformes dans
`molecule/default/molecule.yml`.

Le pilote `docker` de Molecule peut être remplacé par `podman` (changer
`driver.name` et l'image ; `molecule-plugins[podman]` à la place de
`[docker]`) si vous ne voulez pas dépendre de Docker.

## License

MIT — see [LICENSE](LICENSE). Upstream code and module imports are also documented in
[LICENSE_IMPORTS](LICENSE_IMPORTS).
