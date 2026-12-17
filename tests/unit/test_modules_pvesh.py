"""Unit tests running module main() with real AnsibleModule validation and mocked pvesh."""

import contextlib
import importlib
import importlib.machinery
import io
import json
import sys
import types
import unittest
from pathlib import Path
from unittest import mock

from ansible.module_utils import basic

REPO_ROOT = Path(__file__).resolve().parents[2]
COLLECTION = "ansible_collections.thystips.proxmox"


def _load_module(name):
    """Import a module from this checkout as ansible_collections.thystips.proxmox."""
    if COLLECTION not in sys.modules:
        for package, path in (
            ("ansible_collections", None),
            ("ansible_collections.thystips", None),
            (COLLECTION, REPO_ROOT),
        ):
            module = types.ModuleType(package)
            module.__path__ = [] if path is None else [str(path)]
            module.__package__ = package
            module.__spec__ = importlib.machinery.ModuleSpec(
                package, loader=None, is_package=True
            )
            sys.modules[package] = module
        sys.modules["ansible_collections"].thystips = sys.modules["ansible_collections.thystips"]
        sys.modules["ansible_collections.thystips"].proxmox = sys.modules[COLLECTION]

    return importlib.import_module("{}.plugins.modules.{}".format(COLLECTION, name))


def run_module(module, params):
    """Invoke module.main() and return (exit_code, parsed_json_result)."""
    buffer = json.dumps({"ANSIBLE_MODULE_ARGS": params}).encode("utf-8")
    stdout = io.StringIO()
    with mock.patch.object(basic, "_ANSIBLE_ARGS", buffer), \
            mock.patch.object(basic, "_ANSIBLE_PROFILE", "legacy"), \
            mock.patch.object(basic, "_PARSED_MODULE_ARGS", None), \
            contextlib.redirect_stdout(stdout):
        try:
            module.main()
        except SystemExit as exc:
            code = exc.code or 0
        else:
            raise AssertionError("module.main() returned without calling exit_json/fail_json")

    lines = stdout.getvalue().strip().splitlines()
    if not lines:
        raise AssertionError("module.main() produced no JSON output")
    return code, json.loads(lines[-1])


def shell_error(status, message):
    pvesh = importlib.import_module("{}.plugins.module_utils.pvesh".format(COLLECTION))
    return pvesh.ProxmoxShellError({"status": status, "message": message})


