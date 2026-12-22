#!/usr/bin/python
# -*- coding: utf-8 -*-
# GNU General Public License v3.0+ (see LICENSE or https://www.gnu.org/licenses/gpl-3.0.txt)

ANSIBLE_METADATA = {
    'metadata_version': '0.1',
    'status': ['preview'],
    'supported_by': 'thystips'
}

DOCUMENTATION = '''
---
module: proxmox_storage

short_description: Manages the storage in Proxmox
description:
    - Configures Proxmox VE storage definitions such as directory, NFS, RBD, LVM and ZFS.

options:
    name:
        required: true
        aliases: [ "storage", "storageid" ]
        type: str
        description:
            - Name of the storage.
    type:
        required: true
        aliases: [ "storagetype" ]
        type: str
        choices: [ "dir", "nfs", "rbd", "lvm", "lvmthin", "cephfs", "zfspool", "btrfs", "pbs", "cifs" ]
        description:
            - Type of storage, must be supported by Proxmox.
    disable:
        required: false
        type: bool
        default: false
        description: Disable the storage.
    state:
        required: false
        type: str
        default: "present"
        choices: [ "present", "absent" ]
        description:
            - Specifies whether this storage should exist or not.
    content:
        aliases: [ "storagecontent" ]
        type: list
        elements: str
        description:
            - Contents supported by the storage, not all storage types support all content types.
            - Common values are C(images), C(rootdir), C(vztmpl), C(backup), C(iso) and C(snippets).
            - Required when O(state=present).
    nodes:
        required: false
        type: list
        elements: str
        description:
            - List of cluster node names where this storage is usable.
    shared:
        required: false
        type: bool
        description:
            - Indicate that this is a single storage with the same contents on all nodes (or all listed in the O(nodes) option).
            - It will not make the contents of a local storage automatically accessible to other nodes, it just marks an already shared storage as such!
            - Proxmox always enables this for C(nfs), C(cifs), C(rbd), C(cephfs) and C(pbs); setting C(false) for these types is rejected.
    path:
        required: false
        type: str
        description:
            - File system path.
    pool:
        required: false
        type: str
        description:
            - Ceph/ZFS pool name.
            - For erasure-coded (EC) pools, with a data and metadata pool, enter the metadata pool name here.
    data_pool:
        required: false
        type: str
        description:
            - Only used for Ceph erasure-coded (EC) pools.
            - For erasure-coded pools, with a data and metadata pool, enter the data pool name here.
    monhost:
        required: false
        type: list
        elements: str
        description:
            - Monitor addresses of the ceph cluster.
    username:
        required: false
        type: str
        description:
            - User name (RBD) who access to ceph cluster.
    datastore:
        required: false
        type: str
        description:
            - Datastore name on the Proxmox Backup Server.
            - Required when O(type=pbs).
    encryption_key:
        required: false
        type: raw
        description:
            - Encryption key for Proxmox Backup Server, either C(autogen) or a JSON string or dictionary.
            - Only sent on storage creation.
    fingerprint:
        required: false
        type: str
        description:
            - SHA-256 fingerprint of the Proxmox Backup Server certificate, as colon-separated hex pairs.
    master_pubkey:
        required: false
        type: str
        description:
            - Master public key for Proxmox Backup Server key recovery.
            - Requires O(encryption_key).
    password:
        required: false
        type: str
        description:
            - Password for C(pbs), C(cifs) or C(rbd) storage.
            - Only sent on storage creation.
    krbd:
        required: false
        type: bool
        description:
            - Always access rbd through krbd kernel module.
    maxfiles:
        required: false
        type: int
        description:
            - Maximal number of backup files per VM. 0 for unlimited.
            - Deprecated, use O(prune_backups) instead. Replace either by C(keep-last) or, in case C(maxfiles) was C(0) for unlimited retention, by C(keep-all).
    prune_backups:
        required: false
        type: list
        elements: dict
        description:
            - Specifies how to prune backups.
            - The retention options are processed in the order given. Each option only covers backups
              within its time period. The next option does not take care of already covered backups.
              It will only consider older backups.
            - C(keep-all) must be C(true) if set, and at least one other retention value must be greater
              than 0, because Proxmox converts an all-zero retention to C(keep-all=1).
        suboptions:
            option:
                required: true
                type: str
                choices:
                    - keep-all
                    - keep-last
                    - keep-hourly
                    - keep-daily
                    - keep-weekly
                    - keep-monthly
                    - keep-yearly
                description:
                    - The retention option to use.
                    - "C(keep-all): Keep all backups. This option is mutually exclusive with the other options."
                    - "C(keep-last): Keep the last n backups."
                    - "C(keep-hourly): Keep backups for the last n hours. If there is more than one backup
                      for a single hour, only the latest is kept."
                    - "C(keep-daily): Keep backups for the last n days. If there is more than one backup
                      for a single day, only the latest is kept."
                    - "C(keep-weekly): Keep backups for the last n weeks. If there is more than one backup
                      for a single week, only the latest is kept. Weeks start on Monday and end on Sunday.
                      The software uses the ISO week date-system and handles weeks at the end of the year correctly."
                    - "C(keep-monthly): Keep backups for the last n months. If there is more than one backup for a single month, only the latest is kept."
                    - "C(keep-yearly): Keep backups for the last n years. If there is more than one backup for a single year, only the latest is kept."
            value:
                required: true
                type: raw
                description:
                    - The number of backups to keep.
                    - For C(keep-all) option, this value must be a C(bool). For all other options, this value must be an C(int).
    export:
        required: false
        type: str
        description:
            - NFS export path
    server:
        required: false
        type: str
        description:
            - Server IP or DNS name.
    options:
        required: false
        type: str
        description:
            - NFS mount options.
    vgname:
        required: false
        type: str
        description:
            - LVM volume group name. This must point to an existing volume group.
    thinpool:
        required: false
        type: str
        description:
            - The name of the LVM thin pool.
    sparse:
        required: false
        type: bool
        description:
            - Use ZFS thin-provisioning.
    blocksize:
        required: false
        type: str
        description:
            - Block size of the ZFS volumes, e.g. C(16k).
            - Only applies to newly created volumes.
    snapshot_as_volume_chain:
        required: false
        type: bool
        description:
            - Enable support for creating storage-vendor agnostic snapshot through volume backing-chains.
            - Only supported for LVM storage type.
    is_mountpoint:
        required: false
        type: bool
        description:
            - Specifies whether or not the given path is an externally managed
              mountpoint.
    create_subdirs:
        required: false
        type: bool
        description:
            - Specifies whether or not to populate the directory with the default structure.
    namespace:
        required: false
        type: str
        description:
            - Specifies the Namespace that should be used on PBS
    share:
        required: false
        type: str
        description:
            - Specifies the CIFS share to use
    subdir:
        required: false
        type: str
        description:
            - Specifies the folder in the share dir to use for proxmox (useful to separate proxmox content from other content)
    domain:
        required: false
        type: str
        description:
            - Specifies Realm to use for NTLM/LDAPS authentication if using an AD-enabled share

notes:
    - PVE does not return comparable values for C(password) or C(encryption_key)
      in storage lookups, only a fingerprint or marker (such as C(1)).
      Secrets are sent only on storage creation; recreate the storage to rotate them.

author:
    - Fabien Brachere (@fbrachere)
'''

