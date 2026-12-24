[![GitHub Collection](https://img.shields.io/badge/GitHub-thystips.proxmox-blue.svg)](https://github.com/thystips/ansible-collection-proxmox)

thystips.proxmox.proxmox
=======================

Installs and configures Proxmox Virtual Environment 7.x/8.x/9.x on Debian servers.

Part of the [`thystips.proxmox`](https://github.com/thystips/ansible-collection-proxmox)
collection, based on the upstream [`lae.proxmox`](https://galaxy.ansible.com/lae/proxmox)
role by Musee Ullah. Splitting the monolithic role into specialized sub-roles
adds the flexibility to run only the pieces needed for a given use case, either
standalone or composed together. In `0.0.1-alpha.2`, this umbrella role
orchestrates the collection's eight sub-roles (`repository`, `install`,
`cluster`, `kernel`, `pcie`, `ceph`, `pve`, `ssl`) via `include_role` while
keeping the `pve_*` variables documented below.

Deploys and manages single-node PVE installations and PVE clusters (3+ nodes) on
Debian Bullseye (11), Bookworm (12) and Trixie (13) with Python 3.9+ on target
hosts (required by ansible-core 2.21). Configurable features:

  - PVE RBAC definitions (roles, groups, users, and access control lists)
  - PVE Storage definitions
  - [`datacenter.cfg`][datacenter-cfg]
  - HTTPS certificates for the Proxmox Web GUI (BYO)
  - PVE repository selection (e.g. `pve-no-subscription` or `pve-enterprise`)
  - Watchdog modules (IPMI and NMI) with applicable pve-ha-manager config
  - ZFS module setup and ZED notification email

With clustering enabled, this role does (or allows you to do) the following:

  - Ensure all hosts can connect to one another as root over SSH
  - Initialize a new PVE cluster (or possibly adopt an existing one)
  - Create or add new nodes to a PVE cluster
  - Setup Ceph on a PVE cluster
  - Create and manage high availability groups

WARNING: Support for servers provisioned using the Proxmox ISO installer is limited. Use Debian as your base.

## Quickstart

This role configures and manages a [Proxmox VE cluster][pve-cluster] (see the
example playbook below) or a single-node Proxmox server.

Prerequisites: [Ansible installed][install-ansible] on a control machine
separate from the target host (the installation reboots the target mid-run).

Save this playbook as `install_proxmox.yml`:

    - hosts: all
      become: True
      roles:
        - role: geerlingguy.ntp
          vars:
            ntp_manage_config: true
            ntp_servers:
              - clock.sjc.he.net,
              - clock.fmt.he.net,
              - clock.nyc.he.net
        - role: thystips.proxmox.proxmox
          vars:
            pve_group: all
            pve_reboot_on_kernel_update: true

Install the collection and an NTP role (use the Git URL while in alpha):

    ansible-galaxy collection install git+https://github.com/thystips/ansible-collection-proxmox.git,main
    ansible-galaxy role install geerlingguy.ntp

Run the installation:

    ansible-playbook install_proxmox.yml -i $SSH_HOST_FQDN, -u $SSH_USER

Pass `-K` if `SSH_USER` needs a sudo password, and `-k` for SSH password
authentication instead of public key auth (requires `sshpass`). Export
`SSH_HOST_FQDN` and `SSH_USER` first or replace them inline. Keep the trailing
comma in `-i $SSH_HOST_FQDN,`: it passes an inline host list rather than a path
to an inventory file.

When complete, the Proxmox VE web UI is available at
`https://$SSH_HOST_FQDN:8006`.

## Deploying a fully-featured PVE 9.x cluster

Create a playbook directory (for example, `lab-cluster`) with this layout:

```
lab-cluster/
├── files
│   └── pve01
│       ├── lab-node01.local.key
│       ├── lab-node01.local.pem
│       ├── lab-node02.local.key
│       ├── lab-node02.local.pem
│       ├── lab-node03.local.key
│       └── lab-node03.local.pem
├── group_vars
│   ├── all
│   └── pve01
├── inventory
├── roles
│   └── requirements.yml
├── site.yml
└── templates
    └── interfaces-pve01.j2
```

The `.key` and `.pem` files are the TLS private keys and certificates used to
configure the Proxmox web interface on every node. They are optional if you keep
the certificates signed by Proxmox's internal CA. Encrypt private keys with
Ansible Vault and pass the Vault password when running the playbook:

    ansible-vault encrypt files/pve01/*.key

Define the cluster hosts in `inventory` (use one inventory group per cluster):

```
[pve01]
lab-node01.local
lab-node02.local
lab-node03.local
```

Declare role dependencies in `roles/requirements.yml` (skip NTP if it is already
configured by other means):

```
---
- src: geerlingguy.ntp
```

Install the collection from Git (while in alpha), then the roles from
`roles/requirements.yml`:

    ansible-galaxy collection install git+https://github.com/thystips/ansible-collection-proxmox.git,main
    ansible-galaxy role install -r roles/requirements.yml

Configure NTP in `group_vars/all` (replace the servers as needed):

```
---
ntp_manage_config: true
ntp_servers:
  - lab-ntp01.local iburst
  - lab-ntp02.local iburst
```

Configure the cluster in `group_vars/pve01`:

```
---
pve_group: pve01
pve_watchdog: ipmi
pve_ssl_private_key: "{{ lookup('file', pve_group + '/' + inventory_hostname + '.key') }}"
pve_ssl_certificate: "{{ lookup('file', pve_group + '/' + inventory_hostname + '.pem') }}"
pve_cluster_enabled: yes
pve_groups:
  - name: ops
    comment: Operations Team
pve_users:
  - name: admin1@pam
    email: admin1@lab.local
    firstname: Admin
    lastname: User 1
    groups: [ "ops" ]
  - name: admin2@pam
    email: admin2@lab.local
    firstname: Admin
    lastname: User 2
    groups: [ "ops" ]
pve_acls:
  - path: /
    roles: [ "Administrator" ]
    groups: [ "ops" ]
pve_storages:
  - name: localdir
    type: dir
    content: [ "images", "iso", "backup" ]
    path: /plop
    prune_backups:
      - option: keep-last
        value: 4
pve_ssh_port: 22

interfaces_template: "interfaces-{{ pve_group }}.j2"
```

- `pve_group` (default `proxmox`) names the inventory group of cluster hosts
  (`pve01`). All hosts in this group must reach one another (including root SSH
  for clustering) and are clustered together. The PVE cluster name defaults to
  `pve_group` unless set via `pve_cluster_clustername`.
- `pve_watchdog` selects the PVE HA Manager watchdog. Allowed values:
  - `none` (default; also unset or `null`): stops `watchdog-mux`, unloads
    `softdog`, and removes `WATCHDOG_MODULE` from `/etc/default/pve-ha-manager`
    (PVE HA then runs without a watchdog on the node).
  - `softdog`: selects Proxmox's software watchdog.
  - `ipmi`: enables and configures the IPMI hardware watchdog (`ipmi_watchdog`).
  - `i6300esb` or `iTCO_wdt`: load the corresponding hardware watchdog module.
  - Any other value is rejected before writing files. Upstream
    `watchdog-mux.service` is `static` (`WantedBy=pve-ha-crm.service
    pve-ha-lrm.service`), so it is stopped rather than disabled or masked.
    **Guard:** `none` is rejected before any write or service change while
    `pve-ha-lrm` or `pve-ha-crm` is running (checked via
    `ansible.builtin.service_facts`, including systemd `.service` unit names).
    Drain and disable HA (or stop both services) first: stopping `watchdog-mux`
    under active HA can exit without magic-close/fencing and lose the watchdog
    socket.
- `pve_ssl_private_key` and `pve_ssl_certificate` set the TLS private key and
  certificate chain served by `pveproxy` (HTTPS web UI) on each node. Optional
  if you keep Proxmox's internal CA-signed certificates. This example reads file
  contents from the playbook directory (e.g. `files/pve01/lab-node01.key`);
  host variables can supply the contents instead.
- `pve_cluster_enabled` enables all cluster management tasks: creating a
  cluster if none exists or adding nodes to an existing cluster. Guards reject
  mixing nodes that already belong to clusters with different names.
- `pve_groups`, `pve_users`, and `pve_acls` grant local UNIX users (which must
  already exist) access to PVE and the Administrator role via the `ops` group.
  See [User and ACL Management](#user-and-acl-management).
- `pve_storages` creates and configures storage backends supported by
  [Proxmox][pvesm]. See [Storage Management](#storage-management).
- `pve_metric_servers` configures metric servers for the cluster (InfluxDB,
  Graphite, or other backends via Telegraf). See
  [Metrics Server Configuration](#metrics-server-configuration).
- `pve_ssh_port` (default `22`) sets the SSH port used for cluster
  communication when a new node joins; set it if SSH listens on a non-default
  port.
- `pve_manage_ssh` (default `true`) controls root SSH key exchange and SSH
  server configuration between cluster hosts. Set it to `false` to disable all
  SSH changes (for example, when another role manages SSH). **Warning:** `false`
  is not officially supported; you must replicate the changes normally made in
  `ssh_cluster_config.yml` and `pve_add_node.yml` yourself.
- `interfaces_template` sets the Jinja2 template path used to configure Debian
  networking (`/etc/network/interfaces`) from Ansible instead of manually or in
  PVE. Requires per-host network variables (such as IP addresses or DNS
  records). Leave undefined to skip network management. Example
  `templates/interfaces-pve01.j2`:

```
# {{ ansible_managed }}
auto lo
iface lo inet loopback

allow-hotplug enp2s0f0
iface enp2s0f0 inet manual

auto vmbr0
iface vmbr0 inet static
    address {{ lookup('dig', ansible_fqdn) }}
    gateway 10.4.0.1
    netmask 255.255.255.0
    bridge_ports enp2s0f0
    bridge_stp off
    bridge_fd 0

allow-hotplug enp2s0f1
auto enp2s0f1
iface enp2s0f1 inet static
    address {{ lookup('dig', ansible_hostname + "-clusternet.local") }}
    netmask 255.255.255.0
```

The `dig` lookup resolves an A record for each host (`lab-node01.local`) for the
VM bridge (`vmbr0`) and a second record (`lab-node01-clusternet.local`) for the
cluster/Ceph interface. Adapt the template to your network (bonding, separate
management/corosync, storage, and VM networks).

`site.yml` runs NTP on all hosts, configures networking on `pve01`, reboots to
apply network changes, and then runs the Proxmox role:

```
---
- hosts: all
  become: True
  roles:
    - geerlingguy.ntp

# Leave this out if you're not modifying networking through Ansible
- hosts: pve01
  become: True
  tasks:
    - name: Install bridge-utils
      apt:
        name: bridge-utils

    - name: Configure /etc/network/interfaces
      template:
        src: "{{ interfaces_template }}"
        dest: /etc/network/interfaces
      register: _configure_interfaces

    - block:
      - name: Reboot for networking changes
        shell: "sleep 5 && shutdown -r now 'Networking changes found, rebooting'"
        async: 1
        poll: 0

      - name: Wait for server to come back online
        wait_for_connection:
          delay: 15
      when: _configure_interfaces is changed

- hosts: pve01
  become: True
  roles:
    - thystips.proxmox.proxmox
```

**Batch requirement:** do not use `serial` (with a batch size smaller than the
cluster) or `--limit` omitting peers on the first play running
`thystips.proxmox.proxmox`. With `pve_manage_ssh: true` (the default), the
initial root SSH key exchange in `ssh_cluster_config.yml` reads every `pve_group`
host's public key from `hostvars` in a single pass, and an early assertion fails
if the current play batch does not contain the whole group. To apply network
changes and reboots one node at a time, use `serial: 1` only on the separate
networking play before this role runs, or schedule rolling reboots after cluster
creation in a separate serial play. Re-running this role in a `serial` play once
SSH trust exists requires adapting or disabling `pve_manage_ssh`
(`pve_manage_ssh: false` skips SSH management entirely; you must maintain SSH
config and join `known_hosts` trust yourself).

Install roles and Python dependencies:

    ansible-galaxy install -r roles/requirements.yml --force
    pip install jmespath

`jmespath` is required for clustering tasks. The `lookup('dig', ...)` example in
the network template also requires `dnspython` (`pip install dnspython`);
otherwise `dnspython` is not needed. `--force` updates already-installed roles to
their latest versions.

Run the playbook:

    ansible-playbook -i inventory site.yml -e '{"pve_reboot_on_kernel_update": true}'

Use `-e '{"pve_reboot_on_kernel_update": true}'` mainly on the first cluster
setup so hosts reboot into the PVE kernel. Omit it on subsequent runs and reboot
cluster nodes sequentially during maintenance instead.

Pass `-u <user>` to select the SSH user (e.g. `root`), `-k` for an SSH password,
and `-K` for a sudo password:

    ansible-playbook -i inventory site.yml -K -u admin1

This prompts for the sudo password, logs in as `admin1` with public key auth
(add `-k` for password auth), and runs the playbook. See **Ceph configuration**
to add Ceph storage afterwards.


## Example Playbook

Configures hosts in `pve01` as one cluster, enables the IPMI watchdog, and
reboots hosts when the kernel is updated (recommended only during installation;
reboot hosts serially during maintenance afterwards):

    - hosts: pve01
      become: True
      roles:
        - role: geerlingguy.ntp
          vars:
            ntp_manage_config: true
            ntp_servers:
              - clock.sjc.he.net,
              - clock.fmt.he.net,
              - clock.nyc.he.net
        - role: thystips.proxmox.proxmox
          vars:
            pve_group: pve01
            pve_cluster_enabled: yes
            pve_reboot_on_kernel_update: true
            pve_watchdog: ipmi

## Role Variables

*Default values: some defaults are computed at runtime and may differ from the values shown here.*

```
[variable]: [default] #[description/purpose]
pve_group: proxmox # host group that contains the Proxmox hosts to be clustered together
# Proxmox repository configuration
pve_repository:
  uris: http://download.proxmox.com/debian/pve
  suites: "{{ ansible_distribution_release }}"
  components: pve-no-subscription # change to enterprise if needed (although TODO further configuration may be needed)
# pve_repository_line: "" # apt-repository configuration, backward compatibility, prefer to use pve_repository instead
pve_remove_subscription_warning: true # patches the subscription warning messages in proxmox if you are using the community edition
pve_extra_packages: [] # Any extra packages you may want to install, e.g. ngrep
pve_run_system_upgrades: false # Let role perform system upgrades
pve_run_proxmox_upgrades: true # Let role perform Proxmox VE upgrades
pve_reboot_on_kernel_update: false # If set to true, will automatically reboot the machine on kernel updates
pve_reboot_on_kernel_update_delay: 60 # Number of seconds to wait before and after a reboot process to proceed with next task in cluster mode
pve_remove_old_kernels: true # Currently removes kernel from main Debian repository
# pve_default_kernel_version: # version to pin proxmox-default-kernel to (see https://pve.proxmox.com/wiki/Roadmap#Kernel_6.8)
pve_pcie_passthrough_enabled: false # Set this to true to enable PCIe passthrough.
pve_iommu_passthrough_mode: false # Set this to true to allow VMs to bypass the DMA translation. This might increase performance for IOMMU passthrough.
pve_iommu_unsafe_interrupts: false # Set this to true if your system doesn't support interrupt remapping.
pve_mediated_devices_enabled: false # Set this to true if your device supports GVT-g and you wish to enable split functionality.
pve_pcie_ovmf_enabled: false # Set this to true to enable GPU OVMF PCI passthrough.
pve_pci_device_ids: [] # List of PCI device IDs (see https://pve.proxmox.com/wiki/Pci_passthrough#GPU_Passthrough).
pve_vfio_blacklist_drivers: [] # List of device drivers to blacklist from the Proxmox host (see https://pve.proxmox.com/wiki/PCI(e)_Passthrough).
pve_pcie_ignore_msrs: false # Set this to true if passing through to Windows machine to prevent VM crashing.
pve_pcie_report_msrs: true # Set this to false to prevent dmesg system from logging msrs crash reports.
# Disable the HA watchdog (default): stops static watchdog-mux and unloads softdog.
# Refused while pve-ha-lrm or pve-ha-crm is running: drain/disable HA (or stop both services) first.
# Set to "softdog" for Proxmox's software watchdog, or "ipmi", "i6300esb", "iTCO_wdt" for a hardware watchdog.
pve_watchdog: none
pve_watchdog_ipmi_action: power_cycle # Can be one of "reset", "power_cycle", and "power_off".
pve_watchdog_ipmi_timeout: 10 # Number of seconds the watchdog should wait
pve_zfs_enabled: no # Specifies whether or not to install and configure ZFS packages
# pve_zfs_options: "" # modprobe parameters to pass to zfs module on boot/modprobe
# pve_zfs_zed_email: "" # Should be set to an email to receive ZFS notifications
pve_zfs_create_volumes: [] # List of ZFS Volumes to create (to use as PVE Storages). See section on Storage Management.
pve_ceph_enabled: false # Specifies whether or not to install and configure Ceph packages. See below for an example configuration.
# Proxmox Ceph Repository
pve_ceph_repository:
  uris: http://download.proxmox.com/debian/ceph-{{ pve_ceph_default_version }}
  suites: "{{ ansible_distribution_release }}"
  components: "{{ pve_ceph_debian_component }}"
#pve_ceph_repository_line: "" # apt-repository configuration, backward compatibility, prefer to use pve_ceph_repository instead
pve_ceph_network: "{{ (ansible_default_ipv4.network +'/'+ ansible_default_ipv4.netmask) | ansible.utils.ipaddr('net') }}" # Ceph public network
# pve_ceph_cluster_network: "" # Optional, if the ceph cluster network is different from the public network (see https://pve.proxmox.com/pve-docs/chapter-pveceph.html#pve_ceph_install_wizard)
pve_ceph_nodes: "{{ pve_group }}" # Host group containing all Ceph nodes
pve_ceph_mon_group: "{{ pve_group }}" # Host group containing all Ceph monitor hosts
pve_ceph_mgr_group: "{{ pve_ceph_mon_group }}" # Host group containing all Ceph manager hosts
pve_ceph_mds_group: "{{ pve_group }}" # Host group containing all Ceph metadata server hosts
pve_ceph_osds: [] # List of OSD disks
pve_ceph_pools: [] # List of pools to create
pve_ceph_fs: [] # List of CephFS filesystems to create
pve_ceph_crush_rules: [] # List of CRUSH rules to create
# pve_ssl_private_key: "" # Should be set to the contents of the private key to use for HTTPS
# pve_ssl_certificate: "" # Should be set to the contents of the certificate to use for HTTPS
pve_pools: [] # List of pools to manage in PVE. See section on User Management.
pve_roles: [] # Additional roles with specific privileges. See section on User Management.
pve_groups: [] # List of group definitions to manage in PVE. See section on User Management.
pve_users: [] # List of user definitions to manage in PVE. See section on User Management.
pve_user_tokens: [] # List of user API tokens to manage in PVE. See section on User Management.
pve_acls: [] # List of ACL definitions to manage in PVE. See section on User Management.
pve_storages: [] # List of storages to manage in PVE. See section on Storage Management.
pve_metric_servers: [] # List of metric servers to configure in PVE.
pve_datacenter_cfg: {} # Dictionary to configure the PVE datacenter.cfg config file.
pve_domains_cfg: [] # List of realms to use as authentication sources in the PVE domains.cfg config file.
pve_no_log: true # Set this to false if you need to debug the content via run logs for certain configuration tasks, such as for storage or SSL.
```

Set these variables to enable clustering:

```
pve_cluster_enabled: no # Set this to yes to configure hosts to be clustered together
pve_cluster_clustername: "{{ pve_group }}" # Should be set to the name of the PVE cluster
pve_manage_hosts_enabled : yes # Set this to no to NOT configure hosts file (case of using vpn and hosts file is already configured)
```

These variables provide corosync network addresses (`ring0_addr`/`ring1_addr` or
`link0_addr`/`link1_addr`, depending on the PVE version) as IPv4 or IPv6
addresses. You can also set [interface priorities][pvecm-network-priority] to
hint to corosync which interface should handle cluster traffic (lower numbers
mean higher priority). See the [Cluster Manager][pvecm-network] chapter in the
PVE documentation.

```
# pve_cluster_addr0: "{{ defaults to the default interface ipv4 or ipv6 if detected }}"
# pve_cluster_addr1: "another interface's IP address or hostname"
# pve_cluster_addr0_priority: 255
# pve_cluster_addr1_priority: 0
```

Set `datacenter.cfg` options with `pve_datacenter_cfg`:

```
pve_datacenter_cfg:
  keyboard: en-us
```

Configure [HA manager groups][ha-group] (deprecated since Proxmox VE 9.0):

```
pve_cluster_ha_groups: [] # List of HA groups to create in PVE.
```

This example creates a group `lab_node01` for resources assigned to `lab-node01`:

```
pve_cluster_ha_groups:
  - name: lab_node01
    comment: "My HA group"
    nodes: "lab-node01"
    nofailback: 0
    restricted: 0
```

All supported `datacenter.cfg` options are documented in the [Proxmox manual
datacenter.cfg section][datacenter-cfg].

Live reloading of network interfaces from the PVE web UI requires the
`ifupdown2` package, which replaces `ifupdown`. Add it via `pve_extra_packages`.

Configure authentication realms in `domains.cfg` with `pve_domains_cfg`. Without
this file, only `Linux PAM` and `Proxmox VE authentication server` are available.
Supported types are `pam`, `pve`, `ad`, and `ldap`. LDAP-based realms (LDAP and
Microsoft Active Directory) support automatic user/group sync with `sync: true`.
Pass extra `pveum realm sync` arguments with `sync_extra_opts` in
`pve_domains_cfg`; see the [Proxmox pveum CLI manual][pveum-realm-sync] for
available options.

Mark one realm as the default with `default: 1`:

```
pve_domains_cfg:
  - name: pam
    type: pam
    attributes:
      comment: Linux PAM standard authentication
  - name: pve
    type: pve
    attributes:
      comment: Proxmox VE authentication server
  - name: ad
    type: ad
    attributes:
      comment: Active Directory authentication
      domain: yourdomain.com
      server1: dc01.yourdomain.com
      default: 1
      secure: 1
      server2: dc02.yourdomain.com
  - name: ldap
    type: ldap
    sync: true
    sync_extra_opts: "--remove-vanished entry --scope both"
    attributes:
      comment: LDAP authentication
      base_dn: CN=Users,dc=yourdomain,dc=com
      bind_dn: "uid=svc-reader,CN=Users,dc=yourdomain,dc=com"
      bind_password: "{{ secret_ldap_svc_reader_password }}"
      server1: ldap1.yourdomain.com
      user_attr: uid
      secure: 1
      server2: ldap2.yourdomain.com
```

## Dependencies

This role does not install or configure NTP; configure it separately (for
example, with the `geerlingguy.ntp` role shown above).

Clustering uses the `json_query` filter, which requires `jmespath` on the
control host (`pip install jmespath` or your distribution's package, e.g.
`apt-get install python-jmespath`).

## User and ACL Management

Manage PVE users and groups on single nodes and clusters:

```
pve_groups:
  - name: Admins
    comment: Administrators of this PVE cluster
  - name: api_users
  - name: test_users
pve_users:
  - name: root@pam
    email: postmaster@pve.example
  - name: lae@pam
    email: lae@pve.example
    firstname: Musee
    lastname: Ullah
    groups: [ "Admins" ]
  - name: pveapi@pve
    password: "Proxmox789"
    groups:
      - api_users
  - name: testapi@pve
    password: "Test456"
    enable: no
    groups:
      - api_users
      - test_users
  - name: tempuser@pam
    expire: 1514793600
    groups: [ "test_users" ]
    comment: "Temporary user set to expire on 2018年  1月  1日 月曜日 00:00:00 PST"
    email: tempuser@pve.example
    firstname: Test
    lastname: User
```

Refer to the `plugins/modules/proxmox_user.py` [link][user-module] and
`plugins/modules/proxmox_group.py` [link][group-module] module documentation.

Manage API tokens for existing users with `pve_user_tokens`:

```
pve_user_tokens:
  - userid: pveapi@pve
    tokenid: terraform
    comment: Used by Terraform
    privsep: no # Share the privileges of pveapi@pve
  - userid: pveapi@pve
    tokenid: monitoring
    expire: 1893456000 # Defaults to 0 (never expires)
  - userid: pveapi@pve
    tokenid: legacy
    state: absent
```

Tokens with privilege separation (`privsep: yes`, the default) have no
privileges of their own; grant them permissions with `pve_acls`.

PVE reveals a token's secret only at creation time, so this role cannot retrieve
or rotate it later: existing tokens only update `comment`, `expire`, and
`privsep`. Secrets of tokens created during a run are stored in the
`pve_user_token_secrets` fact (a dictionary keyed by full token ID, e.g.
`pveapi@pve!terraform`) on the host that created them (the first cluster node).
Save them immediately, for example:

```
- name: Save newly created PVE API tokens
  ansible.builtin.copy:
    content: "{{ item.value }}"
    dest: "secrets/{{ item.key }}"
    mode: "0600"
  loop: "{{ pve_user_token_secrets | default({}) | dict2items }}"
  delegate_to: localhost
  no_log: true
```

Refer to the `plugins/modules/proxmox_user_token.py` [link][user-token-module]
module documentation.

Role and ACL parameters mostly accept lists:

```
pve_roles:
  - name: Monitoring
    privileges:
      - "Sys.Modify"
      - "Sys.Audit"
      - "Datastore.Audit"
      - "VM.Monitor"
      - "VM.Audit"
pve_acls:
  - path: /
    roles: [ "Administrator" ]
    groups: [ "Admins" ]
  - path: /pools/testpool
    roles: [ "PVEAdmin" ]
    users:
      - pveapi@pve
    groups:
      - test_users
  - path: /vms
    roles: [ "PVEVMAdmin" ]
    tokens:
      - pveapi@pve!monitoring
```

Refer to the `plugins/modules/proxmox_role.py` [link][role-module] and
`plugins/modules/proxmox_acl.py` [link][acl-module] module documentation.

## Storage Management

Manage PVE storage on single nodes and clusters. Supported types are `dir`,
`rbd`, `nfs`, `cephfs`, `lvm`, `lvmthin`, `zfspool`, `btrfs`, `cifs`, and `pbs`:

```
pve_storages:
  - name: dir1
    type: dir
    content: [ "images", "iso", "backup" ]
    path: /ploup
    disable: no
    prune_backups:
      - option: keep-last
        value: 4
  - name: ceph1
    type: rbd
    content: [ "images", "rootdir" ]
    nodes: [ "lab-node01.local", "lab-node02.local" ]
    username: admin
    pool: rbd
    krbd: yes
    monhost:
      - 10.0.0.1
      - 10.0.0.2
      - 10.0.0.3
  - name: nfs1
    type: nfs
    content: [ "images", "iso" ]
    server: 192.168.122.2
    export: /data
  - name: lvm1
    type: lvm
    content: [ "images", "rootdir" ]
    vgname: vg1
  - name: lvmthin1
    type: lvmthin
    content: [ "images", "rootdir" ]
    vgname: vg2
    thinpool: data
  - name: cephfs1
    type: cephfs
    content: [ "snippets", "vztmpl", "iso" ]
    nodes: [ "lab-node01.local", "lab-node02.local" ]
    monhost:
      - 10.0.0.1
      - 10.0.0.2
      - 10.0.0.3
  - name: pbs1
    type: pbs
    content: [ "backup" ]
    server: 192.168.122.2
    username: user@pbs
    password: PBSPassword1
    datastore: main
    namespace: Top/something # Optional
  - name: zfs1
    type: zfspool
    content: [ "images", "rootdir" ]
    pool: rpool/data
    sparse: true
    blocksize: 16k
  - name: btrfs1
    type: btrfs
    content: [ "images", "rootdir" ]
    nodes: [ "lab-node01.local", "lab-node02.local" ]
    path: /mnt/proxmox_storage
    is_mountpoint: true
  - name: cifs1
    server: cifs-host.domain.tld
    type: cifs
    content: [ "snippets", "vztmpl", "iso" ]
    share: sharename
    subdir: /subdir
    username: user
    password: supersecurepass
    domain: addomain.tld
  - name: empty-dir
    type: dir
    path: /mnt/empty-dir
    content: [ "images", "rootdir" ]
    create_subdirs: false
```

See the [Proxmox API viewer](https://pve.proxmox.com/pve-docs/api-viewer/index.html)
for all storage options.

`zfspool` supports only `images` and `rootdir` content. To store other content
types on a ZFS volume, create a `dir` storage at `/<POOL>/<VOLUME>` and list the
volume in `pve_zfs_create_volumes`. This example adds an `iso` storage on a ZFS
pool:

```
pve_zfs_create_volumes:
  - rpool/iso
pve_storages:
  - name: iso
    type: dir
    path: /rpool/iso
    content: [ "iso" ]
```

Refer to the `plugins/modules/proxmox_storage.py` [link][storage-module] module
documentation.

## Ceph configuration

**PVE Ceph management with this role is experimental.** It is not fully tested
in CI because CI lacks usable block devices for OSDs. Validate your configuration
in a test environment before production and report any issues.

Example Ceph configuration:

```
pve_ceph_enabled: true
pve_ceph_network: '172.10.0.0/24'
pve_ceph_cluster_network: '172.10.1.0/24'
pve_ceph_nodes: "ceph_nodes"
pve_ceph_osds:
  # OSD with everything on the same device
  - device: /dev/sdc
  # OSD with block.db/WAL on another device
  - device: /dev/sdd
    block.db: /dev/sdb1
  # encrypted OSD with everything on the same device
  - device: /dev/sdc
    encrypted: true
  # encrypted OSD with block.db/WAL on another device
  - device: /dev/sdd
    block.db: /dev/sdb1
    encrypted: true
  # NVME OSD
  - device: /dev/nvme0n1
    crush.device.class: NVMe
# Crush rules for different storage classes
# By default 'type' is set to host, you can find valid types at
# (https://docs.ceph.com/en/latest/rados/operations/crush-map/)
# listed under 'TYPES AND BUCKETS'
pve_ceph_crush_rules:
  - name: replicated_rule
    type: osd # This is an example of how you can override a pre-existing rule
  - name: ssd
    class: ssd
    type: osd
    min-size: 2
    max-size: 8
  - name: hdd
    class: hdd
    type: host
# 2 Ceph pools for VM disks which will also be defined as Proxmox storages
# Using different CRUSH rules
pve_ceph_pools:
  - name: ssd
    pgs: 128
    rule: ssd
    application: rbd
    storage: true
# This Ceph pool uses custom size/replication values
  - name: hdd
    pgs: 32
    rule: hdd
    application: rbd
    storage: true
    size: 2
    min-size: 1
# This Ceph pool uses custom autoscale mode : "off" | "on" | "warn"> (default = "warn")
  - name: vm-storage
    pgs: 128
    rule: replicated_rule
    application: rbd
    autoscale_mode: "on"
    storage: true
# This Ceph pool uses erasure-coding (EC) instead of replicated (default)
  - name: hydra-rbd1
    # For erasure code: size, min_size, and rule will be used for the
    # replicated *metadata* pool, but *not* for the erasure coded data pool.
    # See https://pve.proxmox.com/wiki/Deploy_Hyper-Converged_Ceph_Cluster
    size: 3
    min_size: 2
    autoscale_mode: "warn"
    storage: true
    application: rbd
    pgs: 1024
    # Using "erasure" will use pveceph to create a new error coding (EC) pool
    # plus the needed replicated pool to store the RBD omap and other metadata.
    # In the end, there will be a <pool name>-data and <pool name>-metadata pool.
    protection_strategy: "erasure-coding" # "replicated" (default) or "erasure-coding"
    k: 3 # Erasure code data blocks, only valid and required for EC pool
    m: 2 # Erasure code parity blocks, only valid and required for EC pool
pve_ceph_fs:
# A CephFS filesystem not defined as a Proxmox storage
  - name: backup
    pgs: 64
    rule: hdd
    storage: false
    mountpoint: /srv/proxmox/backup
```

`pve_ceph_network` defaults to the `ansible.utils.ipaddr` filter on the default
IPv4 network, which requires `netaddr` on the Ansible controller.
Set `pve_ceph_network` explicitly when the host has no `default_ipv4` fact.

`pve_ceph_nodes` defaults to `pve_group`; set it to install Ceph on a subset of
nodes.

`pve_ceph_osds` creates unencrypted OSDs by default; set `encrypted: true` per
device to encrypt an OSD.

## PCIe Passthrough

PCIe passthrough assigns host PCI devices (such as GPUs or USB controllers) to
VMs. It is disabled by default and requires CPU/motherboard IOMMU support
(Intel VT-d or AMD-Vi/AMD-V); check your hardware manuals. Supported integrated
GPUs (such as Intel or AMD iGPUs) can also be passed through.

Mediated devices share a physical device across multiple VMs while keeping it
usable by the host. Device splitting is not universally supported; verify
hardware support before enabling it to prevent errors. This role supports only
GVT-g; SR-IOV is not supported and must be configured manually after the role
runs.

Example configuration:

```yaml
pve_pcie_passthrough_enabled: true
pve_iommu_passthrough_mode: true
pve_iommu_unsafe_interrupts: false
pve_mediated_devices_enabled: false
pve_pcie_ovmf_enabled: false
pve_pci_device_ids:
  - id: "10de:1381"
  - id: "10de:0fbc"
pve_vfio_blacklist_drivers:
  - name: "radeon"
  - name: "nouveau"
  - name: "nvidia"
pve_pcie_ignore_msrs: false
pve_pcie_report_msrs: true
```

- `pve_pcie_passthrough_enabled` is required for any PCIe passthrough
  functionality; without it, all other PCIe variables are ignored.
- `pve_iommu_passthrough_mode` lets VMs bypass hypervisor DMA translation and
  pass DMA requests directly to the hardware IOMMU, which may improve device
  performance.
- `pve_iommu_unsafe_interrupts` is required on systems without interrupt
  remapping. Check `dmesg | grep 'remapping'` for either of these lines:

  - `"AMD-Vi: Interrupt remapping enabled"`
  - `"DMAR-IR: Enabled IRQ remapping in x2apic mode"` (`x2apic` may differ on
    older CPUs, but should still work)

  If present, interrupt remapping is supported and unsafe interrupts are not
  needed. **Warning:** enabling unsafe interrupts can make the host unstable.
- `pve_mediated_devices_enabled` enables GVT-g for integrated devices such as
  Intel iGPUs; verify that your device supports GVT-g first.
- `pve_pcie_ovmf_enabled` enables GPU OVMF passthrough by opting devices out of
  VGA arbitration where possible. Select `OVMF` instead of `SeaBIOS` as the
  guest BIOS in Proxmox.
- `pve_pci_device_ids` lists vendor:device IDs to pass through (each item
  requires an `id` key). Find IDs under GPU Passthrough in the
  [Proxmox Wiki](https://pve.proxmox.com/wiki/Pci_passthrough).
- `pve_vfio_blacklist_drivers` blacklists host drivers (each item requires a
  `name` key) so the host does not claim a device before assigning it to a VM.
- `pve_pcie_ignore_msrs` is required only when passing PCI devices to Windows
  guests; it prevents applications such as GeForce Experience, PassMark
  PerformanceTest, and SiSoftware Sandra from crashing the VM.
- `pve_pcie_report_msrs` controls MSR warning logs in `dmesg`; set it to `false`
  to silence repeated MSR warnings.

## Metrics Server Configuration

Configure metric servers in PVE with `pve_metric_servers`:

```yaml
pve_metric_servers:
  - id: influxdb1
    port: 8086
    server: influxdb.example.com
    type: influxdb
    protocol: http
    organization: myorg
    bucket: mybucket
    token: mytoken
    timeout: 30
    max_body_size: 25000000
    verify_certificate: true
  - id: graphite1
    port: 2003
    server: graphite.example.com
    type: graphite
    protocol: tcp
    path: mygraphitepath
    mtu: 1500
```

### Configuration Variables

- `id`: (required) Unique identifier for the metric server.
- `port`: (optional) Port of the metric server. Default is `8089`.
- `server`: (required) DNS name or IP address of the metric server.
- `type`: (optional) Type of metric server. Possible values: `influxdb`, `graphite`. Default is `influxdb`.
- `protocol`: (optional) Protocol used to send metrics. Possible values: `udp`, `tcp`, `http`, `https`. Default is `udp`.
- `disable`: (optional) Disable the metric server. Default is `false`.
- `organization`: (optional) Organization name. Available only for influxdb with the http v2 API.
- `bucket`: (optional) Bucket name for influxdb. Useful only with the http v2 API or compatible.
- `token`: (optional) InfluxDB access token. Required only when using the http v2 API. PVE never returns it, so a change affecting only the token is not detected.
- `force_token`: (optional) Re-apply the token even when no other option changed. Set to `true` to rotate a token (the task then reports changed on every run). Default is `false`.
- `path`: (optional) Graphite root path. Available only for graphite.
- `api_path_prefix`: (optional) API path prefix inserted between `<host>:<port>/` and `/api2/`. Useful for InfluxDB behind a reverse proxy; influxdb with the http v2 API only.
- `timeout`: (optional) Timeout in seconds. Available only for influxdb with the http v2 API or Graphite TCP socket.
- `max_body_size`: (optional) Maximum body size in bytes. Available only for influxdb with the http v2 API. Default is `25000000`.
- `mtu`: (optional) MTU for UDP metric transmission.
- `verify_certificate`: (optional) Verify SSL certificate. Available only for influxdb with https.

## Non-default scenarios and other use cases

### Preventing upgrade to Linux kernel 6.8

Proxmox 8.2 ships Linux 6.8, which can cause issues in some deployments. Pin
`proxmox-default-kernel` to stay on 6.5 using [the method recommended by
PVE](https://pve.proxmox.com/wiki/Roadmap#Kernel_6.8):

```yaml
pve_default_kernel_version: 1.0.1
```

Unset `pve_default_kernel_version` to remove the pin later.

## Troubleshooting

### APT installation of `proxmox-ve` hangs, Ansible aborts, and SSH disconnects

Add this to `ansible.cfg`:

```ini
[ssh_connection]
ssh_args = -o ServerAliveInterval=20
```

[Reference issue](https://github.com/lae/ansible-role-proxmox/issues/279)

### Proxmox does not boot or update GRUB correctly

The role silently ignores this `update-grub` error because `grub-probe` reports
a false positive on some ZFS systems:

```
$ sudo update-grub
<...>
/usr/sbin/grub-probe: error: unknown filesystem.
<...>
```

Fixing `grub-probe` is outside this role's scope. Open an issue with system
details if ignoring this error masks a real boot problem on your host.

## Developer Notes

Test changes locally with Molecule (local Incus) on a test machine. These
scenarios do not run in CI.

The `default` and `vm` scenarios under `extensions/molecule/` apply the full
umbrella role on a single Debian 12 node (clustering, ZFS, Ceph, and IPMI
watchdog disabled):

  - `PVE_MOLECULE_ALLOW_PRIVILEGED=1 molecule test -s default` runs in a
    privileged Incus container for fast iteration; kernel module loads are
    skipped (`ANSIBLE_SKIP_TAGS=skiponlxc`). Use only on a dedicated host.
  - `molecule test -s vm` is the recommended path for kernel validation: it
    runs in an Incus VM with a dedicated kernel (`/dev/kvm` required) and
    exercises kernel/watchdog tasks without skipped tags.

Both scenarios pin `ansible_incus_remote: local` and refuse to adopt existing
instances; see the root `README.md` (**Molecule Tests**) for prerequisites.

## Credits

Based on the upstream [`lae.proxmox`](https://github.com/lae/ansible-role-proxmox)
role. Thanks to Musee Ullah ([@lae](https://github.com/lae)) and the
[upstream contributors](https://github.com/lae/ansible-role-proxmox/graphs/contributors).

[pve-cluster]: https://pve.proxmox.com/wiki/Cluster_Manager
[install-ansible]: http://docs.ansible.com/ansible/intro_installation.html
[pvecm-network]: https://pve.proxmox.com/pve-docs/chapter-pvecm.html#_separate_cluster_network
[pvecm-network-priority]: https://pve.proxmox.com/pve-docs/chapter-pvecm.html#_Corosync_Redundancy
[pvesm]: https://pve.proxmox.com/pve-docs/chapter-pvesm.html
[user-module]: ../../plugins/modules/proxmox_user.py
[group-module]: ../../plugins/modules/proxmox_group.py
[user-token-module]: ../../plugins/modules/proxmox_user_token.py
[role-module]: ../../plugins/modules/proxmox_role.py
[acl-module]: ../../plugins/modules/proxmox_acl.py
[storage-module]: ../../plugins/modules/proxmox_storage.py
[datacenter-cfg]: https://pve.proxmox.com/wiki/Manual:_datacenter.cfg
[ceph_volume]: https://github.com/ceph/ceph-ansible/blob/master/library/ceph_volume.py
[ha-group]: https://pve.proxmox.com/wiki/High_Availability#ha_manager_groups
[pveum-realm-sync]: https://pve.proxmox.com/pve-docs/pveum.1.html#cli_pveum_realm_sync

## License

GPL-3.0-or-later — see [LICENSE](../../LICENSE).
Upstream code remains available under the MIT license in [LICENSE-MIT](../../LICENSE-MIT); imported Apache-2.0 code is documented in [LICENSE_IMPORTS](../../LICENSE_IMPORTS).
