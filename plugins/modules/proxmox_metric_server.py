#!/usr/bin/python
# -*- coding: utf-8 -*-
# GNU General Public License v3.0+ (see LICENSE or https://www.gnu.org/licenses/gpl-3.0.txt)

ANSIBLE_METADATA = {
    "metadata_version": "0.1",
    "status": ["preview"],
    "supported_by": "thystips",
}

DOCUMENTATION = """
---
module: proxmox_metric_server
short_description: Manages the Metric Server in Proxmox
description:
    - Configures Proxmox VE metric server exports to InfluxDB or Graphite.
options:
    id:
        required: true
        type: str
        description:
            - ID of the server.
    port:
        type: int
        default: 8089
        description:
            - Port of the server.
    server:
        required: true
        type: str
        description:
            - Server dns name or IP address.
    type:
        type: str
        default: "influxdb"
        choices: [ "influxdb", "graphite" ]
        description:
            - Plugin type.
            - Changing the type of an existing server is not supported; remove and recreate it.
    protocol:
        type: str
        default: "udp"
        choices: [ "udp", "tcp", "http", "https" ]
        description:
            - Protocol used to send metrics.
            - '"http" and "https" are only available for "influxdb" type and using http v2 api.'
            - '"tcp" is only available for "graphite" type.'
            - Changing the protocol of an existing server is not supported; remove and recreate it to avoid orphaned options.
    disable:
        type: bool
        default: false
        description:
            - Disable the metric server.
    organization:
        type: str
        description:
            - Organization name.
            - Only available for "influxdb" with http v2 api.
    bucket:
        type: str
        description:
            - Bucket name for "influxdb" type.
            - Only useful with http v2 api or compatible.
    token:
        type: str
        description:
            - The InfluxDB access token.
            - Only necessary when using the http v2 api.
            - If the v2 compatibility api is used, use 'user:password' instead.
            - PVE never returns the token, so a change to it alone is not
              detected (see 'force_token').
    force_token:
        type: bool
        default: false
        description:
            - Re-apply the token even when no other option changed.
            - Requires O(token) to be set.
            - PVE never returns the token, so a token-only change cannot be
              detected; set this to true to force it (the task then reports
              changed on every run).
    path:
        type: str
        description:
            - Root Graphite path.
            - Only available for "graphite" type.
    api_path_prefix:
        type: str
        description:
            - An API path prefix inserted between '<host>:<port>/' and '/api2/'.
            - Can be useful if the InfluxDB service runs behind a reverse proxy.
            - Only available for "influxdb" with http v2 api.
    timeout:
        type: int
        description:
            - Timeout in seconds.
            - Only available for "influxdb" with http v2 api or Graphite TCP socket.
    max_body_size:
        type: bytes
        description:
            - Maximum body size in bytes.
            - Only available for "influxdb" with http v2 api.
            - PVE defaults to 25000000 bytes when omitted.
    mtu:
        type: int
        description:
            - MTU for UDP metrics transmission.
    verify_certificate:
        type: bool
        description:
            - Verify the SSL certificate.
            - Only available for "influxdb" with https.
    state:
        type: str
        default: "present"
        choices: [ "present", "absent" ]
        description:
            - Whether the server should exist or not.

author:
    - ThysTips (@thystips)
"""

EXAMPLES = """
- name: Create a new InfluxDB metric server
  proxmox_metric_server:
    id: "influxdb"
    port: 8086
    server: "influxdb.example.com"
    type: "influxdb"
    protocol: "http"
    organization: "myorg"
    bucket: "mybucket"
    token: "mytoken"
"""

RETURN = """
"""

from ansible.module_utils.basic import AnsibleModule  # noqa: E402
from ansible_collections.thystips.proxmox.plugins.module_utils.pvesh import ProxmoxShellError  # type: ignore # noqa: E402
from ansible_collections.thystips.proxmox.plugins.module_utils import pvesh  # type: ignore # noqa: E402


