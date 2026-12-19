# Migration from `lae.proxmox`

## Installation

Development install from the future GitHub repository (`main` branch):

```bash
ansible-galaxy collection install git+https://github.com/thystips/ansible-collection-proxmox.git,main
```

Future Galaxy install (after publication):

```bash
ansible-galaxy collection install thystips.proxmox
```

## Role reference

Before:

```yaml
- hosts: pve
  roles:
    - role: lae.proxmox
```

After:

```yaml
- hosts: pve
  roles:
    - role: thystips.proxmox.proxmox
```

## Variables

The umbrella role and its eight sub-roles (`repository`, `install`, `cluster`,
`kernel`, `pcie`, `ceph`, `pve`, `ssl`), extracted in `0.0.1-alpha.x`, keep the
`pve_*` variables.

Exceptions and required adaptations:

- `pve_check_for_kernel_update` was removed from defaults and documentation:
  it had no effect after the upstream `check_kernel_update.sh` script was
  replaced by the `collect_kernel_info` module. Reboots remain controlled by
  `pve_reboot_on_kernel_update`. Defining `pve_check_for_kernel_update` in an
  existing playbook is harmless; it is ignored.
- Handlers now use capitalized names (`Update GRUB`, `Update initramfs`,
  `Restart pveproxy`, `Restart watchdog-mux`, `Restart zfs-zed`,
  `Reload SSH server configuration`). Update any external `notify` that uses
  the old lowercase names.
- Custom module calls use the FQCN `thystips.proxmox.<module>`; modules live in
  `plugins/modules/`.

Future variable renames will include a dual-support period and deprecation notes.

## Deprecation roadmap

1. `0.0.1-alpha.x`: collection packaging, eight sub-roles orchestrated by `thystips.proxmox.proxmox`, unit, sanity, and Molecule tests.
2. `0.0.1-beta.x`: stabilize sub-role interfaces and documentation.
3. `0.0.1`: stable compatible interface.
4. Later `0.x` releases: announced and documented deprecations.
5. `1.0.0`: possible removal of the umbrella role or legacy variables.
