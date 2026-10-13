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

Un scénario Molecule « global » (`extensions/molecule/default/`) applique le rôle
umbrella `thystips.proxmox.proxmox` complet (installation PVE, repository,
kernel, cluster pré-install, configuration API, SSL) dans un conteneur
Debian 12 **Incus privilégié**. Le pilote Molecule est `delegated` : les
playbooks `create.yml` / `destroy.yml` pilotent le CLI `incus` local.

**Prérequis** :

- Un démon Incus fonctionnel (`incus admin init` déjà réalisé, remote
  `images:` accessible). Le scénario lance un conteneur **privilégié**
  (`security.privileged=true` + nesting, bind ro de `/lib/modules` de
  l'hôte) : ne lancez `molecule test` que sur une machine dédiée ou non
  partagée — ce conteneur a des capacités quasi-root vis-à-vis de l'hôte.
- Le venv de dev habituel (`pip install "molecule[ansible]"` ;
  `molecule-plugins` est inutile, aucun pilote docker/podman requis).
- La collection `community.general` (plugin de connexion `incus`) : la
  séquence `dependency` l'installe, ou `ansible-galaxy collection install
  community.general`.

**Lancement** :

```sh
molecule test -s default
```

⚠️ **C'est lourd** : le scénario installe un Proxmox VE complet dans le
conteneur (dist-upgrade + `proxmox-ve` et ses dépendances), comptez
plusieurs minutes par run et plusieurs Go d'images/packages téléchargés.
Le conteneur reproduit la config LXC « unconfined » de l'ancien harnais
upstream `lae.proxmox` (`lxc.apparmor.profile = unconfined`,
`lxc.mount.auto = ... cgroup-full:rw`, bind ro de `/lib/modules/<kernel>`)
via l'équivalent Incus documenté en tête de `extensions/molecule/default/create.yml`.

Le scénario v1 est volontairement **mono-nœud** avec clustering, ZFS, Ceph
et IPMI watchdog désactivés (voir `extensions/molecule/default/group_vars/all.yml`) :
ces fonctions ne sont pas utilisables dans un conteneur. La structure
(`group` `pve`, vars portées de l'ancien harnais upstream Vagrant/LXC)
permet de passer à 3 nœuds comme l'upstream en ajoutant des instances dans
`extensions/molecule/default/create.yml` et des plateformes dans
`extensions/molecule/default/molecule.yml`.

**Historique / alternatives** : le premier jet du scénario utilisait le
pilote `docker`, abandonné — Docker bind-mounte `/etc/hosts` du conteneur,
ce qui rend impossible son remplacement atomique (EBUSY dans `prepare.yml`),
et PVE veut de toute façon un vrai conteneur système. Pour tester le kernel
réel (ZFS, watchdog IPMI, modules), l'option reste le `Vagrantfile`
(libvirt) à la racine du dépôt.

## License

MIT — see [LICENSE](LICENSE). Upstream code and module imports are also documented in
[LICENSE_IMPORTS](LICENSE_IMPORTS).