class ProxmoxMetricServer(object):
    def __init__(self, module):
        self.module = module
        self.id = module.params["id"]
        self.port = module.params["port"]
        self.server = module.params["server"]
        self.type = module.params["type"]
        self.protocol = module.params["protocol"]
        self.disable = module.params["disable"]
        self.organization = module.params["organization"]
        self.bucket = module.params["bucket"]
        self.token = module.params["token"]
        self.force_token = module.params["force_token"]
        self.path = module.params["path"]
        self.api_path_prefix = module.params["api_path_prefix"]
        self.timeout = module.params["timeout"]
        self.max_body_size = module.params["max_body_size"]
        self.mtu = module.params["mtu"]
        self.verify_certificate = module.params["verify_certificate"]
        self.state = module.params["state"]

        try:
            self.existing_servers = pvesh.get("cluster/metrics/server")
        except ProxmoxShellError as e:
            self.module.fail_json(msg=e.message, status_code=e.status_code)

        self.parse_servers()

    def parse_servers(self):
        self.servers = []
        self.servers.extend(
            existing_servers.get("id")
            for existing_servers in self.existing_servers
        )

    def lookup(self):
        # The index only exposes a few fields, fetch the full config instead.
        try:
            return pvesh.get(f"cluster/metrics/server/{self.id}")
        except ProxmoxShellError as e:
            self.module.fail_json(msg=e.message, status_code=e.status_code)

    def exists(self):
        return self.id in self.servers

    def prepare_server_args(self, create=True):
        args = {"port": self.port, "server": self.server}

        if create:
            args["type"] = self.type
        if self.protocol is not None:
            args["influxdbproto" if self.type == "influxdb" else "proto"] = self.protocol
        args["disable"] = int(self.disable)
        if self.organization is not None:
            args["organization"] = self.organization
        if self.bucket is not None:
            args["bucket"] = self.bucket
        if self.token is not None:
            args["token"] = self.token
        if self.path is not None:
            args["path"] = self.path
        if self.api_path_prefix is not None:
            args["api-path-prefix"] = self.api_path_prefix
        if self.timeout is not None:
            args["timeout"] = self.timeout
        if self.max_body_size is not None:
            args["max-body-size"] = self.max_body_size
        if self.mtu is not None:
            args["mtu"] = self.mtu
        if self.verify_certificate is not None:
            args["verify-certificate"] = int(self.verify_certificate)

        return args

    def remove_server(self):
        try:
            pvesh.delete(f"cluster/metrics/server/{self.id}")
            return (True, None)
        except ProxmoxShellError as e:
            return (False, e.message)

    def create_server(self):
        new_server = self.prepare_server_args()
        # PVE omits empty strings from status.cfg and rejects '' for formatted options.
        new_server = {key: value for key, value in new_server.items() if value != ''}

        try:
            pvesh.create(f"cluster/metrics/server/{self.id}", **new_server)
            return (True, None)
        except ProxmoxShellError as e:
            return (False, e.message)

    @staticmethod
    def normalize_value(value):
        # PVE and pvesh encode values differently, compare canonical strings.
        if isinstance(value, bool):
            value = int(value)
        if isinstance(value, list):
            value = ",".join(sorted(str(item) for item in value))
        return str(value)

    def modify_server(self):
        existing_server = self.lookup()
        if existing_server.get("type") not in (None, self.type):
            self.module.fail_json(
                msg="Changing the 'type' of an existing metric server is not supported; remove it (state=absent) and recreate it."
            )
        proto_key = "influxdbproto" if self.type == "influxdb" else "proto"
        if existing_server.get(proto_key) not in (None, self.protocol):
            self.module.fail_json(
                msg="Changing the 'protocol' of an existing metric server is not supported; remove it (state=absent) and recreate it to avoid orphaned options."
            )

        modified_server = self.prepare_server_args(create=False)
        updated_fields = []
        delete_fields = []
        error = None

        for key, new_value in list(modified_server.items()):
            if key == "token":
                # PVE never returns the token, so it cannot be diffed. Re-apply
                # it only when explicitly forced.
                if self.force_token:
                    updated_fields.append(key)
                continue
            if new_value == "":
                # PVE omits empty strings from status.cfg and rejects '' for formatted options.
                modified_server.pop(key)
                if existing_server.get(key) not in (None, ""):
                    updated_fields.append(key)
                    delete_fields.append(key)
                continue
            if key in existing_server:
                old_value = existing_server[key]
            elif key == "disable":
                # PVE omits 'disable' from status.cfg when it is 0.
                old_value = 0
            else:
                updated_fields.append(key)
                continue
            if self.normalize_value(new_value) != self.normalize_value(old_value):
                updated_fields.append(key)

        if delete_fields:
            modified_server["delete"] = ",".join(delete_fields)

        if self.module.check_mode:
            self.module.exit_json(
                changed=bool(updated_fields), expected_changes=updated_fields
            )

        if not updated_fields:
            # No changes necessary
            return (updated_fields, error)

        try:
            pvesh.set(f"cluster/metrics/server/{self.id}", **modified_server)
        except ProxmoxShellError as e:
            error = e.message

        return (updated_fields, error)