EXAMPLES = '''
- name: Create a directory storage type
  proxmox_storage:
    name: dir1
    type: dir
    path: /mydir
    content: [ "images", "iso", "backup" ]
    prune_backups:
      - option: keep-all
        value: true
- name: Create an RBD storage type
  proxmox_storage:
    name: ceph1
    type: rbd
    content: [ "images", "rootdir" ]
    nodes: [ "proxmox1", "proxmox2" ]
    username: admin
    pool: rbd
    krbd: yes
    monhost:
      - 10.0.0.1
      - 10.0.0.2
      - 10.0.0.3
- name: Create an NFS storage type
  proxmox_storage:
    name: nfs1
    type: nfs
    content: [ "images", "iso" ]
    server: 192.168.122.2
    export: /data
- name: Create an LVM storage type
  proxmox_storage:
    name: lvm1
    type: lvm
    content: [ "images", "rootdir" ]
    vgname: vg1
- name: Create an LVM storage type with snapshot support
  proxmox_storage:
    name: lvm1
    type: lvm
    content: [ "images", "rootdir" ]
    vgname: vg1
    snapshot_as_volume_chain: true
- name: Create an LVM-thin storage type
  proxmox_storage:
    name: lvmthin1
    type: lvmthin
    content: [ "images", "rootdir" ]
    vgname: vg2
    thinpool: data
- name: Create an CephFS storage type
  proxmox_storage:
    name: cephfs1
    type: cephfs
    content: [ "snippets", "vztmpl", "iso" ]
    nodes: [ "proxmox1", "proxmox2" ]
    monhost:
      - 10.0.0.1
      - 10.0.0.2
      - 10.0.0.3
- name: Create a Proxmox Backup Server storage type
  proxmox_storage:
    name: pbs1
    type: pbs
    content: [ "backup" ]
    server: 192.168.122.2
    username: user@pbs
    password: PBSPassword1
    datastore: main
    fingerprint: f2:fb:85:76:d2:2a:c4:96:5c:6e:d8:71:37:36:06:17:09:55:f7:04:e3:74:bb:aa:9e:26:85:92:63:c8:b9:23
    encryption_key: autogen
    namespace: Top/something
- name: Create a ZFS storage type
  proxmox_storage:
    name: zfs1
    type: zfspool
    content: [ "images", "rootdir" ]
    pool: rpool/data
    sparse: true
    blocksize: 16k
- name: CIFS-Share
  proxmox_storage:
    name: cifs1
    server: cifs-host.domain.tld
    type: cifs
    content: [ "snippets", "vztmpl", "iso" ]
    share: sharename
    subdir: /subdir
    username: user
    password: supersecurepass
    domain: addomain.tld
'''

