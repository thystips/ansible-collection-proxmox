# Migration depuis `lae.proxmox`

## Installation

Depuis le repo Forgejo pendant le développement :

```bash
ansible-galaxy collection install git+https://git.thystips.cloud/ThysTips_org/ansible-collection-proxmox.git,feat/collection
```

Après publication Galaxy :

```bash
ansible-galaxy collection install thystips.proxmox
```

## Changement de rôle

Avant :

```yaml
- hosts: pve
  roles:
    - role: lae.proxmox
```

Après :

```yaml
- hosts: pve
  roles:
    - role: thystips.proxmox.proxmox
```

## Variables

À ce stade, les variables `pve_*` sont conservées telles quelles par le rôle de
compatibilité.

Les renommages éventuels seront introduits seulement lors de l’extraction des
sous-rôles, avec une période de double support et des notes de deprecation.

## Roadmap de deprecation

1. `2.0.0-alpha.x` : packaging collection, rôle compat.
2. `2.0.0-beta.x` : extraction progressive des sous-rôles.
3. `2.0.0` : interface compatible stable.
4. `2.x` suivants : dépréciations annoncées et documentées.
5. `3.0.0` : retrait possible du rôle monolithique ou des variables legacy.
