# ansible-role-proxmox-kernel

Manage Proxmox VE kernel updates, kernel modules, the HA watchdog, and ZFS
kernel configuration (modprobe, module loading at boot, ZED notifications).

This role is part of the [`thystips.proxmox`](https://github.com/thystips/ansible-collection-proxmox)
collection. It usually runs via the `proxmox` umbrella role
(`thystips.proxmox.proxmox`) but also works standalone.

## Variables

| Variable | Type | Default | Description |
|----------|------|---------|-------------|
| `pve_reboot_on_kernel_update` | bool | `false` | Reboot the node when a newer PVE kernel is installed |
| `pve_reboot_on_kernel_update_delay` | int | `60` | Pre/post reboot delay (seconds) for the kernel-update reboot |
| `pve_remove_old_kernels` | bool | `true` | Remove old Debian/PVE kernel packages |
| `pve_watchdog` | string | `none` | PVE HA Manager watchdog: `none` (stop the static `watchdog-mux` unit and unload `softdog`; refused while `pve-ha-lrm` or `pve-ha-crm` is running), `softdog`, `ipmi`, `i6300esb` or `iTCO_wdt` (validated before any write) |
| `pve_watchdog_ipmi_action` | string | `power_cycle` | `action` parameter of the `ipmi_watchdog` module |
| `pve_watchdog_ipmi_timeout` | int | `10` | `timeout` parameter of the `ipmi_watchdog` module |
| `pve_zfs_enabled` | bool | `no` | Load the ZFS module and write its modprobe configuration |
| `pve_zfs_options` | string | *(undefined)* | Parameters to pass to the ZFS module |
| `pve_zfs_zed_email` | string | *(undefined)* | Email address for ZFS event daemon notifications |
| `pve_pcie_passthrough_enabled` | bool | `false` | Keep VFIO/IOMMU kernel module configuration (set `true` to manage it via the `proxmox` role) |
| `pve_iommu_passthrough_mode` | bool | `false` | Enable IOMMU passthrough mode |
| `pve_iommu_unsafe_interrupts` | bool | `false` | Allow unsafe interrupts for IOMMU |
| `pve_mediated_devices_enabled` | bool | `false` | Enable mediated devices (GVT-g) |
| `pve_pcie_ovmf_enabled` | bool | `false` | Enable OVMF for PCI passthrough |
| `pve_pci_device_ids` | list | `[]` | PCI device IDs to bind to VFIO |
| `pve_vfio_blacklist_drivers` | list | `[]` | Drivers to blacklist for VFIO |
| `pve_pcie_ignore_msrs` | bool | `false` | Set `kvm ignore_msrs` |
| `pve_pcie_report_msrs` | bool | `true` | Set `kvm report_ignored_msrs` |
| `pve_cluster_enabled` | bool | `no` | Throttle kernel-update reboots across the cluster |
| `pve_hooks` | dict | `{}` | Optional hooks; `zfs_post_install` runs after ZFS configuration |

### Watchdog

`pve_watchdog` is validated against the allowlist above before any file is
written; unknown values fail the play explicitly.

- `none` (default; also unset or `null`) stops `watchdog-mux`, unloads
  `softdog`, and removes any `WATCHDOG_MODULE` line from
  `/etc/default/pve-ha-manager` without restarting `watchdog-mux`. Upstream
  `watchdog-mux.service` is a `static` unit (`WantedBy=pve-ha-crm.service
  pve-ha-lrm.service`): it is stopped, never disabled or masked (disabling a
  static unit is a no-op that reports `changed` on every run), and keeping HA
  stopped prevents it from pulling `watchdog-mux` back in.
  `WATCHDOG_MODULE=none` is never written because `watchdog-mux` would still
  open `/dev/watchdog` whenever a watchdog device exists. With `none`, PVE HA
  runs without a watchdog (no watchdog reset on hang).
  Before any write or service change, `ansible.builtin.service_facts` checks
  `pve-ha-lrm` and `pve-ha-crm` (including their systemd `.service` unit names):
  `none` is refused while either service is running. Drain and disable HA (or
  stop both services) first, because stopping `watchdog-mux` under active HA can
  exit without magic-close/fencing and lose the watchdog socket.
- `softdog`, `i6300esb`, and `iTCO_wdt` load the named kernel module and set
  `WATCHDOG_MODULE` accordingly (`iTCO_wdt` is the hardware watchdog module
  documented in the Proxmox VE HA guide).
- `ipmi` disables the NMI watchdog, loads `ipmi_watchdog` with the
  `pve_watchdog_ipmi_*` parameters above, and sets `WATCHDOG_MODULE=ipmi_watchdog`.

Switching from `ipmi` to any other `pve_watchdog` value stops `watchdog-mux` and
unloads a still-loaded `ipmi_watchdog` module before applying the new
configuration.

## Example usage

```yaml
- hosts: proxmox
  tasks:
    - name: Manage Proxmox kernel
      ansible.builtin.include_role:
        name: thystips.proxmox.kernel
      vars:
        pve_reboot_on_kernel_update: true
        pve_watchdog: ipmi
        pve_zfs_enabled: true
```

## License

GPL-3.0-or-later — see [LICENSE](../../LICENSE).
Upstream code remains available under the MIT license in [LICENSE-MIT](../../LICENSE-MIT); imported Apache-2.0 code is documented in [LICENSE_IMPORTS](../../LICENSE_IMPORTS).