RETURN = '''
'''

from ansible.module_utils.basic import AnsibleModule
from ansible.module_utils.common.parameters import _return_datastructure_name
from ansible.module_utils.common.text.converters import to_text
from ansible_collections.thystips.proxmox.plugins.module_utils.pvesh import ProxmoxShellError
from ansible_collections.thystips.proxmox.plugins.module_utils import pvesh
import re
from json import JSONDecodeError, loads as parse_json, dumps as to_json


REQUIRED_PARAMS = {
    'dir': ('path',),
    'rbd': ('pool',),
    'nfs': ('server', 'export'),
    'lvm': ('vgname',),
    'lvmthin': ('vgname', 'thinpool'),
    'zfspool': ('pool',),
    'btrfs': ('path',),
    'pbs': ('server', 'username', 'password', 'datastore'),
    'cifs': ('server', 'share'),
}

# Boolean PVE API keys omitted from storage lookups when disabled (0).
BOOL_KEYS = frozenset({
    'disable', 'shared', 'krbd', 'sparse', 'snapshot-as-volume-chain',
    'is_mountpoint', 'create-subdirs',
})

# Storage types for which PVE::Storage::Plugin::parse_config forces shared=1.
SHARED_STORAGE_TYPES = frozenset({'nfs', 'cifs', 'rbd', 'cephfs', 'pbs'})


