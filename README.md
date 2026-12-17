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

Deux scénarios Molecule « globaux » (`extensions/molecule/default/` et
`extensions/molecule/vm/`) appliquent le rôle umbrella
`thystips.proxmox.proxmox` complet (installation PVE, repository,
kernel, cluster pré-install, configuration API, SSL). Le pilote Molecule
est `default` (anciennement `delegated`, renommé dans Molecule 26) : les
playbooks `create.yml` / `destroy.yml` pilotent le CLI `incus` local.

**Scénario `default` — itération rapide (conteneur)** :

```sh
PVE_MOLECULE_ALLOW_PRIVILEGED=1 molecule test -s default
```

Conteneur Debian 12 **Incus privilégié**. C'est le scénario le plus
rapide, mais un conteneur partage le kernel de l'hôte : les tâches
module/kernel y sont contournées (`ANSIBLE_SKIP_TAGS=skiponlxc`, purge
des anciens kernels désactivée, bind ro de `/lib/modules`) — tout est
documenté dans `extensions/molecule/default/group_vars/all.yml` et en
tête de `create.yml`. Prérequis hôte : démon Incus local fonctionnel et
répertoire `/lib/modules/$(uname -r)` présent (monté en lecture seule
dans le conteneur). Le scénario lance un conteneur **privilégié**
(`security.privileged=true` + nesting, `/proc`, `/sys` et cgroup en
lecture-écriture) : ce conteneur a des capacités quasi-root vis-à-vis de
l'hôte. `create.yml` **refuse de démarrer** sans l'opt-in explicite
`PVE_MOLECULE_ALLOW_PRIVILEGED=1` : ne l'utilisez que sur une machine
dédiée ou non partagée.

**Scénario `vm` — validation pleine fidélité** :

```sh
molecule test -s vm
```

VM Incus (`incus launch --vm`), avec un **kernel dédié** : pas de
contournement, le modprobe du watchdog softdog est exercé pour de vrai,
et la VM offre une isolation complète vis-à-vis de l'hôte. Prérequis :
`/dev/kvm` accessible sur l'hôte. Ressources par défaut : 4 vCPU, 8 Gio
RAM, 20 Gio de disque — surchargeables via `PVE_VM_CPU`,
`PVE_VM_MEMORY` et `PVE_VM_DISK`. Le premier run télécharge l'image VM
(variante disk-kvm de `images:debian/12/cloud`).

**Garde-fous communs** :

- **Remote Incus local uniquement** : toutes les commandes `incus` et le
  plugin de connexion (`ansible_incus_remote: local`) ciblent
  explicitement `local:`, même si le remote Incus par défaut de
  l'utilisateur pointe vers un serveur distant.
- **Aucune adoption d'instance préexistante** : `create.yml` échoue si
  `pve-node1` / `pve-vm1` existe déjà sur `local:`. Les instances créées
  portent le marqueur `user.molecule-scenario=default` (ou `vm`) et
  `destroy.yml` (exécuté aussi en début de `molecule test`) ne supprime
  que les instances portant ce marqueur exact.
- **Aucun secret persistant dans Git** : la CA et les certificats TLS
  jetables (validité 1 jour) sont générés dans
  `extensions/molecule/<scénario>/files/ssl/`, ignoré par `.gitignore`
  (`extensions/molecule/**/files/`) et exclu du build Galaxy
  (`build_ignore`). Le mot de passe `admin@pve` est un identifiant de
  test jetable propre au nœud éphémère.

⚠️ **C'est lourd** : les deux scénarios installent un Proxmox VE complet
(dist-upgrade + `proxmox-ve` et ses dépendances), comptez plusieurs
minutes par run (davantage pour la VM) et plusieurs Go d'images/packages
téléchargés.

Les scénarios v1 sont volontairement **mono-nœuds** avec clustering,
ZFS, Ceph et watchdog IPMI désactivés (voir les
`group_vars/all.yml` de chaque scénario, pour des raisons différentes
selon le scénario). La structure (`group` `pve`, vars portées de
l'ancien harnais upstream Vagrant/LXC) permet de passer à 3 nœuds comme
l'upstream en ajoutant des instances dans `create.yml` et des plateformes
dans `molecule.yml`.

**Historique / alternatives** : le premier jet du scénario utilisait le
pilote `docker`, abandonné — Docker bind-mounte `/etc/hosts` du conteneur,
ce qui rend impossible son remplacement atomique (EBUSY dans `prepare.yml`),
et PVE veut de toute façon un vrai conteneur système. Pour tester le kernel
réel (ZFS, watchdog IPMI, modules), le scénario `vm` remplace désormais
le `Vagrantfile` (libvirt) à la racine du dépôt.

## License

MIT — see [LICENSE](LICENSE). Upstream code and module imports are also documented in
[LICENSE_IMPORTS](LICENSE_IMPORTS).
