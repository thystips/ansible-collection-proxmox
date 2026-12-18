# thystips.proxmox

Ansible collection to install and configure **Proxmox Virtual Environment (PVE)**
nodes and clusters on Debian servers.

This collection is the successor of the community role
[`lae.proxmox`](https://galaxy.ansible.com/lae/proxmox) (by Musee Ullah), repackaged
under the `thystips` namespace. A single standalone role lacks the flexibility
needed across different Proxmox use cases. To address this, the monolithic role
has been decomposed into eight specialized, composable sub-roles that can also
be used standalone, orchestrated by the `proxmox` umbrella role while keeping
the existing `pve_*` variable compatibility so current playbooks keep working
with a one-line change. It is currently in alpha (`0.0.1-alpha.1`).

## Roles

The umbrella role [`thystips.proxmox.proxmox`](roles/proxmox/README.md) orchestrates
the eight sub-roles below via `include_role` (see
[docs/architecture.md](docs/architecture.md)). Each sub-role can also be used
standalone.

| Role | Description |
|------|-------------|
| [`thystips.proxmox.proxmox`](roles/proxmox/README.md) | Umbrella orchestrator: runs the eight sub-roles in order, preserving `lae.proxmox` compatibility (`pve_*` variables). |
| [`thystips.proxmox.repository`](roles/repository/README.md) | Proxmox VE and Ceph APT repositories (deb822) and packaging keys. |
| [`thystips.proxmox.install`](roles/install/README.md) | Distribution variables, system upgrades, kernel pinning, and PVE package installation. |
| [`thystips.proxmox.cluster`](roles/cluster/README.md) | Pre-install SSH/hosts setup, cluster creation/join (`pvecm`), and HA groups. |
| [`thystips.proxmox.kernel`](roles/kernel/README.md) | Kernel updates/reboots, old kernel cleanup, IPMI/NMI watchdog, and ZFS module setup. |
| [`thystips.proxmox.pcie`](roles/pcie/README.md) | PCIe passthrough (VFIO, IOMMU, GVT-g mediated devices). |
| [`thystips.proxmox.ceph`](roles/ceph/README.md) | Ceph monitors/managers, OSDs, CRUSH rules, pools, and CephFS. |
| [`thystips.proxmox.pve`](roles/pve/README.md) | PVE API configuration: access (pools, roles, groups, users, tokens, ACLs), realms, storage, `datacenter.cfg`, and metric servers. |
| [`thystips.proxmox.ssl`](roles/ssl/README.md) | TLS certificate and private key installation for `pveproxy`. |

See [docs/roles.md](docs/roles.md) for the full inventory of role files and collection modules.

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

Variable names (`pve_*`) are unchanged at this stage — the umbrella role and its
sub-roles consume them as-is. See [docs/migration.md](docs/migration.md) for the full
mapping and the deprecation roadmap.

## Requirements

- Ansible >= 2.21 (see `meta/runtime.yml`)
- Target hosts: Debian bullseye/bookworm/trixie (11/12/13) running PVE 7/8/9,
  with Python 3.9+ on targets (required by ansible-core 2.21; see the role
  README for the full support matrix)

## Tests Molecule

Trois scénarios Molecule « globaux » (`extensions/molecule/default/`,
`extensions/molecule/vm/` et `extensions/molecule/ceph-cluster/`)
appliquent le rôle umbrella `thystips.proxmox.proxmox` complet
(orchestration des huit sous-rôles :
`repository`, `install`, `cluster`, `kernel`, `pcie`, `ceph`, `pve`, `ssl`).
Le pilote Molecule est `default` (anciennement `delegated`, renommé dans Molecule 26) : les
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

**Scénario `vm` — validation pleine fidélité (chemin recommandé pour le kernel)** :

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

**Scénario `ceph-cluster` — cluster PVE 8 + Ceph 3 nœuds (VM)** :

```sh
molecule test -s ceph-cluster
```

Trois VM Incus Debian 12 (`pve-ceph1`, `pve-ceph2`, `pve-ceph3`), avec
leur propre kernel, installées en Proxmox VE 8 et regroupées dans le
groupe d'inventaire `pve`. Ressources par défaut par VM : **4 vCPU**,
**8 Gio de RAM**, **20 Gio de disque root** et un **volume bloc OSD
dédié de 20 Gio** (`pve-ceph1-osd`, `pve-ceph2-osd`, `pve-ceph3-osd`)
créé dans le pool Incus `default` puis attaché à la VM (référencé par
son lien stable `/dev/disk/by-id/scsi-0QEMU_QEMU_HARDDISK_incus_osd`,
car les noms `/dev/sdX` ne sont pas déterministes). Pour les 3 VM, cela représente au total **12 vCPU**,
**24 Gio de RAM** et **120 Gio de stockage** (60 Gio de disques root +
60 Gio de volumes OSD). Surchargeable via `PVE_CEPH_CPU`,
`PVE_CEPH_MEMORY`, `PVE_CEPH_DISK` et `PVE_CEPH_OSD_DISK`.

La séquence `molecule test` couvre la création des 3 VM et de leurs 3
volumes OSD, le clustering `pvecm`/corosync (3 nœuds, quorum), Ceph
(3 MON en quorum, 1 MGR actif + 2 standbys, 3 OSD `up`/`in`,
`HEALTH_OK`, pool RBD `e2e-rbd` en `size=3`/`min_size=2`, 32 PG,
autoscale désactivé), l'`idempotence`, `verify` puis le `destroy`
final. Prérequis hôte : `/dev/kvm` accessible, démon Incus local
fonctionnel et au moins **120 Gio d'espace disque libre** sur le
stockage du pool Incus `default` (plus une marge pour l'image cloud et
les packages téléchargés).

⚠️ **Hôte de test dédié** : ce scénario déploie un cluster PVE/Ceph
complet sur 3 VM et crée/supprime des volumes bloc dans le pool
`default`. Les ressources préexistantes ne sont jamais adoptées ni
supprimées : vérifiez simplement que les noms `pve-ceph1`, `pve-ceph2`,
`pve-ceph3` et les volumes `pve-ceph1-osd`, `pve-ceph2-osd`,
`pve-ceph3-osd` sont libres sur `local:` avant de lancer le test.

**Garde-fous communs** :

- **Remote Incus local uniquement** : toutes les commandes `incus` et le
  plugin de connexion (`ansible_incus_remote: local`) ciblent
  explicitement `local:`, même si le remote Incus par défaut de
  l'utilisateur pointe vers un serveur distant.
- **Aucune adoption de ressource préexistante** : `create.yml` échoue si
  `pve-node1`, `pve-vm1`, `pve-ceph1`/`2`/`3` ou l'un des volumes
  `pve-ceph1-osd`/`2-osd`/`3-osd` existe déjà sur `local:`. Les instances
  (et volumes OSD pour `ceph-cluster`) créées portent le marqueur
  `user.molecule-scenario=default`, `vm` ou `ceph-cluster` et
  `destroy.yml` (exécuté aussi en début de `molecule test`) ne supprime
  que les instances et volumes portant ce marqueur exact (les volumes
  absents sont ignorés).
- **Aucun secret persistant dans Git** : la CA et les certificats TLS
  jetables (validité 1 jour) sont générés dans
  `extensions/molecule/<scénario>/files/ssl/`, ignoré par `.gitignore`
  (`extensions/molecule/**/files/`) et exclu du build Galaxy
  (`build_ignore`). Le mot de passe `admin@pve` est un identifiant de
  test jetable propre au nœud éphémère.

⚠️ **C'est lourd** : ces scénarios installent un Proxmox VE complet
(dist-upgrade + `proxmox-ve` et ses dépendances), comptez plusieurs
minutes par run (davantage pour les VM, surtout à 3 nœuds) et plusieurs
Go d'images/packages téléchargés.

Les scénarios `default` et `vm` sont volontairement **mono-nœuds** avec
clustering, ZFS, Ceph et watchdog IPMI désactivés (voir les
`group_vars/all.yml` de chaque scénario, pour des raisons différentes
selon le scénario). Le scénario `ceph-cluster` étend cette base à 3 nœuds
avec clustering `pvecm`, Ceph et watchdog `softdog` activés.

**Historique / alternatives** : le premier jet du scénario utilisait le
pilote `docker`, abandonné — Docker bind-mounte `/etc/hosts` du conteneur,
ce qui rend impossible son remplacement atomique (EBUSY dans `prepare.yml`),
et PVE veut de toute façon un vrai conteneur système. Pour tester le kernel
réel (ZFS, watchdog IPMI, modules), le scénario Molecule `vm` est le chemin
recommandé. Les scénarios Molecule ne sont pas exécutés en CI : ils se
lancent localement sur une machine de test.

## Release

Voir [docs/release.md](docs/release.md) pour la préparation du changelog, les
gates CI avant publication et les validations requises (ThysTips / E2E).

## Credits

Thanks to Musee Ullah ([@lae](https://github.com/lae)) and the
[upstream `lae.proxmox` contributors](https://github.com/lae/ansible-role-proxmox/graphs/contributors)
for the original role this collection builds on.

## License

MIT — see [LICENSE](LICENSE). Imported Apache-2.0 code (`pve_ceph_volume`) is documented in
[LICENSE_IMPORTS](LICENSE_IMPORTS), with the full Apache 2.0 license text in
[LICENSE-APACHE](LICENSE-APACHE).