class ProxmoxUserTokenTest(unittest.TestCase):
    def setUp(self):
        self.module = _load_module("proxmox_user_token")

    def test_create_token_returns_secret_and_privsep_flag(self):
        created = {"value": "secret-uuid", "full-tokenid": "pveapi@pve!terraform"}
        existing = [{"tokenid": "terraform", "comment": "TF", "expire": 0, "privsep": 0}]
        with mock.patch.object(self.module.pvesh, "get", side_effect=[[], existing]), \
                mock.patch.object(self.module.pvesh, "create", return_value=created) as create, \
                mock.patch.object(self.module.pvesh, "set") as set_mock:
            code, result = run_module(self.module, {
                "userid": "pveapi@pve",
                "tokenid": "terraform",
                "comment": "TF",
                "privsep": False,
            })

        self.assertEqual(code, 0, result)
        self.assertTrue(result["changed"])
        self.assertEqual(result["value"], "secret-uuid")
        self.assertEqual(result["full_tokenid"], "pveapi@pve!terraform")
        self.assertEqual(result["token"]["tokenid"], "terraform")
        create.assert_called_once_with(
            "access/users/pveapi@pve/token/terraform",
            expire=0,
            privsep=0,
            comment="TF",
        )
        set_mock.assert_not_called()

    def test_existing_token_with_string_values_is_idempotent(self):
        existing = [{"tokenid": "terraform", "comment": "TF", "expire": "0", "privsep": "0"}]
        with mock.patch.object(self.module.pvesh, "get", return_value=existing), \
                mock.patch.object(self.module.pvesh, "create") as create, \
                mock.patch.object(self.module.pvesh, "set") as set_mock:
            code, result = run_module(self.module, {
                "userid": "pveapi@pve",
                "tokenid": "terraform",
                "comment": "TF",
                "privsep": False,
            })

        self.assertEqual(code, 0, result)
        self.assertFalse(result["changed"])
        self.assertNotIn("value", result)
        create.assert_not_called()
        set_mock.assert_not_called()

    def test_update_token_in_check_mode_reports_changes_without_set(self):
        existing = [{"tokenid": "terraform", "comment": "old", "expire": "0", "privsep": "1"}]
        with mock.patch.object(self.module.pvesh, "get", return_value=existing), \
                mock.patch.object(self.module.pvesh, "set") as set_mock:
            code, result = run_module(self.module, {
                "userid": "pveapi@pve",
                "tokenid": "terraform",
                "comment": "new",
                "privsep": False,
                "_ansible_check_mode": True,
            })

        self.assertEqual(code, 0, result)
        self.assertTrue(result["changed"])
        self.assertEqual(result["expected_changes"], ["privsep", "comment"])
        set_mock.assert_not_called()

    def test_lookup_error_fails_json(self):
        with mock.patch.object(
                self.module.pvesh, "get",
                side_effect=shell_error(500, "pvesh unavailable")):
            code, result = run_module(self.module, {
                "userid": "pveapi@pve",
                "tokenid": "terraform",
            })

        self.assertEqual(code, 1)
        self.assertTrue(result["failed"])
        self.assertEqual(result["msg"], "pvesh unavailable")


class ProxmoxMetricServerTest(unittest.TestCase):
    def setUp(self):
        self.module = _load_module("proxmox_metric_server")

    def test_create_influxdb_http_server(self):
        with mock.patch.object(self.module.pvesh, "get", return_value=[]), \
                mock.patch.object(self.module.pvesh, "create") as create:
            code, result = run_module(self.module, {
                "id": "influxdb",
                "server": "metrics.example.com",
                "port": 8086,
                "protocol": "http",
                "organization": "org",
                "bucket": "bkt",
                "token": "s3cret",
            })

        self.assertEqual(code, 0, result)
        self.assertTrue(result["changed"])
        public_result = {k: v for k, v in result.items() if not k.startswith("_ansible_")}
        self.assertNotIn("s3cret", json.dumps(public_result))
        create.assert_called_once_with(
            "cluster/metrics/server/influxdb",
            port=8086,
            server="metrics.example.com",
            type="influxdb",
            influxdbproto="http",
            disable=0,
            organization="org",
            bucket="bkt",
            token="s3cret",
        )

    def test_existing_server_with_pve_defaults_is_idempotent(self):
        detail = {
            "id": "influxdb",
            "port": "8089",
            "server": "metrics.example.com",
            "type": "influxdb",
            "influxdbproto": "udp",
        }
        with mock.patch.object(
                self.module.pvesh, "get",
                side_effect=[[{"id": "influxdb"}], detail]), \
                mock.patch.object(self.module.pvesh, "set") as set_mock, \
                mock.patch.object(self.module.pvesh, "create") as create:
            code, result = run_module(self.module, {
                "id": "influxdb",
                "server": "metrics.example.com",
            })

        self.assertEqual(code, 0, result)
        self.assertFalse(result["changed"])
        set_mock.assert_not_called()
        create.assert_not_called()

    def test_token_only_update_requires_force_token(self):
        detail = {
            "id": "influxdb",
            "port": 8089,
            "server": "metrics.example.com",
            "type": "influxdb",
            "influxdbproto": "udp",
        }
        params = {
            "id": "influxdb",
            "server": "metrics.example.com",
            "token": "rotated",
            "_ansible_check_mode": True,
        }
        with mock.patch.object(
                self.module.pvesh, "get",
                side_effect=lambda resource: [{"id": "influxdb"}] if resource == "cluster/metrics/server" else detail), \
                mock.patch.object(self.module.pvesh, "set") as set_mock:
            code, result = run_module(self.module, params)
            self.assertEqual(code, 0, result)
            self.assertFalse(result["changed"])

            params["force_token"] = True
            code, result = run_module(self.module, params)
            self.assertEqual(code, 0, result)
            self.assertTrue(result["changed"])
            self.assertEqual(result["expected_changes"], ["token"])
            set_mock.assert_not_called()

    def test_invalid_protocol_combination_fails_before_pvesh(self):
        with mock.patch.object(self.module.pvesh, "get") as get_mock:
            code, result = run_module(self.module, {
                "id": "graphite",
                "server": "metrics.example.com",
                "type": "graphite",
                "protocol": "http",
            })

        self.assertEqual(code, 1)
        self.assertTrue(result["failed"])
        get_mock.assert_not_called()


