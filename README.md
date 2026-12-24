# thystips.proxmox

Ansible collection to install and configure **Proxmox Virtual Environment (PVE)**
nodes and clusters on Debian servers.

This collection succeeds the community role
[`lae.proxmox`](https://galaxy.ansible.com/lae/proxmox) by Musee Ullah,
repackaged under the `thystips` namespace. It decomposes the monolithic role
into eight specialized, composable sub-roles for different Proxmox use cases,
adding flexibility while keeping `pve_*` variable compatibility. The `proxmox`
umbrella role orchestrates the sub-roles, each of which can also run standalone,
so existing playbooks need only a one-line role change. Current status: alpha
(`0.0.1-alpha.2`).

Documentation: <https://thystips.github.io/ansible-collection-proxmox/branch/main/>

## Roles

The umbrella role [`thystips.proxmox.proxmox`](roles/proxmox/README.md)
orchestrates the eight sub-roles below via `include_role` (see
[docs/architecture.md](docs/architecture.md)). Each sub-role also works
standalone.

| Role | Description |
|------|-------------|
| [`thystips.proxmox.proxmox`](roles/proxmox/README.md) | Umbrella orchestrator: runs the eight sub-roles in order, preserving `lae.proxmox` compatibility (`pve_*` variables). |
| [`thystips.proxmox.repository`](roles/repository/README.md) | Proxmox VE and Ceph APT repositories (deb822) and packaging keys. |
| [`thystips.proxmox.install`](roles/install/README.md) | Distribution variables, system upgrades, kernel pinning, and PVE package installation. |
| [`thystips.proxmox.cluster`](roles/cluster/README.md) | Pre-install SSH/hosts setup, cluster creation/join (`pvecm`), and HA groups. |
| [`thystips.proxmox.kernel`](roles/kernel/README.md) | Kernel updates/reboots, old kernel cleanup, IPMI/NMI watchdog, and ZFS module setup. |
| [`thystips.proxmox.pcie`](roles/pcie/README.md) | PCIe passthrough (VFIO, IOMMU, GVT-g mediated devices). |
| [`thystips.proxmox.ceph`](roles/ceph/README.md) | Ceph monitors/managers, OSDs, CRUSH rules, pools, and CephFS. |
| [`thystips.proxmox.pve`](roles/pve/README.md) | PVE API configuration: access (pools, roles, groups, users, tokens, ACLs), realms, storage, `datacenter.cfg`, and metric servers. |
| [`thystips.proxmox.ssl`](roles/ssl/README.md) | TLS certificate and private key installation for `pveproxy`. |

See [docs/roles.md](docs/roles.md) for the full inventory of role files and
collection modules.

## Migration from `lae.proxmox`

Change the role reference in your playbooks:

```yaml
- hosts: pve
  roles:
    # - role: lae.proxmox          # before
    - role: thystips.proxmox.proxmox  # after
```

Install the collection:

```bash
ansible-galaxy collection install git+https://github.com/thystips/ansible-collection-proxmox.git,main
```

Variable names (`pve_*`) are unchanged at this stage: the umbrella role and its
sub-roles consume them as-is. See [docs/migration.md](docs/migration.md) for the
full mapping and deprecation roadmap.

## Requirements

- Ansible >= 2.21 (see `meta/runtime.yml`)
- Target hosts: Debian bullseye/bookworm/trixie (11/12/13) running PVE 7/8/9,
  with Python 3.9+ on targets (required by ansible-core 2.21; see the role
  README for the full support matrix)

## Development Tooling

`pyproject.toml` and `uv.lock` pin every Python tool used locally and in CI
(`ansible-core`, `ansible-lint`, `antsibull-changelog`, `pyyaml`, `jmespath`).
Install [uv](https://docs.astral.sh/uv/), then:

```sh
uv sync --locked
ansible-galaxy collection install \
  "ansible.posix:>=2.2.2,<3" \
  "community.general:>=14.0.1,<15" \
  "ansible.utils:>=6.1.1,<7"
uv run python -m unittest discover -s tests/unit
uv run ansible-lint
uv run antsibull-changelog lint
```

`ansible-galaxy` collections are not managed by uv. The unit tests run real
playbooks, so they need every collection declared in `galaxy.yml`, exactly as
the CI workflows install them; without them the runtime tests fail on
`ansible.posix.authorized_key` and the `ansible.utils.ipaddr` filter. The
Molecule scenarios install this checkout plus `community.general` only.

CI installs the same locked versions with `uv sync --locked`. To bump a tool,
edit `pyproject.toml`, run `uv lock`, and commit both files together.

If `thystips.proxmox` is also installed in `~/.ansible/collections`, `ansible-lint`
can lint that copy instead of this checkout. Point `ANSIBLE_COLLECTIONS_PATH` at a
directory that links this checkout, as the `lint` workflow does:

```sh
mkdir -p /tmp/colls/ansible_collections/thystips
ln -sfn "$PWD" /tmp/colls/ansible_collections/thystips/proxmox
ANSIBLE_COLLECTIONS_PATH=/tmp/colls uv run ansible-lint
```

## Molecule Tests

Three global Molecule scenarios (`extensions/molecule/default/`,
`extensions/molecule/vm/`, and `extensions/molecule/ceph-cluster/`) apply the
full `thystips.proxmox.proxmox` umbrella role (all eight sub-roles:
`repository`, `install`, `cluster`, `kernel`, `pcie`, `ceph`, `pve`, `ssl`).
The Molecule driver is `default`; `create.yml` / `destroy.yml` drive the local
`incus` CLI.

**`default` scenario — fast container iteration:**

```sh
PVE_MOLECULE_ALLOW_PRIVILEGED=1 molecule test -s default
```

Privileged Debian 12 **Incus container**. This is the fastest scenario, but a
container shares the host kernel: kernel/module tasks are skipped
(`ANSIBLE_SKIP_TAGS=skiponlxc`), old kernel purge is disabled, and
`/lib/modules` is bind-mounted read-only (see
`extensions/molecule/default/group_vars/all.yml` and the header of
`create.yml`). Host prerequisites: a working local Incus daemon and
`/lib/modules/$(uname -r)` present on the host.

⚠️ **Privileged container warning**: the container runs with
`security.privileged=true`, nesting, and read-write `/proc`, `/sys`, and cgroup
mounts, giving it near-root capabilities on the host. `create.yml` **refuses to
start** without the explicit opt-in `PVE_MOLECULE_ALLOW_PRIVILEGED=1`. Use it
only on a dedicated, non-shared machine.

**`vm` scenario — full-fidelity validation (recommended path for kernel validation):**

```sh
molecule test -s vm
```

Incus VM (`incus launch --vm`) with a **dedicated kernel**: no workarounds, the
softdog watchdog modprobe runs for real, and the VM is fully isolated from the
host. Prerequisite: `/dev/kvm` accessible on the host. Default resources:
4 vCPU, 8 GiB RAM, 20 GiB disk, overridable via `PVE_VM_CPU`, `PVE_VM_MEMORY`,
and `PVE_VM_DISK`. The first run downloads the VM image (`images:debian/12/cloud`
disk-kvm variant).

**`ceph-cluster` scenario — 3-node PVE 8 + Ceph cluster (VMs):**

```sh
molecule test -s ceph-cluster
```

Three Debian 12 Incus VMs (`pve-ceph1`, `pve-ceph2`, `pve-ceph3`) with their own
kernels, installed with Proxmox VE 8 and grouped in the `pve` inventory group.
Default resources per VM: **4 vCPU**, **8 GiB RAM**, **20 GiB root disk**, and a
dedicated **20 GiB OSD block volume** (`pve-ceph1-osd`, `pve-ceph2-osd`,
`pve-ceph3-osd`) created in the Incus `default` pool and attached to the VM.
The OSD is referenced by its stable `/dev/disk/by-id/scsi-0QEMU_QEMU_HARDDISK_incus_osd`
symlink because `/dev/sdX` names are not deterministic. Total across the three
VMs: **12 vCPU**, **24 GiB RAM**, and **120 GiB storage** (60 GiB root disks +
60 GiB OSD volumes). Overridable via `PVE_CEPH_CPU`, `PVE_CEPH_MEMORY`,
`PVE_CEPH_DISK`, and `PVE_CEPH_OSD_DISK`.

The `molecule test` sequence covers creating the three VMs and three OSD
volumes, `pvecm`/corosync clustering (three nodes, quorum), Ceph (three MONs in
quorum, one active MGR + two standbys, three OSDs `up`/`in`, `HEALTH_OK`, RBD
pool `e2e-rbd` with `size=3`/`min_size=2`, 32 PGs, autoscale disabled),
`idempotence`, `verify`, and final `destroy`. Host prerequisites: `/dev/kvm`
accessible, a working local Incus daemon, and at least **120 GiB of free disk
space** on the Incus `default` pool storage (plus headroom for the cloud image
and downloaded packages).

⚠️ **Dedicated test host**: this scenario deploys a full three-VM PVE/Ceph
cluster and creates/deletes block volumes in the `default` pool. Pre-existing
resources are never adopted or deleted: verify that `pve-ceph1`, `pve-ceph2`,
`pve-ceph3`, and volumes `pve-ceph1-osd`, `pve-ceph2-osd`, `pve-ceph3-osd` are
unused on `local:` before running.

**Common guardrails:**

- **Local Incus remote only**: all `incus` commands and the connection plugin
  (`ansible_incus_remote: local`) explicitly target `local:`, even if the
  user's default Incus remote points to a remote server.
- **No adoption of pre-existing resources**: `create.yml` fails if `pve-node1`,
  `pve-vm1`, `pve-ceph1`/`2`/`3`, or any `pve-ceph1-osd`/`2-osd`/`3-osd` volume
  already exists on `local:`. Created instances (and OSD volumes for
  `ceph-cluster`) carry the marker `user.molecule-scenario=default`, `vm`, or
  `ceph-cluster`. `destroy.yml` (also run at the start of `molecule test`)
  deletes only instances and volumes with that exact marker; missing volumes are
  ignored.
- **No persistent secrets in Git**: disposable one-day CA and TLS certificates
  are generated in `extensions/molecule/<scenario>/files/ssl/`, ignored by
  `.gitignore` (`extensions/molecule/**/files/`) and excluded from the Galaxy
  build (`build_ignore`). The `admin@pve` password is a disposable test
  credential scoped to the ephemeral node.

⚠️ **Heavy workloads**: these scenarios install a full Proxmox VE stack
(`dist-upgrade` + `proxmox-ve` and dependencies). Expect several minutes per run
(longer for VMs, especially three nodes) and several GB of downloaded images and
packages.

The `default` and `vm` scenarios are intentionally **single-node**, with
clustering, ZFS, Ceph, and the IPMI watchdog disabled (see each scenario's
`group_vars/all.yml`; the reasons differ per scenario). The `ceph-cluster`
scenario extends this baseline to three nodes with `pvecm` clustering, Ceph, and
the `softdog` watchdog enabled.

Molecule scenarios do not run in CI; run them locally on a test machine. Use the
`vm` scenario to test real kernel behavior (ZFS, IPMI watchdog, modules).

## Release

See [docs/release.md](docs/release.md) for changelog preparation, CI gates before
publication, and required validations (ThysTips / E2E).

## Credits

Thanks to Musee Ullah ([@lae](https://github.com/lae)) and the
[upstream `lae.proxmox` contributors](https://github.com/lae/ansible-role-proxmox/graphs/contributors)
for the original role this collection builds on.

## License

The collection as a combined work is distributed under GPL-3.0-or-later — see
[LICENSE](LICENSE). Upstream code originally published under MIT remains
available under MIT in [LICENSE-MIT](LICENSE-MIT); imported Apache-2.0 code
(`pve_ceph_volume`) is documented in [LICENSE_IMPORTS](LICENSE_IMPORTS), with
the full Apache 2.0 license text in [LICENSE-APACHE](LICENSE-APACHE).