def main():
    # Refer to https://pve.proxmox.com/pve-docs/api-viewer/index.html#/cluster/metrics/server/{id}
    module_args = dict(
        id=dict(type="str", required=True),
        port=dict(type="int", default=8089),
        type=dict(type="str", default="influxdb", choices=["influxdb", "graphite"]),
        server=dict(type="str", required=True),
        protocol=dict(
            type="str",
            default="udp",
            choices=["udp", "tcp", "http", "https"],
        ),
        disable=dict(type="bool", default=False),
        organization=dict(type="str"),
        bucket=dict(type="str"),
        token=dict(type="str", no_log=True),
        force_token=dict(type="bool", default=False),
        path=dict(type="str"),
        api_path_prefix=dict(type="str"),
        timeout=dict(type="int"),
        max_body_size=dict(type="bytes"),
        mtu=dict(type="int"),
        verify_certificate=dict(type="bool"),
        state=dict(default="present", choices=["present", "absent"], type="str"),
    )

    module = AnsibleModule(
        argument_spec=module_args,
        supports_check_mode=True,
    )

    if module.params["state"] == "present":
        if module.params["force_token"] and not module.params["token"]:
            module.fail_json(
                msg="The 'force_token' parameter requires 'token' to be set."
            )

        if module.params["type"] == "graphite" and module.params["protocol"] not in [
            "tcp",
            "udp",
        ]:
            module.fail_json(
                msg="The 'protocol' parameter must be 'tcp' or 'udp' for 'graphite' type."
            )

        if module.params["type"] == "influxdb" and module.params["protocol"] == "tcp":
            module.fail_json(
                msg="The 'protocol' parameter must be 'udp', 'http' or 'https' for 'influxdb' type."
            )

        if module.params["type"] == "influxdb" and module.params["path"] is not None:
            module.fail_json(
                msg="The 'path' parameter is only available for 'graphite' type."
            )

        if module.params["protocol"] not in ["http", "https"]:
            if any(
                module.params.get(param) is not None
                for param in ["organization", "bucket", "token", "api_path_prefix"]
            ):
                module.fail_json(
                    msg="The 'organization', 'bucket', 'token' and 'api_path_prefix' parameters are only available for 'influxdb' with http v2 api."
                )
        else:
            missing = [
                param
                for param in ["organization", "bucket", "token"]
                if not module.params.get(param)
            ]
            if missing:
                module.fail_json(
                    msg="protocol is {} but all of the following are missing: {}".format(
                        module.params["protocol"], ", ".join(missing)
                    )
                )

        if (
            module.params["protocol"] in ["tcp", "http", "https"]
            and module.params["mtu"] is not None
        ):
            module.fail_json(
                msg="The 'mtu' parameter is only available for 'udp' protocol."
            )

        if module.params["protocol"] == "udp" and module.params["timeout"] is not None:
            module.fail_json(
                msg="The 'timeout' parameter is only available for 'influxdb' with http v2 api or Graphite TCP socket."
            )

        if module.params["max_body_size"] is not None and (
            module.params["protocol"] not in ["http", "https"]
            or module.params["type"] == "graphite"
        ):
            module.fail_json(
                msg="The 'max_body_size' parameter is only available for 'influxdb' with http v2 api."
            )

        if (
            module.params["protocol"] != "https"
            and module.params["verify_certificate"] is not None
        ):
            module.fail_json(
                msg="The 'verify_certificate' parameter is only available for 'influxdb' with https."
            )

    if '/' in module.params["id"] or module.params["id"].startswith('-'):
        module.fail_json(msg="Invalid 'id': must not contain '/' or start with '-'.")

    server = ProxmoxMetricServer(module)

    changed = False
    error = None
    result = {"id": server.id, "state": server.state, "changed": False}
    if server.state == "absent":
        if server.exists():
            if module.check_mode:
                module.exit_json(changed=True)

            (changed, error) = server.remove_server()
    elif server.state == "present":
        if not server.exists():
            if module.check_mode:
                module.exit_json(changed=True)

            (changed, error) = server.create_server()
        else:
            (updated_fields, error) = server.modify_server()

            if updated_fields:
                changed = True
                result["updated_fields"] = updated_fields

    if error is not None:
        module.fail_json(name=server.id, msg=error)

    result["changed"] = changed
    module.exit_json(**result)


if __name__ == "__main__":
    main()
