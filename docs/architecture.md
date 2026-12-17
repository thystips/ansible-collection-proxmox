# Architecture de `thystips.proxmox`

## État actuel : extraction réalisée (alpha)

La collection `thystips.proxmox` (`0.0.1-alpha.1`) est la réorganisation du rôle
upstream [`lae.proxmox`](https://galaxy.ansible.com/lae/proxmox). L'extraction
des sous-rôles est déjà faite : le rôle historique n'est plus embarqué tel quel.

Le point d'entrée reste :

```yaml
- role: thystips.proxmox.proxmox
```

Le rôle `proxmox` sert désormais d'**umbrella** : `roles/proxmox/tasks/main.yml`
orchestre les 8 sous-rôles via `ansible.builtin.include_role`, sans renommer les
variables `pve_*` ni réécrire les playbooks existants.

## Orchestration par l'umbrella

`roles/proxmox/tasks/main.yml` exécute les étapes suivantes, dans cet ordre :

1. `install` (`tasks_from: load.yml`) : variables de distribution et facts de paquets.
2. `cluster` (`tasks_from: pre_install.yml`) : assertions, confiance SSH root et `/etc/hosts` avant l'installation des paquets.
3. `install` (`tasks_from: packages.yml`) : inclut `repository`, met à jour le système si besoin, épingle le kernel et installe `proxmox-ve`.
4. `pcie` : si `pve_pcie_passthrough_enabled | bool`.
5. `kernel` : `kernel_updates.yml`, puis `ipmi_watchdog.yml` (si `pve_watchdog == 'ipmi'`), `zfs.yml` (si `pve_zfs_enabled | bool`) et `kernel_module_cleanup.yml`.
6. `cluster` (`tasks_from: pve_cluster_config.yml`) : si `pve_cluster_enabled | bool`.
7. `ceph` : si `pve_ceph_enabled | bool` et `inventory_hostname in groups[pve_ceph_nodes]`.
8. `pve` : accès (pools, rôles, groupes, utilisateurs, tokens, ACL), realms, stockages/ZFS, `datacenter.cfg` et métriques.
9. `ssl` : si `pve_ssl_private_key` et `pve_ssl_certificate` sont définies.

Les rôles `install` et `cluster` exposent leurs phases via `tasks_from` pour
permettre à l'umbrella d'intercaler la pré-installation du cluster entre le
chargement des variables et l'installation des paquets. Appelés sans
`tasks_from`, leur `tasks/main.yml` exécute le flux complet.

## Sous-rôles spécialisés

| Sous-rôle | Périmètre |
|---|---|
| `repository` | Dépôts deb822 Proxmox VE et Ceph, clés APT |
| `install` | Installation des paquets PVE, upgrades, pin du kernel, avertissement de souscription |
| `cluster` | Pré-installation SSH/hosts, création/jointure de cluster (`pvecm`), groupes HA |
| `kernel` | Mises à jour du kernel, reboots, watchdog IPMI/NMI, module ZFS, nettoyage des modules |
| `pcie` | Passthrough PCIe (VFIO, IOMMU, GVT-g) |
| `ceph` | Monitors/managers Ceph, OSD, CRUSH, pools, CephFS |
| `pve` | Configuration API : accès/RBAC, realms, stockages, `datacenter.cfg`, métriques |
| `ssl` | Certificats TLS de `pveproxy` |

Chaque sous-rôle porte ses propres `defaults/main.yml` et peut être utilisé
standalone. Voir [roles.md](roles.md) pour l'inventaire détaillé des fichiers.

## Modules et handlers

- Les modules Python sont déjà dans `plugins/modules/` et l'utilitaire `pvesh`
  dans `plugins/module_utils/pvesh.py`. Les tâches les appellent par leur FQCN
  `thystips.proxmox.<module>`.
- Les handlers sont définis dans les sous-rôles qui les notifient (`cluster`,
  `kernel`, `pcie`, `ssl`). `roles/proxmox/handlers/main.yml` est vide : des
  doublons dans l'umbrella masqueraient ceux des sous-rôles selon l'ordre de
  chargement.

## Règles de migration

1. Une évolution = un sous-rôle ciblé + tests, sans casser l'orchestration de l'umbrella.
2. Le rôle umbrella doit continuer à fonctionner comme point d'entrée compatible `lae.proxmox`.
3. Les variables publiques `pve_*` restent supportées jusqu'à annonce de deprecation.