class ProxmoxStorage(object):
    def __init__(self, module):
        self.module = module
        self.name = module.params['name']
        self.state = module.params['state']
        # Globally applicable PVE API arguments
        self.disable = module.params['disable']
        self.content = module.params['content']
        self.nodes = module.params['nodes']
        self.shared = module.params['shared']
        self.type = module.params['type']
        # Remaining PVE API arguments (depending on type) past this point
        self.datastore = module.params['datastore']
        self.encryption_key = module.params['encryption_key']
        self.encryption_key_secrets = []
        self.master_pubkey = module.params['master_pubkey']
        self.fingerprint = module.params['fingerprint']
        self.password = module.params['password']
        self.path = module.params['path']
        self.data_pool = module.params['data_pool']
        self.pool = module.params['pool']
        self.monhost = module.params['monhost']
        self.username = module.params['username']
        self.krbd = module.params['krbd']
        self.maxfiles = module.params['maxfiles']
        self.prune_backups = module.params['prune_backups']
        self.server = module.params['server']
        self.export = module.params['export']
        self.options = module.params['options']
        self.vgname = module.params['vgname']
        self.thinpool = module.params['thinpool']
        self.sparse = module.params['sparse']
        self.blocksize = module.params['blocksize']
        self.snapshot_as_volume_chain = module.params['snapshot_as_volume_chain']
        self.is_mountpoint = module.params['is_mountpoint']
        self.create_subdirs = module.params['create_subdirs']

        # namespace for pbs
        self.namespace = module.params['namespace']
        # CIFS properties
        self.domain = module.params['domain']
        self.subdir = module.params['subdir']
        self.share = module.params['share']

        # Validate the parameters given to us
        if '/' in self.name or self.name.startswith('-'):
            self.module.fail_json(msg="Invalid 'name': must not contain '/' or start with '-'.")
        fingerprint_re = re.compile('^([A-Fa-f0-9]{2}:){31}[A-Fa-f0-9]{2}$')
        if self.fingerprint is not None and not fingerprint_re.match(self.fingerprint):
            self.module.fail_json(msg=(f"fingerprint must be of the format, "
                                       f"{fingerprint_re.pattern}."))

        if self.state == 'present':
            missing = ([param for param in REQUIRED_PARAMS.get(self.type, ()) if module.params.get(param) is None]
                       + (['content'] if self.content is None else []))
            if missing:
                self.module.fail_json(msg="type is {} but all of the following are missing: {}".format(
                    self.type, ", ".join(missing)))

            if self.type == 'pbs':
                if self.content != ['backup']:
                    self.module.fail_json(msg="PBS storage type only supports the "
                                              "'backup' content type.")
                try:
                    if self.encryption_key not in ["autogen", None]:
                        if isinstance(self.encryption_key, str):
                            # no_log registers JSON strings whole; register leaves for core >= 2.22.
                            self.encryption_key_secrets = list(_return_datastructure_name(parse_json(self.encryption_key)))
                            pvesh.register_secrets(self.encryption_key_secrets)
                        elif isinstance(self.encryption_key, dict):
                            self.encryption_key_secrets = list(_return_datastructure_name(self.encryption_key))
                            self.encryption_key = to_json(self.encryption_key)
                except JSONDecodeError:
                    self.module.fail_json(msg=("encryption_key needs to be valid "
                                               "JSON or set to 'autogen'."))

            if self.krbd is not None and self.type != 'rbd':
                self.module.fail_json(msg="krbd is only allowed with 'rbd' storage type")

            if self.snapshot_as_volume_chain is not None and self.type != 'lvm':
                self.module.fail_json(msg="snapshot_as_volume_chain is only allowed with 'lvm' storage type")

            if self.shared is False and self.type in SHARED_STORAGE_TYPES:
                self.module.fail_json(
                    msg="shared is always enabled by Proxmox for '{}' storage type and cannot be set to false".format(self.type)
                )

        # Attempt to retrieve current/live storage definitions
        try:
            self.existing_storages = pvesh.get("storage")
        except ProxmoxShellError as e:
            self.module.fail_json(msg=e.message, status_code=e.status_code)

    def lookup(self):
        for item in self.existing_storages:
            if item['storage'] == self.name:
                return item
        return None

    def exists(self):
        for item in self.existing_storages:
            if item["storage"] == self.name:
                return True
        return False

    def prepare_storage_args(self):
        args = {}

        args['type'] = self.type
        if self.content is not None and len(self.content) > 0:
            args['content'] = ','.join(self.content)
        else:
            # PVE uses "none" to represent when no content types are selected
            args['content'] = 'none'
        if self.nodes is not None:
            args['nodes'] = ','.join(self.nodes)
        if self.shared is not None:
            args['shared'] = 1 if self.shared else 0
        if self.disable is not None:
            args['disable'] = 1 if self.disable else 0
        if self.datastore is not None:
            args['datastore'] = self.datastore
        if self.encryption_key is not None:
            args['encryption-key'] = self.encryption_key
        if self.fingerprint is not None:
            args['fingerprint'] = self.fingerprint
        if self.master_pubkey is not None:
            args['master-pubkey'] = self.master_pubkey
        if self.password is not None:
            args['password'] = self.password
        if self.path is not None:
            args['path'] = self.path
        if self.data_pool is not None:
            args['data-pool'] = self.data_pool
        if self.pool is not None:
            args['pool'] = self.pool
        if self.monhost is not None:
            args['monhost'] = ','.join(self.monhost)
        if self.username is not None:
            args['username'] = self.username
        if self.krbd is not None:
            args['krbd'] = 1 if self.krbd else 0
        if self.server is not None:
            args['server'] = self.server
        if self.export is not None:
            args['export'] = self.export
        if self.options is not None:
            args['options'] = self.options
        if self.vgname is not None:
            args['vgname'] = self.vgname
        if self.thinpool is not None:
            args['thinpool'] = self.thinpool
        if self.namespace is not None:
            args['namespace'] = self.namespace
        if self.sparse is not None:
            args['sparse'] = 1 if self.sparse else 0
        if self.blocksize is not None:
            args['blocksize'] = self.blocksize
        if self.snapshot_as_volume_chain is not None:
            args['snapshot-as-volume-chain'] = 1 if self.snapshot_as_volume_chain else 0
        if self.is_mountpoint is not None:
            args['is_mountpoint'] = 1 if self.is_mountpoint else 0
        if self.create_subdirs is not None:
            args['create-subdirs'] = 1 if self.create_subdirs else 0

        # CIFS
        if self.subdir is not None:
            args['subdir'] = self.subdir
        if self.domain is not None:
            args['domain'] = self.domain
        if self.share is not None:
            args['share'] = self.share
        # end cifs
        if self.maxfiles is not None:
            self.module.warn("'maxfiles' parameter is deprecated, use 'prune_backups' parameter instead")
            if 'backup' not in self.content:
                self.module.fail_json(
                    msg="'maxfiles' parameter is not allowed when there is no 'backup' in 'content' parameter"
                )
            args['maxfiles'] = self.maxfiles
        if self.prune_backups is not None:
            # order is important for prune_backups, hence we accept a list of options instead of a dict
            keep_all_entry, other_entries = self.validate_storage_prune_backups_option()

            # the format for the prune-backups argument is (see https://pve.proxmox.com/pve-docs/api-viewer/index.html#/storage/{storage}):
            # [keep-all=<1|0>][,keep-daily=<N>][,keep-hourly=<N>][,keep-last=<N>][,keep-monthly=<N>][,keep-weekly=<N>][,keep-yearly=<N>]
            args['prune-backups'] = (
                # keep-all is mutually exclusive with the other options, we checked that earlier
                # example: "keep-all=1"
                'keep-all={}'.format(1 if keep_all_entry['value'] else 0)
                if keep_all_entry
                # example: "keep-last=3,keep-hourly=6"
                else ",".join(
                    map(lambda cfg: '{}={}'.format(cfg['option'], cfg['value']), other_entries)
                )
            )

        return args

    def validate_storage_prune_backups_option(self):
        if 'backup' not in self.content:
            self.module.fail_json(
                msg="'prune_backups' parameter is not allowed when there is no 'backup' in 'content' parameter"
            )

        if len(self.prune_backups) != len(set(cfg['option'] for cfg in self.prune_backups)):
            self.module.fail_json(msg="'prune_backups' parameter has duplicate entries")

        keep_all_entries = [cfg for cfg in self.prune_backups if cfg['option'] == 'keep-all']
        keep_all_entry = keep_all_entries[0] if len(keep_all_entries) > 0 else None
        other_entries = [cfg for cfg in self.prune_backups if cfg['option'] != 'keep-all']
        if keep_all_entry and len(other_entries) > 0:
            self.module.fail_json(
                msg="'keep-all' is mutually exclusive with other options in 'prune_backups' parameter"
            )

        if keep_all_entry and not isinstance(keep_all_entry['value'], bool):
            self.module.fail_json(msg="value of 'keep-all' option must be a boolean in 'prune_backups' parameter")
        if any(not isinstance(cfg['value'], int) or isinstance(cfg['value'], bool) for cfg in other_entries):
            self.module.fail_json(
                msg="all values except for the 'keep-all' option must be integers in 'prune_backups' parameter"
            )
        if keep_all_entry and keep_all_entry['value'] is False:
            self.module.fail_json(
                msg="'keep-all' must be true when set in 'prune_backups' parameter; "
                    "Proxmox converts 'keep-all=0' to 'keep-all=1'"
            )
        if not keep_all_entry and not any(cfg['value'] > 0 for cfg in other_entries):
            self.module.fail_json(
                msg="at least one retention option must be greater than 0 in 'prune_backups' parameter; "
                    "Proxmox converts all-zero retention to 'keep-all=1'"
            )

        return keep_all_entry, other_entries

    def create_storage(self):
        new_storage = self.prepare_storage_args()
        # PVE omits empty strings from storage.cfg and rejects '' for formatted options.
        new_storage = {key: value for key, value in new_storage.items() if value != ''}
        try:
            pvesh.create("storage", storage=self.name, **new_storage)
            return None
        except ProxmoxShellError as e:
            # Scrub literal and JSON-escaped leaves in reformatted JSON errors, including on core < 2.22.
            message = e.message
            forms = set()
            for secret in self.encryption_key_secrets:
                literal = to_text(secret)
                forms.update((literal, to_json(literal)[1:-1]))
            for form in sorted(forms, key=len, reverse=True):
                if form:
                    message = message.replace(form, '********')
            return message

    @staticmethod
    def normalize_list(value):
        if value is None:
            return set()
        items = re.split(r'[,;\s]+', value) if isinstance(value, str) else value
        return {to_text(item).strip() for item in items if item is not None and to_text(item).strip()}

    @staticmethod
    def normalize_prune_backups(value):
        if value is None:
            return {}
        if isinstance(value, str):
            value = value.strip()
            if not value:
                return {}
            if value.startswith('{'):
                try:
                    value = parse_json(value)
                except JSONDecodeError:
                    pass
            if isinstance(value, str):
                value = dict(
                    (key.strip(), val.strip())
                    for key, val in (entry.split('=', 1) for entry in value.split(',') if '=' in entry)
                )
        if not isinstance(value, dict):
            return {}
        return {
            to_text(key): to_text(int(item) if isinstance(item, bool) else item)
            for key, item in value.items()
        }

    def modify_storage(self):
        lookup = self.lookup()
        new_storage = self.prepare_storage_args()

        staged_storage = {}
        delete_fields = []
        updated_fields = []
        error = None

        for key in new_storage:
            if key in ('content', 'nodes', 'monhost'):
                if self.normalize_list(new_storage[key]) != self.normalize_list(lookup.get(key)):
                    updated_fields.append(key)
                    staged_storage[key] = new_storage[key]
            elif key == 'prune-backups':
                if self.normalize_prune_backups(new_storage[key]) != self.normalize_prune_backups(lookup.get(key)):
                    updated_fields.append(key)
                    staged_storage[key] = new_storage[key]
            elif key in ('password', 'encryption-key'):
                # PVE returns fingerprints/markers; re-sending autogen would rotate the key.
                continue
            elif key in BOOL_KEYS:
                old_value = lookup.get(key)
                old_value = 0 if old_value in (None, '') else int(old_value)
                if new_storage[key] != old_value:
                    updated_fields.append(key)
                    staged_storage[key] = new_storage[key]
            elif key == 'fingerprint':
                old_value = lookup.get(key)
                if old_value is None or to_text(new_storage[key]).upper() != to_text(old_value).upper():
                    updated_fields.append(key)
                    staged_storage[key] = new_storage[key]
            else:
                new_value = to_text(new_storage[key]) if isinstance(new_storage[key], str) else new_storage[key]
                if new_value == '':
                    # PVE rejects '' for formatted options; remove existing keys via delete.
                    if key in lookup and lookup[key] != '':
                        updated_fields.append(key)
                        delete_fields.append(key)
                    continue
                if key not in lookup or new_value != lookup[key]:
                    updated_fields.append(key)
                    staged_storage[key] = new_storage[key]

        if delete_fields:
            staged_storage['delete'] = ','.join(delete_fields)

        if self.module.check_mode:
            self.module.exit_json(changed=bool(updated_fields), expected_changes=updated_fields)

        if not updated_fields:
            # No changes necessary
            return (updated_fields, error)

        try:
            pvesh.set("storage/{}".format(self.name), **staged_storage)
        except ProxmoxShellError as e:
            error = e.message

        return (updated_fields, error)

    def remove_storage(self):
        try:
            pvesh.delete("storage/{}".format(self.name))
            return (True, None)
        except ProxmoxShellError as e:
            return (False, e.message)


