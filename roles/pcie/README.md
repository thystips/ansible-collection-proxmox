# thystips.proxmox.pcie

Configures PCIe passthrough on Proxmox VE hosts: VFIO kernel command line
arguments in `/etc/default/grub`, `modprobe.d` options (vfio, blacklists, kvm
MSR handling, unsafe interrupt remapping), the required module list in
`/etc/modules`, and GVT-g mediated device support. Runs `update-grub` and
`update-initramfs` when the configuration changes.

This role is part of the [`thystips.proxmox`](https://git.thystips.cloud/ThysTips_org/ansible-collection-proxmox)
collection and is usually invoked via the umbrella `proxmox` role
(`thystips.proxmox.proxmox`), but it can also be used standalone. It does
nothing unless `pve_pcie_passthrough_enabled` is `true` (standalone runs exit
before modifying any file or notifying handlers).

## Variables

| Variable | Type | Default | Description |
|----------|------|---------|-------------|
| `pve_pcie_passthrough_enabled` | bool | `false` | Enable PCIe passthrough configuration |
| `pve_iommu_passthrough_mode` | bool | `false` | Add `iommu=pt` (passthrough mode) to the kernel command line |
| `pve_iommu_unsafe_interrupts` | bool | `false` | Allow unsafe interrupt remapping (`allow_unsafe_interrupts=1`) |
| `pve_mediated_devices_enabled` | bool | `false` | Enable GVT-g mediated devices (iGVT-g kernel options, `kvmgt`/`mdev` modules) |
| `pve_pcie_ovmf_enabled` | bool | `false` | Disable VGA arbitration for OVMF/UEFI guests (`disable_vga=1`) |
| `pve_pci_device_ids` | list | `[]` | PCI device IDs to bind to `vfio-pci` (items with an `id` key) |
| `pve_vfio_blacklist_drivers` | list | `[]` | Host drivers to blacklist in favour of `vfio-pci` (items with a `name` key) |
| `pve_pcie_ignore_msrs` | bool | `false` | Set `ignore_msrs=1` for `kvm` |
| `pve_pcie_report_msrs` | bool | `true` | Report ignored MSRs (`report_ignored_msrs=0` when disabled) |

## Example

```yaml
- name: Enable PCIe passthrough
  ansible.builtin.include_role:
    name: thystips.proxmox.pcie
  when: pve_pcie_passthrough_enabled | bool
```