class ProxmoxStorageTest(unittest.TestCase):
    def setUp(self):
        self.module = _load_module("proxmox_storage")

    def test_create_zfspool_with_prune_backups_and_blocksize(self):
        with mock.patch.object(self.module.pvesh, "get", return_value=[]), \
                mock.patch.object(self.module.pvesh, "create") as create:
            code, result = run_module(self.module, {
                "name": "zfs1",
                "type": "zfspool",
                "pool": "rpool/data",
                "content": ["images", "rootdir", "backup"],
                "sparse": True,
                "blocksize": "16k",
                "prune_backups": [
                    {"option": "keep-daily", "value": 7},
                    {"option": "keep-last", "value": 3},
                ],
            })

        self.assertEqual(code, 0, result)
        self.assertTrue(result["changed"])
        create.assert_called_once_with(
            "storage",
            storage="zfs1",
            type="zfspool",
            content="images,rootdir,backup",
            disable=0,
            pool="rpool/data",
            sparse=1,
            blocksize="16k",
            **{"prune-backups": "keep-daily=7,keep-last=3"},
        )

    def test_existing_storage_with_unordered_content_is_idempotent(self):
        existing = [{
            "storage": "local",
            "type": "dir",
            "content": "iso,images",
            "path": "/var/lib/vz",
            "disable": 0,
        }]
        with mock.patch.object(self.module.pvesh, "get", return_value=existing), \
                mock.patch.object(self.module.pvesh, "set") as set_mock, \
                mock.patch.object(self.module.pvesh, "create") as create:
            code, result = run_module(self.module, {
                "name": "local",
                "type": "dir",
                "path": "/var/lib/vz",
                "content": ["images", "iso"],
            })

        self.assertEqual(code, 0, result)
        self.assertFalse(result["changed"])
        set_mock.assert_not_called()
        create.assert_not_called()

    def test_update_storage_in_check_mode_reports_staged_fields(self):
        existing = [{
            "storage": "local",
            "type": "dir",
            "content": "images",
            "path": "/old",
            "disable": 0,
        }]
        with mock.patch.object(self.module.pvesh, "get", return_value=existing), \
                mock.patch.object(self.module.pvesh, "set") as set_mock:
            code, result = run_module(self.module, {
                "name": "local",
                "type": "dir",
                "path": "/new",
                "content": ["images", "iso"],
                "_ansible_check_mode": True,
            })

        self.assertEqual(code, 0, result)
        self.assertTrue(result["changed"])
        self.assertEqual(result["expected_changes"], ["content", "path"])
        set_mock.assert_not_called()

    def test_prune_backups_rejects_bool_for_non_keep_all_option(self):
        with mock.patch.object(self.module.pvesh, "get", return_value=[]), \
                mock.patch.object(self.module.pvesh, "create") as create:
            code, result = run_module(self.module, {
                "name": "local",
                "type": "dir",
                "path": "/var/lib/vz",
                "content": ["backup"],
                "prune_backups": [{"option": "keep-last", "value": True}],
            })

        self.assertEqual(code, 1)
        self.assertTrue(result["failed"])
        self.assertIn("must be integers", result["msg"])
        create.assert_not_called()


