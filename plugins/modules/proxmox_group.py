#!/usr/bin/python
# -*- coding: utf-8 -*-
# GNU General Public License v3.0+ (see LICENSE or https://www.gnu.org/licenses/gpl-3.0.txt)

ANSIBLE_METADATA = {
    'metadata_version': '1.0',
    'status': ['stableinterface'],
    'supported_by': 'thystips'
}

DOCUMENTATION = '''
---
module: proxmox_group

short_description: Manages groups in Proxmox
description:
    - Creates, updates and removes Proxmox VE user groups.

options:
    name:
        required: true
        aliases: [ "group", "groupid" ]
        type: str
        description:
            - Name of the PVE group to manage.
    state:
        required: false
        default: "present"
        type: str
        choices: [ "present", "absent" ]
        description:
            - Specifies whether the group should exist or not.
    comment:
        required: false
        type: str
        description:
            - Optionally sets the group's comment in PVE.

author:
    - Musee Ullah (@lae)
'''

EXAMPLES = '''
- name: Create Administrators group
  proxmox_group:
    name: Administrators
- name: Create API Users group
  proxmox_group:
    name: api_users
    comment: Users allowed to access the API.
'''

RETURN = '''
updated_fields:
    description: Fields that were modified for an existing group
    type: list
    returned: when an existing group is modified
group:
    description:
        - Information about the group fetched from PVE after this task completed.
        - Omitted in check mode.
    type: dict
    returned: when state=present
'''

from ansible.module_utils.basic import AnsibleModule
from ansible.module_utils.common.text.converters import to_text
from ansible_collections.thystips.proxmox.plugins.module_utils.pvesh import ProxmoxShellError
from ansible_collections.thystips.proxmox.plugins.module_utils import pvesh


class ProxmoxGroup(object):
    def __init__(self, module):
        self.module = module
        self.name = module.params['name']
        self.state = module.params['state']
        self.comment = module.params['comment']

    def lookup(self):
        try:
            return pvesh.get("access/groups/{}".format(self.name))
        except ProxmoxShellError as e:
            self.module.fail_json(msg=e.message, status_code=e.status_code)

    def remove_group(self):
        try:
            pvesh.delete("access/groups/{}".format(self.name))
            return (True, None)
        except ProxmoxShellError as e:
            return (False, e.message)

    def create_group(self):
        new_group = {}
        if self.comment is not None:
            new_group['comment'] = self.comment

        try:
            pvesh.create("access/groups", groupid=self.name, **new_group)
            return (True, None)
        except ProxmoxShellError as e:
            return (False, e.message)

    def modify_group(self, lookup):
        staged_group = {}

        if self.comment is not None:
            staged_group['comment'] = self.comment

        updated_fields = []
        error = None

        for key in staged_group:
            staged_value = to_text(staged_group[key]) if isinstance(staged_group[key], str) else staged_group[key]
            # PVE omits empty comments when parsing user.cfg.
            if staged_value != (lookup.get(key) or ''):
                updated_fields.append(key)

        if self.module.check_mode:
            self.module.exit_json(changed=bool(updated_fields), expected_changes=updated_fields)

        if not updated_fields:
            # No changes necessary
            return (updated_fields, error)

        try:
            pvesh.set("access/groups/{}".format(self.name), **staged_group)
        except ProxmoxShellError as e:
            error = e.message

        return (updated_fields, error)


def main():
    # Refer to https://pve.proxmox.com/pve-docs/api-viewer/index.html
    module = AnsibleModule(
        argument_spec=dict(
            name=dict(type='str', required=True, aliases=['group', 'groupid']),
            state=dict(default='present', choices=['present', 'absent'], type='str'),
            comment=dict(default=None, type='str'),
        ),
        supports_check_mode=True
    )

    if '/' in module.params['name'] or module.params['name'].startswith('-'):
        module.fail_json(msg="Invalid 'name': must not contain '/' or start with '-'.")

    group = ProxmoxGroup(module)

    changed = False
    error = None
    result = {}
    result['name'] = group.name
    result['state'] = group.state

    lookup = group.lookup()

    if group.state == 'absent':
        if lookup is not None:
            if module.check_mode:
                module.exit_json(changed=True)

            (changed, error) = group.remove_group()

            if error is not None:
                module.fail_json(name=group.name, msg=error)
            lookup = None
    elif group.state == 'present':
        if not lookup:
            if module.check_mode:
                module.exit_json(changed=True)

            (changed, error) = group.create_group()
            if error is None:
                lookup = group.lookup()
        else:
            # modify group (note: this function is check mode aware)
            (updated_fields, error) = group.modify_group(lookup)

            if updated_fields:
                changed = True
                result['updated_fields'] = updated_fields
                if error is None:
                    lookup = group.lookup()

        if error is not None:
            module.fail_json(name=group.name, msg=error)

    if lookup is not None:
        result['group'] = lookup

    result['changed'] = changed

    module.exit_json(**result)


if __name__ == '__main__':
    main()
