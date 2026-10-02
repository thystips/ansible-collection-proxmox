# Architecture de `thystips.proxmox`

## Étape actuelle : compatibilité

La collection démarre comme une réorganisation du rôle upstream
[`lae.proxmox`](https://galaxy.ansible.com/lae/proxmox).

Le rôle historique est conservé tel quel sous :

```yaml
- role: thystips.proxmox.proxmox
```

Objectif : permettre une migration immédiate depuis `lae.proxmox` sans renommer les
variables `pve_*` ni réécrire les playbooks.

## Cible : sous-rôles spécialisés

Le rôle monolithique sera découpé progressivement :

| Sous-rôle cible | Périmètre |
|---|---|
| `repository` | Dépôts Proxmox, clés APT, packages de base |
| `install` | Installation PVE, noyau, watchdogs, modules |
| `cluster` | Création/jointure de cluster, SSH, quorum |
| `ceph` | Installation/configuration Ceph |
| `identity` | Realm, utilisateurs, groupes, ACL, pools |
| `storage` | Stockages Proxmox |
| `metrics` | Serveurs de métriques |
| `ssl` | Certificats et configuration HTTPS |

Le rôle `thystips.proxmox.proxmox` restera le point d’entrée compatible et orchestrera
les sous-rôles pendant la transition.

## Règles de migration

1. Une étape = un sous-rôle extrait + tests.
2. Le rôle compat doit continuer à fonctionner après chaque étape.
3. Les variables publiques existantes restent supportées jusqu’à annonce de deprecation.
4. Les modules Python seront déplacés vers `plugins/modules/` seulement après stabilisation
   de l’interface.
