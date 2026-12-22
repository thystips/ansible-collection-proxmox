# thystips.proxmox.pcie

Configures PCIe passthrough on Proxmox VE hosts: VFIO kernel command-line
arguments in `/etc/default/grub`, `modprobe.d` options (VFIO, driver
blacklists, KVM MSR handling, unsafe interrupt remapping), required modules in
`/etc/modules`, and GVT-g mediated device support. Runs `update-grub` and
`update-initramfs` when configuration changes.

This role is part of the [`thystips.proxmox`](https://github.com/thystips/ansible-collection-proxmox)
collection. It usually runs via the `proxmox` umbrella role
(`thystips.proxmox.proxmox`) but also works standalone. It does nothing unless
`pve_pcie_passthrough_enabled` is `true` (standalone runs exit before modifying
any file or notifying handlers).

## Variables

| Variable | Type | Default | Description |
|----------|------|---------|-------------|
| `pve_pcie_passthrough_enabled` | bool | `false` | Enable PCIe passthrough configuration |
| `pve_iommu_passthrough_mode` | bool | `false` | Add `iommu=pt` (passthrough mode) to the kernel command line |
| `pve_iommu_unsafe_interrupts` | bool | `false` | Allow unsafe interrupt remapping (`allow_unsafe_interrupts=1`) |
| `pve_mediated_devices_enabled` | bool | `false` | Enable GVT-g mediated devices (iGVT-g kernel options, `kvmgt`/`mdev` modules) |
| `pve_pcie_ovmf_enabled` | bool | `false` | Disable VGA arbitration for OVMF/UEFI guests (`disable_vga=1`) |
| `pve_pci_device_ids` | list | `[]` | PCI device IDs to bind to `vfio-pci` (items with an `id` key) |
| `pve_vfio_blacklist_drivers` | list | `[]` | Host drivers to blacklist in favor of `vfio-pci` (items with a `name` key) |
| `pve_pcie_ignore_msrs` | bool | `false` | Set `ignore_msrs=1` for `kvm` |
| `pve_pcie_report_msrs` | bool | `true` | Report ignored MSRs (`report_ignored_msrs=0` when disabled) |

## Example

```yaml
- name: Enable PCIe passthrough
  ansible.builtin.include_role:
    name: thystips.proxmox.pcie
  when: pve_pcie_passthrough_enabled | bool
```

## License

GPL-3.0-or-later — see [LICENSE](../../LICENSE).
Upstream code remains available under the MIT license in [LICENSE-MIT](../../LICENSE-MIT); imported Apache-2.0 code is documented in [LICENSE_IMPORTS](../../LICENSE_IMPORTS).
