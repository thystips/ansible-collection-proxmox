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

Les variables `pve_*` sont conservées par le rôle umbrella et ses 8 sous-rôles
(`repository`, `install`, `cluster`, `kernel`, `pcie`, `ceph`, `pve`, `ssl`),
déjà extraits en `0.0.1-alpha.x`.

Seules exceptions et adaptations à connaître :

- `pve_check_for_kernel_update` a été retirée des defaults et de la
  documentation : elle était sans effet depuis le remplacement du script
  upstream `check_kernel_update.sh` par le module `collect_kernel_info` (le
  reboot reste piloté par `pve_reboot_on_kernel_update`). La définir dans un
  playbook existant est sans danger, la variable est simplement ignorée.
- Les handlers ont été renommés en casse capitalisée (`Update GRUB`,
  `Update initramfs`, `Restart pveproxy`, `Restart watchdog-mux`, `Restart zfs-zed`,
  `Reload SSH server configuration`). Tout `notify` externe utilisant les anciens
  noms en minuscules doit être mis à jour.
- Les appels aux modules custom utilisent désormais le FQCN
  `thystips.proxmox.<module>` ; les modules sont dans `plugins/modules/`.

Les renommages éventuels de variables seront introduits avec une période de
double support et des notes de deprecation.

## Roadmap de deprecation

1. `0.0.1-alpha.x` : packaging collection, extraction des 8 sous-rôles orchestrés
   par `thystips.proxmox.proxmox`, tests unitaires, sanity et scénarios Molecule.
2. `0.0.1-beta.x` : stabilisation des interfaces et de la documentation des sous-rôles.
3. `0.0.1` : interface compatible stable.
4. `0.x` suivants : dépréciations annoncées et documentées.
5. `1.0.0` : retrait possible du rôle umbrella ou des variables legacy.
