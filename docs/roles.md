# Rôles de la collection

## Rôle disponible

| Rôle | État | Description |
|---|---|---|
| `thystips.proxmox.proxmox` | compatible | Rôle monolithique importé depuis `lae.proxmox`. Installe et configure PVE. |

## Rôles prévus

| Rôle | État | Source dans le rôle monolithique |
|---|---|---|
| `thystips.proxmox.repository` | à extraire | `tasks/repositories.yml`, clés APT |
| `thystips.proxmox.install` | à extraire | packages, noyau, watchdogs |
| `thystips.proxmox.cluster` | à extraire | `tasks/pve_cluster_config.yml`, `pve_add_node.yml`, `ssh_cluster_config.yml` |
| `thystips.proxmox.ceph` | à extraire | `tasks/ceph.yml` |
| `thystips.proxmox.identity` | à extraire | `tasks/realms_config.yml`, modules `proxmox_user/group/role/acl/pool` |
| `thystips.proxmox.storage` | à extraire | module `proxmox_storage.py` |
| `thystips.proxmox.metrics` | à extraire | module `proxmox_metric_server.py` |
| `thystips.proxmox.ssl` | à extraire | `tasks/ssl_config.yml` |

Le rôle `proxmox` reste le point d’entrée compatible pendant l’extraction.
