=============================================
ThysTips Proxmox Collection 0.0 Release Notes
=============================================

.. contents:: Topics

v0.0.1-alpha.2
==============

Release Summary
---------------

Second alpha release of ``thystips.proxmox`` 0.0.1. Every role now ships
``meta/argument_specs.yml``, so ``ansible-doc`` and Galaxy document the role
arguments, and role startup validation no longer fails with an opaque error
on hosts that lack the facts its defaults depend on. The ``documentation`` URL in
``galaxy.yml`` now points to the published documentation site.

Minor Changes
-------------

- All nine roles - add ``meta/argument_specs.yml`` so role arguments are validated at role startup and documented by ``ansible-doc`` and Galaxy.
- galaxy.yml - point ``documentation`` to the published documentation site <https://thystips.github.io/ansible-collection-proxmox/branch/main/>.

Breaking Changes / Porting Guide
--------------------------------

- ceph and proxmox roles - the controller requires the ``netaddr`` Python library at role startup, because argument spec defaults are templated even when ``pve_ceph_network`` is provided.

Bugfixes
--------

- ceph role - template argument spec defaults without failing on hosts that lack ``default_ipv4`` facts, and fail with an explicit message when ``pve_ceph_network`` is empty instead of an opaque template error.
- proxmox and repository roles - template argument spec defaults without failing on hosts that lack distribution facts, and fail with an explicit message when ``distribution_release`` is missing instead of an opaque template error.

v0.0.1-alpha.1
==============

Release Summary
---------------

First alpha release of ``thystips.proxmox`` 0.0.1, repackaging the upstream
``lae.proxmox`` role as an Ansible collection with an umbrella role and eight
focused sub-roles. Requires ``ansible-core`` >= 2.21. See the
``Breaking Changes / Porting Guide`` section below and ``docs/migration.md``
before upgrading from ``lae.proxmox``.

Major Changes
-------------

- Added collection metadata, migration notes and architecture documentation.
- Imported the upstream lae.proxmox role as thystips.proxmox.proxmox.
- sub-role tasks - all custom module calls now use FQCN (``thystips.proxmox.<module>``) instead of short names.
- umbrella role handlers - ``roles/proxmox/handlers/main.yml`` is emptied. All notifying tasks live in the sub-roles, which ship their own handlers, and the umbrella copies silently shadowed them depending on role load order. ``Restart pvedaemon`` and ``Restart ceph`` are dropped entirely (nothing notified them, in upstream either).

Minor Changes
-------------