def main():
    # Refer to https://pve.proxmox.com/pve-docs/api-viewer/index.html
    module_args = dict(
        name=dict(type='str', required=True, aliases=['storage', 'storageid']),
        state=dict(default='present', choices=['present', 'absent'], type='str'),
        # Globally applicable PVE API arguments
        content=dict(type='list', elements='str', required=False, aliases=['storagecontent']),
        disable=dict(required=False, type='bool', default=False),
        nodes=dict(type='list', elements='str', required=False, default=None),
        shared=dict(type='bool', required=False, default=None),
        type=dict(type='str', required=True, aliases=['storagetype'],
                  choices=["dir", "nfs", "rbd", "lvm", "lvmthin", "cephfs",
                           "zfspool", "btrfs", "pbs", "cifs"]),
        # Remaining PVE API arguments (depending on type) past this point
        datastore=dict(default=None, type='str', required=False),
        encryption_key=dict(default=None, type='raw', required=False, no_log=True),
        fingerprint=dict(default=None, type='str', required=False),
        master_pubkey=dict(default=None, type='str', required=False),
        password=dict(default=None, type='str', required=False, no_log=True),
        path=dict(default=None, required=False, type='str'),
        data_pool=dict(default=None, type='str', required=False),
        pool=dict(default=None, type='str', required=False),
        monhost=dict(default=None, type='list', elements='str', required=False),
        username=dict(default=None, type='str', required=False),
        krbd=dict(default=None, type='bool', required=False),
        maxfiles=dict(default=None, type='int', required=False),
        prune_backups=dict(
            default=None,
            type='list',
            elements='dict',
            required=False,
            options=dict(
                option=dict(
                    required=True,
                    choices=[
                        'keep-all',
                        'keep-last',
                        'keep-hourly',
                        'keep-daily',
                        'keep-weekly',
                        'keep-monthly',
                        'keep-yearly',
                    ],
                ),
                value=dict(required=True, type='raw'),
            ),
        ),
        export=dict(default=None, type='str', required=False),
        server=dict(default=None, type='str', required=False),
        options=dict(default=None, type='str', required=False),
        vgname=dict(default=None, type='str', required=False),
        thinpool=dict(default=None, type='str', required=False),
        sparse=dict(default=None, type='bool', required=False),
        blocksize=dict(default=None, type='str', required=False),
        snapshot_as_volume_chain=dict(default=None, type='bool', required=False),
        is_mountpoint=dict(default=None, type='bool', required=False),
        create_subdirs=dict(default=None, type='bool', required=False),
        namespace=dict(default=None, type='str', required=False),
        subdir=dict(default=None, type='str', required=False),
        domain=dict(default=None, type='str', required=False),
        share=dict(default=None, type='str', required=False),
    )

    module = AnsibleModule(
        argument_spec=module_args,
        supports_check_mode=True,
        required_by={
            "master_pubkey": "encryption_key"
        },
        mutually_exclusive=[
            ["maxfiles", "prune_backups"],
        ],
    )
    storage = ProxmoxStorage(module)

    changed = False
    error = None
    result = {}
    result['state'] = storage.state
    result['changed'] = False

    if storage.state == 'absent':
        if storage.exists():
            result['changed'] = True
            if module.check_mode:
                module.exit_json(**result)
            (changed, error) = storage.remove_storage()
    elif storage.state == 'present':
        if not storage.exists():
            result['changed'] = True
            if module.check_mode:
                module.exit_json(**result)

            error = storage.create_storage()
        else:
            # modify storage (check mode is ok)
            (updated_fields, error) = storage.modify_storage()

            if updated_fields:
                result['changed'] = True
                result['updated_fields'] = updated_fields

    if error is not None:
        module.fail_json(name=storage.name, msg=error)

    module.exit_json(**result)


if __name__ == '__main__':
    main()
