# Rôles de la collection

`thystips.proxmox` (`0.0.1-alpha.1`) fournit **9 rôles** : le rôle umbrella
`proxmox` et 8 sous-rôles déjà extraits du rôle monolithique `lae.proxmox`.
L'umbrella orchestre les sous-rôles via `ansible.builtin.include_role` ; chaque
sous-rôle peut aussi être utilisé seul.

## Rôle umbrella

| Rôle | Chemin | Description |
|---|---|---|
| `thystips.proxmox.proxmox` | `roles/proxmox/` | Point d'entrée compatible `lae.proxmox`. `tasks/main.yml` inclut les 8 sous-rôles dans l'ordre d'installation/configuration ; `defaults/main.yml` conserve les variables `pve_*`. `handlers/main.yml` est vide par conception (les handlers vivent dans les sous-rôles). |

## Sous-rôles extraits

| Rôle | Périmètre | Fichiers principaux | Modules utilisés |
|---|---|---|---|
| `thystips.proxmox.repository` | Clés APT Proxmox, dépôts deb822 PVE et Ceph, retrait de `pve-enterprise` | `tasks/main.yml`, `defaults/main.yml`, `vars/debian-*.yml`, `files/` | — (`ansible.builtin.deb822_repository`, `ansible.builtin.copy`) |
| `thystips.proxmox.install` | Variables de distribution, facts de paquets, upgrades, pin du kernel, installation de `proxmox-ve` et paquets associés, retrait de l'avertissement de souscription | `tasks/main.yml`, `load.yml`, `load_variables.yml`, `packages.yml`, `identify_needed_packages.yml`, `vars/debian-*.yml` | Inclut `thystips.proxmox.repository` |
| `thystips.proxmox.cluster` | Pré-installation (assertions, SSH root inter-nœuds, `/etc/hosts`) puis création/jointure du cluster (`pvecm`) et groupes HA (`ha-manager`) | `tasks/main.yml`, `pre_install.yml`, `asserts.yml`, `ssh_cluster_config.yml`, `hosts.yml`, `pve_cluster_config.yml`, `pve_add_node.yml`, `vars/`, `handlers/main.yml` | `thystips.proxmox.proxmox_query`, `ansible.posix.authorized_key` |
| `thystips.proxmox.kernel` | Mise à jour du kernel et reboot conditionnel, purge des anciens kernels, watchdog IPMI/NMI, module ZFS et notifications ZED, nettoyage des modules | `tasks/main.yml`, `kernel_updates.yml`, `ipmi_watchdog.yml`, `disable_nmi_watchdog.yml`, `zfs.yml`, `kernel_module_cleanup.yml`, `handlers/main.yml` | `thystips.proxmox.collect_kernel_info`, `community.general.modprobe` |
| `thystips.proxmox.pcie` | Passthrough PCIe : VFIO, IOMMU, interruptions non sûres, périphériques médiatisés GVT-g, OVMF, blacklist de pilotes | `tasks/main.yml`, `defaults/main.yml`, `handlers/main.yml` | — (`ansible.builtin.blockinfile`, handlers `Update GRUB` / `Update initramfs`) |
| `thystips.proxmox.ceph` | Initialisation Ceph (`pveceph init`), monitors/managers, OSD, règles CRUSH, pools, MDS, CephFS et montages | `tasks/main.yml`, `defaults/main.yml` | `thystips.proxmox.pve_ceph_volume`, `ansible.posix.mount` |
| `thystips.proxmox.pve` | Configuration PVE via l'API : accès (pools, rôles, groupes, utilisateurs, tokens API, ACL), realms (`domains.cfg` et synchro LDAP/AD), stockages et volumes ZFS, `datacenter.cfg`, serveurs de métriques | `tasks/main.yml`, `access.yml`, `realms_config.yml`, `realms.yml`, `realms_sync.yml`, `storage.yml`, `datacenter.yml`, `metrics.yml` | `proxmox_query`, `proxmox_pool`, `proxmox_role`, `proxmox_group`, `proxmox_user`, `proxmox_user_token`, `proxmox_acl`, `proxmox_storage`, `proxmox_metric_server` (tous en FQCN `thystips.proxmox.*`), `community.general.zfs` |
| `thystips.proxmox.ssl` | Certificat TLS et clé privée de `pveproxy` (`/etc/ssl` puis `/etc/pve/local/`) | `tasks/main.yml`, `defaults/main.yml`, `handlers/main.yml` | — (handler `Restart pveproxy`) |

## Modules de la collection

Les modules Python sont déjà extraits au niveau collection dans
`plugins/modules/` (et non plus dans `roles/proxmox/library/`) :

| Module | Utilisé par |
|---|---|
| `collect_kernel_info.py` | `kernel` |
| `proxmox_query.py` | `cluster`, `pve` |
| `proxmox_pool.py` | `pve` (`access.yml`) |
| `proxmox_role.py` | `pve` (`access.yml`) |
| `proxmox_group.py` | `pve` (`access.yml`) |
| `proxmox_user.py` | `pve` (`access.yml`) |
| `proxmox_user_token.py` | `pve` (`access.yml`) |
| `proxmox_acl.py` | `pve` (`access.yml`) |
| `proxmox_storage.py` | `pve` (`storage.yml`) |
| `proxmox_metric_server.py` | `pve` (`metrics.yml`) |
| `pve_ceph_volume.py` | `ceph` |

`plugins/module_utils/pvesh.py` fournit le wrapper `pvesh` partagé par les
modules `proxmox_*` via `ansible_collections.thystips.proxmox.plugins.module_utils.pvesh`.
