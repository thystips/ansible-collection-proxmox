#!/usr/bin/python
# GNU General Public License v3.0+ (see LICENSE or https://www.gnu.org/licenses/gpl-3.0.txt)

ANSIBLE_METADATA = {
    'metadata_version': '1.0',
    'status': ['stableinterface'],
    'supported_by': 'thystips'
}

DOCUMENTATION = '''
---
module: proxmox_query

short_description: Uses pvesh to query Proxmox API
description:
    - Executes read-only C(pvesh get) queries against the Proxmox VE API.

options:
    query:
        required: true
        aliases: [ "name" ]
        type: str
        description:
            - Specifies what resource to query

author:
    - Musee Ullah (@lae)
'''

EXAMPLES = '''
- name: Query cluster status
  proxmox_query:
    query: cluster/status
- name: Collect a list of running LXC containers for some hosts
  proxmox_query:
    query: "nodes/{{ item }}/lxc"
  with_items:
    - node01
    - node02
    - node03
'''

RETURN = '''
response:
    description: JSON response from pvesh provided by a query
    type: raw
    returned: always
'''

from ansible.module_utils.basic import AnsibleModule
from ansible_collections.thystips.proxmox.plugins.module_utils.pvesh import ProxmoxShellError
from ansible_collections.thystips.proxmox.plugins.module_utils import pvesh


def main():
    module = AnsibleModule(
        argument_spec=dict(
            query=dict(type='str', required=True, aliases=['name']),
        ),
        supports_check_mode=True
    )

    query = module.params['query'].strip('/')
    if not query or query.startswith('-'):
        module.fail_json(msg="Invalid 'query': must be a non-empty API path not starting with '-'.")

    result = {"changed": False}

    try:
        result['response'] = pvesh.get(query)
    except ProxmoxShellError as e:
        if e.data is not None:
            result["response"] = e.data

        module.fail_json(msg=e.message, status_code=e.status_code, **result)

    module.exit_json(**result)


if __name__ == '__main__':
    main()
