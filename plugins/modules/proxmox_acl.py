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
module: proxmox_acl

short_description: Manages the Access Control List in Proxmox
description:
    - Manages Proxmox VE access control list entries for users, groups and API tokens.
options:
    path:
        required: true
        aliases: [ "resource" ]
        type: str
        description:
            - Location of the resource to apply access control to.
    roles:
        required: true
        type: list
        elements: str
        description:
            - Specifies a list of PVE roles, which contains sets of privileges,
              to allow for this access control.
    state:
        required: false
        default: "present"
        type: str
        choices: [ "present", "absent" ]
        description:
            - Specifies whether this access control should exist or not.
    groups:
        required: false
        type: list
        elements: str
        description:
            - Specifies a list of PVE groups to apply this access control for.
    users:
        required: false
        type: list
        elements: str
        description:
            - Specifies a list of PVE users to apply this access control for.
    tokens:
        required: false
        type: list
        elements: str
        description:
            - Specifies a list of PVE API tokens (in the C(userid!tokenid)
              format) to apply this access control for.

author:
    - Musee Ullah (@lae)
'''

EXAMPLES = '''
- name: Allow Admins group Administrator access to /
  proxmox_acl:
    path: /
    roles: [ "Administrator" ]
    groups: [ "Admins" ]
- name: Allow pveapi@pve and test_users group PVEAdmin access to /pools/testpool
  proxmox_acl:
    path: /pools/testpool
    roles: [ "PVEAdmin" ]
    users:
      - pveapi@pve
    groups:
      - test_users
- name: Allow the pveapi@pve!terraform API token PVEVMAdmin access to /vms
  proxmox_acl:
    path: /vms
    roles: [ "PVEVMAdmin" ]
    tokens:
      - pveapi@pve!terraform
'''

RETURN = '''
'''

import re

from ansible.module_utils.basic import AnsibleModule
from ansible_collections.thystips.proxmox.plugins.module_utils.pvesh import ProxmoxShellError
from ansible_collections.thystips.proxmox.plugins.module_utils import pvesh


class ProxmoxACL(object):
    def __init__(self, module):
        self.module = module
        self.path = module.params['path']
        if not self.path:
            module.fail_json(msg="Invalid 'path': must not be empty.")
        # Match PVE::AccessControl::normalize_path so lookups and deletes match stored ACLs.
        self.path = re.sub(r'/+', '/', self.path)
        if self.path != '/':
            self.path = self.path.rstrip('/')
        if not self.path.startswith('/'):
            self.path = '/' + self.path
        self.state = module.params['state']
        self.roles = [role.strip() for role in module.params['roles'] if role.strip()]
        self.groups = [group.strip() for group in module.params['groups'] or [] if group.strip()] or None
        self.users = [user.strip() for user in module.params['users'] or [] if user.strip()] or None
        self.tokens = [token.strip() for token in module.params['tokens'] or [] if token.strip()] or None

        if not (self.groups or self.users or self.tokens):
            module.fail_json(msg="One of 'groups', 'users', or 'tokens' must contain at least one entry.")
        if not self.roles:
            module.fail_json(msg="The 'roles' parameter must contain at least one entry.")

        try:
            self.existing_acl = pvesh.get("access/acl")
        except ProxmoxShellError as e:
            self.module.fail_json(msg=e.message, status_code=e.status_code)

        # PVE 5.x (unnecessarily) uses a string for this value. This ensures
        # that it's an integer for when we compare values later.
        for acl in self.existing_acl:
            acl['propagate'] = int(acl['propagate'])

        self.parse_acls()

    def parse_acls(self):
        constituents = []

        if self.users is not None:
            [constituents.append(["user", user]) for user in self.users]

        if self.groups is not None:
            [constituents.append(["group", group]) for group in self.groups]

        if self.tokens is not None:
            [constituents.append(["token", token]) for token in self.tokens]

        self.acls = []
        for role in self.roles:
            for constituent in constituents:
                self.acls.append({
                    "path": self.path,
                    "propagate": 1,  # possibly make this configurable in the module later
                    "roleid": role,
                    "type": constituent[0],
                    "ugid": constituent[1]
                })

    def exists(self):
        for acl in self.acls:
            if acl not in self.existing_acl:
                return False

        return True

    def prepare_acl_args(self):
        args = {}
        args['path'] = self.path
        args['roles'] = ','.join(self.roles)

        if self.groups:
            args['groups'] = ','.join(self.groups)

        if self.users:
            args['users'] = ','.join(self.users)

        if self.tokens:
            args['tokens'] = ','.join(self.tokens)

        return args

    def set_acl(self, delete=0):
        acls = self.prepare_acl_args()

        try:
            pvesh.set("access/acl", delete=delete, **acls)
            return None
        except ProxmoxShellError as e:
            return e.message


def main():
    # Refer to https://pve.proxmox.com/pve-docs/api-viewer/index.html
    module = AnsibleModule(
        argument_spec=dict(
            path=dict(type='str', required=True, aliases=['resource']),
            roles=dict(type='list', elements='str', required=True),
            state=dict(default='present', choices=['present', 'absent'], type='str'),
            groups=dict(default=None, type='list', elements='str'),
            users=dict(default=None, type='list', elements='str'),
            tokens=dict(default=None, type='list', elements='str'),
        ),
        required_one_of=[["groups", "users", "tokens"]],
        supports_check_mode=True
    )

    acl = ProxmoxACL(module)

    error = None
    result = {}
    result['state'] = acl.state
    result['changed'] = False

    if acl.state == 'absent':
        if acl.exists():
            result['changed'] = True
            if module.check_mode:
                module.exit_json(**result)

            error = acl.set_acl(delete=1)
    elif acl.state == 'present':
        if not acl.exists():
            result['changed'] = True
            if module.check_mode:
                module.exit_json(**result)

            error = acl.set_acl()

    if error is not None:
        module.fail_json(path=acl.path, msg=error)

    module.exit_json(**result)


if __name__ == '__main__':
    main()