- CI and packaging - pin ``ansible-core~=2.21.0`` and ``ansible-lint~=26.6.0`` across Forgejo workflows, capture stderr in the Galaxy build and fail only on Ansible ``[WARNING]:`` lines so Python deprecation warnings do not break CI, and declare the Apache-2.0 license of ``pve_ceph_volume`` alongside MIT in ``galaxy.yml``.
- ceph sub-role - extract Ceph management (cluster initialization via pveceph init, monitor/manager creation, OSD provisioning via the pve_ceph_volume collection module, CRUSH rules, pools, MDS servers, Ceph filesystems and CephFS mounts) from the umbrella proxmox role into the new thystips.proxmox.ceph sub-role. The umbrella role now includes it via include_role, preserving order and conditions.
- changelogs - add ``changelogs/config.yaml`` so ``antsibull-changelog lint`` and ``antsibull-changelog release`` work.
- cluster sub-role - extract PVE cluster management (cluster assertions, inter-host root SSH trust and SSH client/server configuration, /etc/hosts enumeration for cluster hosts, cluster initialization and node joins via pvecm, and HA group management via ha-manager) from the umbrella proxmox role into the new thystips.proxmox.cluster sub-role. The umbrella role now includes it via include_role with tasks_from pre_install.yml (before the PVE packages are installed) and tasks_from pve_cluster_config.yml (after), preserving order and conditions.
- galaxy.yml - extend ``build_ignore`` (``.forgejo``, ``.ansible``, ``*.tar.gz``, ``__pycache__``) so CI and local cache files stay out of the built tarball. The documentation URL now points at the ``feat/collection`` branch.
- install role - extracted the PVE installation flow (variable loading and package facts, os-prober removal, repository setup, dist-upgrade and system upgrades, package staging via identify_needed_packages, optional kernel pinning, PVE package installation, post-install repository re-assertion and subscription warning removal) from the umbrella proxmox role into the new thystips.proxmox.install sub-role. The umbrella role now includes it via include_role with tasks_from load.yml (before the cluster pre-install configuration) and tasks_from packages.yml (after), preserving order and conditions.
- kernel sub-role - extract kernel management (kernel updates via the collect_kernel_info module, ipmi watchdog, ZFS kernel module configuration and kernel module cleanup) from the umbrella proxmox role into the new thystips.proxmox.kernel sub-role. The umbrella role now includes it via include_role with tasks_from, preserving order and conditions.
- pcie role - extracted PCIe passthrough (VFIO/IOMMU/GVT-g) configuration out of the umbrella ``proxmox`` role into a new standalone ``thystips.proxmox.pcie`` sub-role.
- proxmox_acl module - new ``tokens`` option to apply ACLs to API tokens (``userid!tokenid`` format).
- proxmox_storage module - new ``blocksize`` option to set the block size of ZFS volumes on ``zfspool`` storages (only applies to newly created volumes; ported from lae/ansible-role-proxmox#371).
- proxmox_user_token module - new module to manage PVE user API tokens, exposed in the pve sub-role via the new ``pve_user_tokens`` variable. Secrets of tokens created during a run are exposed in the ``pve_user_token_secrets`` fact (ported from lae/ansible-role-proxmox#369).
- pve sub-role - extract PVE API management (pools, roles, groups, users, ACLs, authentication realms configuration and LDAP/AD sync, ZFS pools and volumes, Proxmox storage configuration, datacenter.cfg options and metric servers) from the umbrella proxmox role into the new thystips.proxmox.pve sub-role. The umbrella role now includes it via include_role, preserving order and conditions.
- pve sub-role - restore the upstream guard on the metric servers task (``pve_metric_servers is defined and length > 0``).
- pve sub-role - the ``changed_when`` improvements in the ceph and cluster tasks (OSD/CRUSH diffs, cluster configuration commands) are idempotency fixes introduced during the collection extraction; they have no upstream counterpart yet.
- pvesh module_utils - ``create()`` now returns the response data, so modules can access values returned at creation time (e.g. token secrets).
- roles/repository - extract APT repository management (GPG keys, PVE and Ceph repositories) from the monolithic proxmox role into a standalone sub-role, usable on its own via thystips.proxmox.repository.
- ssl role - extracted PVE TLS certificate management out of the umbrella ``proxmox`` role into a new standalone ``thystips.proxmox.ssl`` sub-role.

Breaking Changes / Porting Guide
--------------------------------

- galaxy.yml - raise and bound collection dependencies to the tested releases: ``ansible.posix >=2.2.2,<3``, ``community.general >=14.0.1,<15`` and ``ansible.utils >=6.1.1,<7`` (S-F4).
- handlers - all handlers were renamed to capitalized names following Ansible conventions (e.g. ``update-grub`` is now ``Update GRUB``). Playbooks notifying the old lowercase names from outside the roles must be updated.
- metadata - raise the minimum supported ansible-core version from 2.15 to 2.21 (``requires_ansible: ">=2.21.0"`` and role ``min_ansible_version: "2.21"``), matching the versions tested in CI (S-F4).

Security Fixes
--------------

- CI - pin direct pip dependencies ``jmespath==1.1.0`` and ``pyyaml==6.0.5``, and install the exact bounded Galaxy collection versions in CI and Molecule (S-F4, S-F6).
- CI and packaging - detect ANSI-colored ``[WARNING]:`` lines in the Galaxy build gate, and exclude ``build.log``, ``*.key``, ``*.pem``, ``.env``, ``.env.*`` and ``secrets/`` (root and nested) from Git and Galaxy builds without excluding the public APT ``.asc``/``.gpg`` keys (S-F7, S-F8).
- Forgejo workflows - pass ``GALAXY_API_KEY`` through ``env`` into ``~/.ansible/galaxy_token`` (directory ``0700``, file ``0600``, ``umask 077``) instead of interpolating it into ``--token`` on the command line (S-F5).
- Forgejo workflows - pin ``actions/checkout`` to the official ``v4.4.0`` commit SHA (``11d5960a326750d5838078e36cf38b85af677262``) and ``ghcr.io/catthehacker/ubuntu:act-24.04`` to its multi-architecture OCI index digest; remove the inert ``.github/dependabot.yml`` (S-F3).
- Forgejo workflows - set top-level ``permissions: contents: read`` and ``persist-credentials: false`` on every ``actions/checkout`` step so untrusted pull request code cannot reuse the checkout token (S-F2).
- ceph role - add ``pve_no_log`` (default ``true``) and apply it to the CephFS key create, fetch and save tasks with an ``item.item.name`` label so ``ceph auth`` output and ``copy`` diffs/errors cannot leak the key (R-F3).
- proxmox_query - reject empty or leading ``-`` queries and pass the normalized path to pvesh; pve_ceph_volume - reject leading ``-`` in ``cluster``, ``data`` and ``data_vg`` before running ceph-volume.
- proxmox_storage - register ``encryption_key`` JSON string leaves with the ansible-core >= 2.22 controller masker without altering the string sent to PVE, and scrub leaves from reformatted JSON error echoes on all cores.
- proxmox_user, proxmox_group, proxmox_pool, proxmox_role, proxmox_metric_server, proxmox_storage, proxmox_user_token - reject ``/`` and leading ``-`` in single-segment API identifiers before calling pvesh.
- proxmox_user_token - register newly created token secrets with the ansible-core >= 2.22 controller masker while keeping ``value`` intact; document that task-level ``no_log=true`` is required on older cores.
- pve role - drop the ``pve_ldap_realms_with_bind_pw`` and ``pve_ldap_realms_with_sync`` ``set_fact`` tasks and filter AD/LDAP realms inline so ``bind_password`` no longer persists in host facts (R-F9).
- pve role - filter ``pve_storages`` to ``zfspool`` entries before the ``Create ZFS Pools`` loop, mask the task and label items by ``item.name`` so PBS/CIFS credentials and arbitrary ZFS pool keys are never printed in skipped items, verbose output or failures (R-F2).
- pve role - mask ``Configure Proxmox user accounts`` output and use a safe ``item.name`` loop label so ``pve_users`` passwords never appear in logs on ansible-core < 2.22 (R-F1).
- pve role - remove the forced ``diff: true`` on realm sync comparison and propagate ``no_log`` to the internal ``realms_sync.yml`` tasks so synced users, emails and comments stay hidden when ``pve_no_log`` is enabled (R-F7).
- pve role - set ``/etc/pve/priv/realm`` to ``0750`` and LDAP/AD ``.pw`` files to ``0640`` (``root:www-data``) and drop the redundant ``touch`` task so ``pveproxy`` (``www-data``) can read realm bind passwords (R-F13).
- ssl role - replace the ``diff``/``cp`` shell task with ``ansible.builtin.copy`` (``remote_src: true``) so copy errors are no longer masked, enforce ``root:www-data`` ``0640`` on staged and installed files, and verify with ``openssl`` that the private key matches the certificate before installing it or restarting ``pveproxy`` (R-F5, R-F6).

Bugfixes
--------

- CI - add GitHub Actions workflows ``ci.yml``, ``lint.yml`` and ``galaxy.yml`` under ``.github/workflows/``, mirroring the Forgejo gates on pull requests, pushes to ``main`` and ``v*`` tag publishes while keeping the Forgejo workflows in place.
- Licensing - add the 2026 ThysTips copyright below the upstream Musee Ullah copyright while keeping the MIT license text unchanged.
- Licensing - distribute the collection as a combined work under GPL-3.0-or-later in ``LICENSE`` and galaxy/role metadata, add the short GPLv3+ header to collection modules, and keep the upstream MIT notice in ``LICENSE-MIT`` plus the Apache-2.0 provenance for ``pve_ceph_volume`` in ``LICENSE_IMPORTS``/``LICENSE-APACHE``.
- Licensing, docs, and role metadata - ship the full Apache License 2.0 text in ``LICENSE-APACHE`` for ``pve_ceph_volume``, drop unsupported Debian 10 (Buster) and PVE 6 claims in docs and role metadata in favor of Debian 11/12/13 with Python 3.9+ and PVE 7/8/9, clarify the recommended Molecule ``vm`` kernel scenario versus the unvalidated legacy Vagrant harness, and document ``dnspython`` as only required for the ``lookup('dig', ...)`` examples.
- Packaging and documentation - remove the mutually exclusive ``license_file`` key from ``galaxy.yml`` while keeping the ``MIT`` and ``Apache-2.0`` license declarations, drop the unvalidated legacy Vagrant harness (``Vagrantfile`` and ``tests/vagrant/``) before the first publication, shorten the umbrella role credits, and document the collection goal of composable, standalone sub-roles with ``pve_*`` variable compatibility.
- Vagrant harness - expand the built collection tarball glob with ``with_fileglob`` in ``tests/vagrant/package_role.yml`` so ``ansible-galaxy collection install`` receives an expanded file path.
- ``proxmox_acl`` - normalize ``path`` like Proxmox VE (collapse repeated slashes, strip the trailing slash while preserving ``/``, prepend the leading slash, and reject empty paths) before comparing ACLs so ``state: absent`` revokes existing entries and ``state: present`` is idempotent; also trim whitespace and drop empty entries in CSV strings for ``roles``, ``groups``, ``users``, and ``tokens``.
- ``proxmox_group``, ``proxmox_pool``, ``proxmox_user`` - compare omitted empty ``comment`` fields (and ``firstname``/``lastname`` for users) as ``""`` so clearing or setting empty values no longer rewrites ``user.cfg`` and reports spurious changes on every run.
- ``proxmox_role``, ``proxmox_user`` - trim whitespace and ignore empty entries in comma-separated ``privileges`` and ``groups`` strings to keep role updates idempotent and group checks accurate.
- ceph role - initialize ``ceph.conf`` on the first ``pve_ceph_mon_group`` host that is also in ``pve_ceph_nodes`` (failing clearly when that intersection is empty), and wait for MDS creation until ``fsmap.standbys`` is non-empty or a daemon in ``fsmap.filesystems[].mdsmap.info`` reports ``up:active``, ``up:standby`` or ``up:standby_replay``.
- ceph role - remove ``failed_when: _ceph_fs_create.stderr`` on ``Create Ceph Filesystems`` so ``pveceph fs create`` succeeds on ansible-core >= 2.19 when returning 0 and still fails on non-zero return codes even with empty stderr (R-F4).
- ceph role - skip CRUSH rule and crushmap commands when ``pve_ceph_crush_rules`` is empty and always clean up temporary ``crush_map_*`` files after CRUSH failures (R-F8).
- ceph role - skip CephFS CRUSH rule lookup/update when ``rule`` is omitted or empty, cast CephFS ``storage`` to a boolean integer for ``pveceph fs create --add-storage``, preserve existing ``step take default class <class>`` clauses when updating CRUSH rules without an explicit ``class`` and keep existing ``min_size``/``max_size`` lines on partial CRUSH rule updates, resolve ``/dev/disk/by-id`` symlinks on the managed node with ``stat`` so existing OSD devices are not recreated, and fail early with a clear message when CephFS mounts are requested with a partial ``--limit``/``serial`` batch or monitors missing an IPv4 address in ``pve_ceph_network``.
- cluster and proxmox roles - default ``pve_cluster_addr0`` to ``''`` when neither a default IPv4 nor IPv6 route exists (matching the install role) instead of leaving it undefined, and fail early in ``pre_install.yml`` with an explicit assertion when ``pve_cluster_enabled`` or ``pve_manage_hosts_enabled`` is enabled without a non-empty ``pve_cluster_addr0``, instead of failing in ``set_fact`` or writing an empty address to ``/etc/hosts``.
- cluster role - fail early with an explicit assertion when ``pve_cluster_enabled`` and ``pve_manage_ssh`` are enabled but the current play batch does not include every host in ``pve_group`` (for example with ``serial: 1`` or a partial ``--limit``), instead of failing mid-run on missing peer public keys in ``authorized_key``; remove ``serial: 1`` from the umbrella cluster creation example and document the single-batch requirement for the initial SSH key exchange.
- cluster role - remove the temporary ``known_hosts`` entry in an ``always`` section when ``pve_manage_ssh`` is enabled so failed ``pvecm add`` runs do not leave the cluster host key behind (R-F8).
- cluster role - skip the quorum wait in check mode when no cluster exists yet, and append ``Match all`` to the ``sshd_config.d/00-pve.conf`` drop-in so subsequent SSH directives are not trapped in the last ``Match Address`` block.
- cluster role - use ``union`` instead of ``intersect`` when collecting existing cluster names so greenfield hosts keep ``_pve_found_clusters`` undefined, a single existing cluster is detected and name-checked, and hosts spanning two or more clusters are rejected.
- collect_kernel_info - ignore backup directories (``.bak``, ``.old``), non-directories and entries not starting with a digit and ending with an alphanumeric character in ``/lib/modules`` before comparing versions with ``dpkg``, and capture ``dpkg`` stderr, so backup or stray entries no longer trigger repeated reboots or purge the booted kernel when it is already the latest installed kernel.
- collect_kernel_info - report ``new_kernel_exists: false`` when no ``/lib/modules/*`` directory exists, always return ``booted_packages`` and ``old_packages`` as deduplicated sorted lists, and parse every line and comma-separated package from ``dpkg-query -S`` output.
- collection documentation and code comments - use concise technical US English, with repository links updated for GitHub ``main``.
- collection scaffold - move the custom modules from roles/proxmox/library/ to collection-level plugins/modules/ and pvesh.py from roles/proxmox/module_utils/ to plugins/module_utils/, updating imports to the ansible_collections.thystips.proxmox namespace so modules resolve within the collection.
- galaxy metadata - use ThysTips ``contact@thystips.net`` and the future GitHub repository URL, and remove the upstream FUNDING file.
- galaxy.yml - declare the ansible.posix collection dependency (>=1.5.0), required by the umbrella role for ansible.posix.authorized_key (roles/proxmox/tasks/ssh_cluster_config.yml).
- galaxy.yml - declare the ansible.utils collection dependency (>=4.0.0), required for the ansible.utils.ipaddr filter used by pve_ceph_network (roles/proxmox/defaults/main.yml) and roles/proxmox/tasks/ceph.yml.
- galaxy.yml - declare the community.general collection dependency (>=10.0.0), required by the umbrella role for community.general.zfs (roles/proxmox/tasks/main.yml).
- install - define ``pve_cluster_addr0`` in role defaults (default IPv4, falling back to default IPv6, or empty when neither exists) so running the install role standalone no longer fails with an undefined variable in ``load_variables.yml``.
- install role - remove ``os-prober`` after installing the Proxmox VE packages instead of before, since PVE pulls ``os-prober`` back in and removing it beforehand caused a ``changed`` result on every subsequent converge.
- kernel and pcie roles - fail the ``Update GRUB`` handler on any non-zero return code while still ignoring the benign ``grub-probe: unknown filesystem`` stderr warning on success.
- kernel role - flush pending handlers immediately before rebooting for a kernel update when ``pve_reboot_on_kernel_update`` is enabled, so notified GRUB and initramfs updates run before the node restarts.
- kernel role - honor ``pve_watchdog: none`` (also unset or ``null``) by stopping and disabling ``watchdog-mux``, unloading ``softdog`` and removing any ``WATCHDOG_MODULE`` line from ``/etc/default/pve-ha-manager`` without restarting ``watchdog-mux`` (writing ``WATCHDOG_MODULE=none`` did not stop ``watchdog-mux`` from opening ``/dev/watchdog``), refuse ``none`` before any file write or service stop while ``pve-ha-lrm`` or ``pve-ha-crm`` is running (detected via ``ansible.builtin.service_facts``, including systemd ``.service`` unit names; drain and disable HA or stop both services first to avoid an unsafe watchdog-mux exit without magic-close/fencing and loss of the watchdog socket), and validate ``pve_watchdog`` against the documented allowlist (``none``, ``softdog``, ``ipmi``, ``i6300esb``, ``iTCO_wdt``) before any file write (R-F11).
- kernel role - keep ``pve_watchdog: none`` idempotent by stopping ``watchdog-mux`` without ``enabled: false``: upstream ``watchdog-mux.service`` is a ``static`` unit pulled in by ``pve-ha-crm.service`` and ``pve-ha-lrm.service``, so disabling it was a no-op that reported ``changed`` on every run. The unit is neither disabled nor masked; the existing HA guard still refuses to stop it while ``pve-ha-lrm`` or ``pve-ha-crm`` is running.
- kernel role - stop ``watchdog-mux`` and unload a loaded ``ipmi_watchdog`` module when switching ``pve_watchdog`` away from ``ipmi``, before removing its modprobe configuration and loading the new watchdog driver (or disabling the watchdog with ``none``).
- pcie role - exit early with ``ansible.builtin.meta: end_role`` when ``pve_pcie_passthrough_enabled`` is ``false`` (the default) so standalone runs no longer modify GRUB, ``modprobe.d`` or ``/etc/modules`` or notify handlers (R-F12).
- proxmox umbrella role - only include the ssl role when both ``pve_ssl_private_key`` and ``pve_ssl_certificate`` are defined and non-empty.
- proxmox_acl - fail explicitly when all subject lists are empty and stop passing empty ``users``/``groups``/``tokens`` parameters to ``pvesh``.
- proxmox_acl - reject an empty ``roles`` list before calling PVE instead of silently skipping ``state: present`` or sending an empty ``roles`` parameter on ``state: absent``.
- proxmox_acl, proxmox_role, proxmox_storage, proxmox_user - declare ``elements: str`` on string list options so Ansible normalizes elements to strings and avoids a local ``TypeError`` during argument joining.
- proxmox_group / proxmox_pool - report the underlying ``pvesh`` error via ``fail_json`` when looking up a group or pool fails instead of crashing with an undefined ``result`` ``NameError``.
- proxmox_group / proxmox_pool - reuse the initial lookup when modifying an existing group or pool and only re-read after a successful create or update, avoiding redundant API reads on unchanged, absent, and check-mode runs.
- proxmox_metric_server - only require and validate ``organization``, ``bucket``, ``token`` and ``api_path_prefix`` for ``state: present`` with the InfluxDB HTTP v2 API (``http``/``https``), require ``token`` when ``force_token: true``, and explicitly refuse in-place ``type`` or ``protocol`` changes on existing servers so HTTP v2 options are never left orphaned.
- proxmox_metric_server - treat empty ``organization``, ``bucket`` and ``token`` strings as missing for InfluxDB ``http``/``https`` (HTTP v2) and reject them before calling the PVE API, and require a non-empty ``token`` when ``force_token`` is set.
- proxmox_metric_server / pve role - mark the InfluxDB ``token`` option as ``no_log`` in the module argument spec and mask the ``Add metric servers`` task output so tokens cannot leak into logs or check-mode payloads.
- proxmox_metric_server module - make updates idempotent by diffing against the full server configuration instead of the index, treating an absent ``disable`` as ``0`` and skipping the write-only ``token``. New ``force_token`` option to explicitly re-apply a token (ported from thystips/ansible-role-proxmox#1).
- proxmox_role - deduplicate ``privileges`` before comparing and calling PVE, stop resetting the cached role list in ``lookup()``, and fix the module ``short_description`` to describe role management.
- proxmox_storage - allow ``state: absent`` with only ``name`` and ``type`` by moving creation-only required options and per-type checks to ``state: present``, and document that secret-only rotations cannot be detected from PVE lookups.
- proxmox_storage - keep updates idempotent by normalizing ``prune_backups`` across PVE dict, JSON, and CLI formats, treating omitted boolean options (``krbd``, ``sparse``, ``shared``, ``snapshot_as_volume_chain``, ``is_mountpoint``, ``create_subdirs``, ``disable``) as ``0``, normalizing ``nodes``/``monhost`` empty and CSV values, comparing ``fingerprint`` case-insensitively, and never updating ``password`` or ``encryption_key`` on existing storages (PVE returns only fingerprints/markers, and re-sending ``autogen`` would rotate the key; recreate to rotate secrets).
- proxmox_storage - mask literal and JSON-escaped leaves of a dictionary ``encryption_key`` (including non-ASCII values) in PVE error messages on ansible-core 2.21 and 2.22.
- proxmox_storage - reject ``keep-all: false`` and all-zero or negative ``prune_backups`` retentions before calling the write API, since Proxmox silently converts them to ``keep-all=1`` (keeping every backup and causing perpetual diffs); reject ``shared: false`` for ``nfs``, ``cifs``, ``rbd``, ``cephfs`` and ``pbs`` storages, whose ``shared=1`` flag is forced by Proxmox.
- proxmox_storage - restore the public ``storagetype`` (``type``) and ``storagecontent`` (``content``) aliases, fix the ``keep-all`` example to use ``value: true``, and remove redundant ``default=None`` on required ``type`` and duplicate ``maxfiles`` assignment.
- proxmox_storage - split ``nodes``, ``monhost`` and ``content`` lookup strings on commas, semicolons and whitespace like PVE ``split_list``, so semicolon-separated ``monhost`` entries (``10.0.0.1;10.0.0.2``) converge.
- proxmox_storage and proxmox_metric_server - clear existing empty string options (such as NFS/CIFS ``options``, CIFS ``subdir``, Graphite ``path``, or InfluxDB ``api_path_prefix``) via the PVE ``delete`` parameter instead of sending ``""``, which Proxmox rejects for formatted options; omit empty string values on creation; and treat an empty string option as unchanged when the key is absent from the PVE configuration, because Proxmox omits empty values from ``storage.cfg`` and ``status.cfg``.
- proxmox_user - avoid crashes when an existing user has ``null`` or missing ``groups`` and normalize string, boolean, and ``null`` ``enable``/``expire`` values returned by PVE to keep updates idempotent.
- proxmox_user_token - treat an empty ``comment`` read back from PVE (or omitted when empty) as unchanged instead of reporting a diff on every run, while keeping ``expire`` and ``privsep`` integer normalization intact.
- proxmox_user_token module - robustness and sanity fixes: guard against a missing secret in the creation response, treat a ``null`` ``expire`` returned by PVE as ``0`` (idempotence), valid RETURN types, ``privsep`` defaults to true.
- pve role - always remove the temporary pre-sync comparison file created by ``realms_sync.yml``, including after failures and in check mode (R-F7).
- pve role - apply metric servers only on the elected ``_init_node`` when clustering is enabled, fail explicitly when ``_init_node`` is not part of ``ansible_play_hosts``, and only create ZFS volumes with ``state: present`` on the current host when ``item.nodes`` is set.
- pve role - consistently apply the ``bool`` filter to ``pve_cluster_enabled`` in the pool and group conditions of ``access.yml``.
- pve role - gate authentication realm configuration and sync in ``main.yml`` and ``realms.yml`` on the elected ``_init_node`` instead of the first host of ``pve_group``, so standalone runs on an existing cluster apply realms on the elected node.
- pve role - keep ``/etc/pve/priv/realm`` at ``0700`` and pre-create LDAP/AD ``.pw`` bind-password files at ``0600`` before copying secrets, because ``pmxcfs`` rejects ``0750``/``0640`` under ``priv/`` and the initial ``copy`` fallback chmods new files to the umask (``0644``) with ``EPERM``.
- pve role - mask LDAP/AD realm secrets in logs and diffs when rendering ``domains.cfg``, selecting realms with ``bind_password``, selecting and syncing LDAP/AD realms, and managing ``/etc/pve/priv/realm/*.pw`` secret files.
- pve role - pass ``prune_backups`` and ``master_pubkey`` from ``pve_storages`` entries to ``thystips.proxmox.proxmox_storage`` with ``default(omit)`` (R-F10).
- pve role - when used standalone on nodes already belonging to the target cluster, detect cluster membership via ``proxmox_query`` on every host and elect a single configuration node (the first ``pve_group`` host that is a live member) instead of blindly falling back to the first host of ``pve_group``. The query tolerates transient pvesh failures (``failed_when: false``) and a node belonging to an unexpected cluster now fails loudly instead of silently applying configuration out of place.
- pve_ceph_volume - require ``data`` when ``data_vg`` is set, instead of querying a nonexistent ``<vg>/None`` logical volume.
- pve_ceph_volume - run the read-only ``ceph-volume lvm list`` command in check mode so its real JSON output is returned, mark ``data`` as optional in ``DOCUMENTATION``, and use the collection FQCN in ``EXAMPLES``.
- pve_ceph_volume module - fix the documented module name (``ceph_volume`` -> ``pve_ceph_volume``) so validate-modules passes.
- pvesh - return ``None`` instead of raising ``KeyError: 'data'`` when ``pvesh`` exits successfully with empty stdout.
- pvesh / proxmox_query - always define ``ProxmoxShellError.data``, preserve the exception message in ``str(e)``, keep all ``400 Parameter verification`` error lines, detect ``400 unable to parse`` on any stderr line, and handle empty error payloads in ``proxmox_query``.
- pvesh module_utils - trust the process exit code instead of the presence of stderr, so successful create/delete operations that emit warnings are no longer reported as unchanged; the workaround hiding credential-file removal errors in proxmox_metric_server is removed.
- repository role - normalize ``pve_repository.components`` (string or list, including ``pve_repository_line``) before removing ``pve-enterprise`` so enterprise is preserved when requested, and replace the deprecated ``apt_key`` module on Debian < 12 with ``copy`` into ``signed_by`` reusing the existing Proxmox release key for both PVE and Ceph repositories.
- roles/proxmox/tasks/kernel_updates.yml - call the custom module by its FQCN (thystips.proxmox.collect_kernel_info).
- roles/repository - define pve_ceph_default_version and pve_ceph_debian_component in the sub-role vars so standalone usage with pve_ceph_enabled works, as documented in the role README.
- ssl and proxmox roles - treat ``null`` ``pve_ssl_private_key`` and ``pve_ssl_certificate`` as empty in the documented and umbrella include conditions (``default('', true) | length``) instead of failing with a template length error (R-F12).
- ssl role - exit early with ``ansible.builtin.meta: end_role`` when either ``pve_ssl_private_key`` or ``pve_ssl_certificate`` is undefined or empty so standalone runs are a no-op instead of staging empty files or failing (R-F12).
- ssl role - fix certificate installation on fresh pmxcfs nodes by pre-creating ``/etc/pve/local/pveproxy-ssl.{key,pem}`` with mode ``0640`` before copying with ``unsafe_writes: true`` and without ``owner``/``group``/``mode``, since pmxcfs manages permissions by path and rejects the umask-based ``chmod`` (``0644``) that ``copy`` runs on newly created files.