class ProxmoxACLTest(unittest.TestCase):
    def setUp(self):
        self.module = _load_module("proxmox_acl")

    def test_create_acl_for_user_and_token(self):
        with mock.patch.object(self.module.pvesh, "get", return_value=[]), \
                mock.patch.object(self.module.pvesh, "set") as set_mock:
            code, result = run_module(self.module, {
                "path": "/vms",
                "roles": ["PVEVMAdmin", "PVEAuditor"],
                "users": ["pveapi@pve"],
                "tokens": ["pveapi@pve!terraform"],
            })

        self.assertEqual(code, 0, result)
        self.assertTrue(result["changed"])
        set_mock.assert_called_once_with(
            "access/acl",
            delete=0,
            path="/vms",
            roles="PVEVMAdmin,PVEAuditor",
            users="pveapi@pve",
            tokens="pveapi@pve!terraform",
        )

    def test_existing_acl_with_string_propagate_is_idempotent(self):
        existing = [{
            "path": "/vms",
            "propagate": "1",
            "roleid": "PVEVMAdmin",
            "type": "user",
            "ugid": "pveapi@pve",
        }]
        with mock.patch.object(self.module.pvesh, "get", return_value=existing), \
                mock.patch.object(self.module.pvesh, "set") as set_mock:
            code, result = run_module(self.module, {
                "path": "/vms",
                "roles": ["PVEVMAdmin"],
                "users": ["pveapi@pve"],
            })

        self.assertEqual(code, 0, result)
        self.assertFalse(result["changed"])
        set_mock.assert_not_called()

    def test_absent_acl_check_mode_and_delete(self):
        existing = [{
            "path": "/vms",
            "propagate": 1,
            "roleid": "PVEVMAdmin",
            "type": "user",
            "ugid": "pveapi@pve",
        }]
        params = {
            "path": "/vms",
            "roles": ["PVEVMAdmin"],
            "users": ["pveapi@pve"],
            "state": "absent",
            "_ansible_check_mode": True,
        }
        with mock.patch.object(self.module.pvesh, "get", return_value=existing), \
                mock.patch.object(self.module.pvesh, "set") as set_mock:
            code, result = run_module(self.module, params)
            self.assertEqual(code, 0, result)
            self.assertTrue(result["changed"])
            set_mock.assert_not_called()

            params["_ansible_check_mode"] = False
            code, result = run_module(self.module, params)
            self.assertEqual(code, 0, result)
            self.assertTrue(result["changed"])
            set_mock.assert_called_once_with(
                "access/acl",
                delete=1,
                path="/vms",
                roles="PVEVMAdmin",
                users="pveapi@pve",
            )


class ProxmoxLookupErrorTest(unittest.TestCase):
    def test_group_lookup_error_reports_pvesh_message(self):
        module = _load_module("proxmox_group")
        with mock.patch.object(
                module.pvesh, "get",
                side_effect=shell_error(500, "permission denied")):
            code, result = run_module(module, {"name": "Admins"})

        self.assertEqual(code, 1)
        self.assertTrue(result["failed"])
        self.assertEqual(result["msg"], "permission denied")

    def test_pool_lookup_error_reports_pvesh_message(self):
        module = _load_module("proxmox_pool")
        with mock.patch.object(
                module.pvesh, "get",
                side_effect=shell_error(500, "permission denied")):
            code, result = run_module(module, {"name": "dev"})

        self.assertEqual(code, 1)
        self.assertTrue(result["failed"])
        self.assertEqual(result["msg"], "permission denied")


if __name__ == "__main__":
    unittest.main()
