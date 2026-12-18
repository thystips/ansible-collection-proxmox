"""Unit tests running module main() with real AnsibleModule validation and mocked transport."""

import contextlib
import glob
import importlib
import importlib.machinery
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest import mock

import yaml
from ansible.module_utils import _internal, basic
from ansible.module_utils.common import warnings as module_warnings

try:
    from ansible.module_utils._internal._secrets import _Fixed4Matcher, _secret_masker
    from ansible.module_utils._internal._secrets_object import mask_object
    from ansible.module_utils.secrets import mask_secrets, register_secrets
except ImportError:  # ansible-core < 2.22
    _secret_masker = None
    mask_object = None
    mask_secrets = None
    register_secrets = None

REPO_ROOT = Path(__file__).resolve().parents[2]
COLLECTION = "ansible_collections.thystips.proxmox"


def _reset_ansible_warnings():
    for store in ("_global_warnings", "_global_deprecations"):
        bucket = getattr(module_warnings, store, None)
        if bucket is not None:
            bucket.clear()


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


def _reset_secret_masker():
    if _secret_masker is None:
        return
    with _secret_masker._lock:
        _secret_masker._new_secret_trackers.clear()
        _secret_masker._matcher = _Fixed4Matcher()
        _secret_masker._secrets.clear()
        _secret_masker._forms.clear()
        _secret_masker._json_forms.clear()


def run_module(module, params):
    """Invoke module.main() and return (exit_code, parsed_json_result)."""
    buffer = json.dumps({"ANSIBLE_MODULE_ARGS": params}).encode("utf-8")
    stdout = io.StringIO()
    _reset_ansible_warnings()
    _reset_secret_masker()
    try:
        with mock.patch.object(basic, "_ANSIBLE_ARGS", buffer), \
                mock.patch.object(basic, "_ANSIBLE_PROFILE", "legacy"), \
                mock.patch.object(basic, "_PARSED_MODULE_ARGS", None), \
                mock.patch.object(_internal, "is_controller", False), \
                contextlib.redirect_stdout(stdout):
            try:
                module.main()
            except SystemExit as exc:
                code = exc.code or 0
            else:
                raise AssertionError("module.main() returned without calling exit_json/fail_json")
    finally:
        _reset_ansible_warnings()

    lines = stdout.getvalue().strip().splitlines()
    if not lines:
        raise AssertionError("module.main() produced no JSON output")
    result = json.loads(lines[-1])
    if new_secrets := result.pop("_ansible_new_secrets", None):
        # ansible-core >= 2.22: UnifiedTaskResult._from_result_dict pops this key and
        # registers the values on the controller masker before display/callbacks.
        register_secrets([str(secret) for secret in new_secrets])
    return code, result


def shell_error(status, message):
    pvesh = importlib.import_module("{}.plugins.module_utils.pvesh".format(COLLECTION))
    return pvesh.ProxmoxShellError({"status": status, "message": message})


def pve_delete_aware_set(stored, reject_empty=()):
    """Simulate PVE SectionConfig update: reject empty formatted values and apply --delete."""
    def _set(resource, **params):
        for key in reject_empty:
            if params.get(key) == "":
                raise shell_error(400, "{}: invalid format - empty value rejected".format(key))
        for key in params.get("delete", "").split(","):
            if key:
                stored.pop(key, None)
        stored.update({k: v for k, v in params.items() if k != "delete"})
    return _set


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

    def test_empty_comment_reloaded_from_pve_is_idempotent(self):
        for existing in (
                {"tokenid": "terraform", "comment": "", "expire": "0", "privsep": "1"},
                {"tokenid": "terraform", "expire": 0, "privsep": True}):
            with self.subTest(existing=existing), \
                    mock.patch.object(self.module.pvesh, "get", return_value=[existing]), \
                    mock.patch.object(self.module.pvesh, "set") as set_mock:
                code, result = run_module(self.module, {
                    "userid": "pveapi@pve",
                    "tokenid": "terraform",
                    "comment": "",
                })

                self.assertEqual(code, 0, result)
                self.assertFalse(result["changed"])
                set_mock.assert_not_called()

    def test_clear_comment_to_empty_string_updates_and_check_mode(self):
        existing = [{"tokenid": "terraform", "comment": "old", "expire": "0", "privsep": "1"}]
        params = {
            "userid": "pveapi@pve",
            "tokenid": "terraform",
            "comment": "",
            "_ansible_check_mode": True,
        }
        with mock.patch.object(self.module.pvesh, "get", return_value=existing), \
                mock.patch.object(self.module.pvesh, "set") as set_mock:
            code, result = run_module(self.module, params)
            self.assertEqual(code, 0, result)
            self.assertTrue(result["changed"])
            self.assertEqual(result["expected_changes"], ["comment"])
            set_mock.assert_not_called()

            params["_ansible_check_mode"] = False
            code, result = run_module(self.module, params)
            self.assertEqual(code, 0, result)
            self.assertTrue(result["changed"])
            self.assertEqual(result["updated_fields"], ["comment"])
            set_mock.assert_called_once_with(
                "access/users/pveapi@pve/token/terraform",
                expire=0,
                privsep=1,
                comment="",
            )

    def test_omitted_comment_keeps_existing_comment(self):
        existing = [{"tokenid": "terraform", "comment": "keep", "expire": "0", "privsep": "1"}]
        with mock.patch.object(self.module.pvesh, "get", return_value=existing), \
                mock.patch.object(self.module.pvesh, "set") as set_mock:
            code, result = run_module(self.module, {
                "userid": "pveapi@pve",
                "tokenid": "terraform",
            })

        self.assertEqual(code, 0, result)
        self.assertFalse(result["changed"])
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
            "influxdbproto": "http",
            "organization": "org",
            "bucket": "bkt",
        }
        params = {
            "id": "influxdb",
            "server": "metrics.example.com",
            "protocol": "http",
            "organization": "org",
            "bucket": "bkt",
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

    def test_absent_http_https_does_not_require_influx_secrets(self):
        for protocol in ("http", "https"):
            for check_mode in (False, True):
                with self.subTest(protocol=protocol, check_mode=check_mode), \
                        mock.patch.object(self.module.pvesh, "get", return_value=[{"id": "influxdb"}]), \
                        mock.patch.object(self.module.pvesh, "delete") as delete:
                    code, result = run_module(self.module, {
                        "id": "influxdb",
                        "server": "metrics.example.com",
                        "protocol": protocol,
                        "state": "absent",
                        "_ansible_check_mode": check_mode,
                    })

                    self.assertEqual(code, 0, result)
                    self.assertTrue(result["changed"])
                    if check_mode:
                        delete.assert_not_called()
                    else:
                        delete.assert_called_once_with("cluster/metrics/server/influxdb")

    def test_present_http_requires_organization_bucket_token(self):
        with mock.patch.object(self.module.pvesh, "get") as get_mock:
            code, result = run_module(self.module, {
                "id": "influxdb",
                "server": "metrics.example.com",
                "protocol": "https",
                "organization": "org",
            })

        self.assertEqual(code, 1)
        self.assertIn("bucket", result["msg"])
        self.assertIn("token", result["msg"])
        get_mock.assert_not_called()

    def test_present_http_rejects_empty_organization_bucket_token(self):
        for protocol in ("http", "https"):
            for empty_param in ("organization", "bucket", "token"):
                params = {
                    "id": "influxdb",
                    "server": "metrics.example.com",
                    "protocol": protocol,
                    "organization": "org",
                    "bucket": "bkt",
                    "token": "s3cret",
                    empty_param: "",
                }
                with self.subTest(protocol=protocol, empty_param=empty_param), \
                        mock.patch.object(self.module.pvesh, "get") as get_mock:
                    code, result = run_module(self.module, params)

                self.assertEqual(code, 1, result)
                self.assertIn("missing", result["msg"])
                self.assertIn(empty_param, result["msg"])
                get_mock.assert_not_called()

        with mock.patch.object(self.module.pvesh, "get") as get_mock:
            code, result = run_module(self.module, {
                "id": "influxdb",
                "server": "metrics.example.com",
                "protocol": "http",
                "organization": "org",
                "bucket": "bkt",
                "token": "",
                "force_token": True,
            })

        self.assertEqual(code, 1, result)
        self.assertIn("force_token", result["msg"])
        get_mock.assert_not_called()

    def test_type_change_on_existing_server_is_refused(self):
        detail = {
            "id": "metrics",
            "type": "influxdb",
            "influxdbproto": "udp",
            "server": "metrics.example.com",
            "port": 8089,
        }
        for check_mode in (False, True):
            with self.subTest(check_mode=check_mode), \
                    mock.patch.object(
                        self.module.pvesh, "get",
                        side_effect=[[{"id": "metrics"}], detail]), \
                    mock.patch.object(self.module.pvesh, "set") as set_mock, \
                    mock.patch.object(self.module.pvesh, "create") as create:
                code, result = run_module(self.module, {
                    "id": "metrics",
                    "server": "metrics.example.com",
                    "type": "graphite",
                    "protocol": "udp",
                    "_ansible_check_mode": check_mode,
                })

                self.assertEqual(code, 1)
                self.assertIn("'type'", result["msg"])
                set_mock.assert_not_called()
                create.assert_not_called()

    def test_protocol_change_on_existing_server_is_refused(self):
        detail = {
            "id": "influxdb",
            "type": "influxdb",
            "influxdbproto": "http",
            "organization": "org",
            "bucket": "bkt",
            "server": "metrics.example.com",
            "port": 8086,
        }
        for new_protocol, extra in (("udp", {}), ("https", {"verify_certificate": True})):
            params = {
                "id": "influxdb",
                "server": "metrics.example.com",
                "port": 8086,
                "protocol": new_protocol,
                **extra,
            }
            if new_protocol == "https":
                params.update({"organization": "org", "bucket": "bkt", "token": "s3cret"})
            for check_mode in (False, True):
                with self.subTest(protocol=new_protocol, check_mode=check_mode), \
                        mock.patch.object(
                            self.module.pvesh, "get",
                            side_effect=[[{"id": "influxdb"}], detail]), \
                        mock.patch.object(self.module.pvesh, "set") as set_mock:
                    code, result = run_module(self.module, dict(params, _ansible_check_mode=check_mode))

                    self.assertEqual(code, 1)
                    self.assertIn("'protocol'", result["msg"])
                    set_mock.assert_not_called()

    def test_http_only_options_rejected_for_non_http_protocols(self):
        for protocol, extra in (("udp", {}), ("tcp", {"type": "graphite"})):
            for option in ("organization", "bucket", "token", "api_path_prefix"):
                with self.subTest(protocol=protocol, option=option), \
                        mock.patch.object(self.module.pvesh, "get") as get_mock:
                    code, result = run_module(self.module, {
                        "id": "metrics",
                        "server": "metrics.example.com",
                        "protocol": protocol,
                        option: "value",
                        **extra,
                    })

                    self.assertEqual(code, 1)
                    self.assertIn("http v2", result["msg"])
                    get_mock.assert_not_called()

    def test_force_token_without_token_fails(self):
        with mock.patch.object(self.module.pvesh, "get") as get_mock:
            code, result = run_module(self.module, {
                "id": "influxdb",
                "server": "metrics.example.com",
                "protocol": "http",
                "organization": "org",
                "bucket": "bkt",
                "force_token": True,
            })

        self.assertEqual(code, 1)
        self.assertIn("force_token", result["msg"])
        get_mock.assert_not_called()

    def test_https_server_with_http_v2_options_is_accepted(self):
        with mock.patch.object(self.module.pvesh, "get", return_value=[]), \
                mock.patch.object(self.module.pvesh, "create") as create:
            code, result = run_module(self.module, {
                "id": "influxdb",
                "server": "metrics.example.com",
                "protocol": "https",
                "organization": "org",
                "bucket": "bkt",
                "token": "s3cret",
                "api_path_prefix": "influx",
                "verify_certificate": True,
            })

        self.assertEqual(code, 0, result)
        self.assertTrue(result["changed"])
        self.assertNotIn("s3cret", json.dumps(result))
        create.assert_called_once_with(
            "cluster/metrics/server/influxdb",
            port=8089,
            server="metrics.example.com",
            type="influxdb",
            influxdbproto="https",
            disable=0,
            organization="org",
            bucket="bkt",
            token="s3cret",
            **{"api-path-prefix": "influx", "verify-certificate": 1},
        )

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

    def test_write_errors_fail_json(self):
        detail = {
            "id": "influxdb",
            "type": "influxdb",
            "influxdbproto": "udp",
            "server": "old.example.com",
            "port": 8089,
        }
        cases = (
            ("create", {"id": "influxdb", "server": "metrics.example.com"}, [[]]),
            ("set", {"id": "influxdb", "server": "new.example.com"}, [[{"id": "influxdb"}], detail]),
            ("delete", {"id": "influxdb", "server": "metrics.example.com", "state": "absent"}, [[{"id": "influxdb"}]]),
        )
        for action, params, get_side_effect in cases:
            with self.subTest(action=action), \
                    mock.patch.object(self.module.pvesh, "get", side_effect=get_side_effect), \
                    mock.patch.object(self.module.pvesh, action, side_effect=shell_error(500, action + " boom")):
                code, result = run_module(self.module, params)

            self.assertEqual(code, 1, result)
            self.assertTrue(result["failed"])
            self.assertEqual(result["msg"], action + " boom")

    def test_empty_string_options_clear_via_delete_and_converge_on_second_run(self):
        cases = (
            (
                {"id": "graphite", "type": "graphite", "server": "metrics.example.com", "port": 2003, "protocol": "udp"},
                {"path": "proxmox.mycluster"},
                {"path": ""},
                ["path"],
                ("path",),
                {"port": 2003, "server": "metrics.example.com", "proto": "udp", "disable": 0, "delete": "path"},
            ),
            (
                {"id": "influxdb", "type": "influxdb", "server": "metrics.example.com", "port": 8086,
                 "protocol": "http", "organization": "org", "bucket": "bkt", "token": "s3cret"},
                {"organization": "org", "bucket": "bkt", "api-path-prefix": "influx"},
                {"api_path_prefix": ""},
                ["api-path-prefix"],
                (),
                {"port": 8086, "server": "metrics.example.com", "influxdbproto": "http", "disable": 0,
                 "organization": "org", "bucket": "bkt", "token": "s3cret", "delete": "api-path-prefix"},
            ),
        )
        for base_params, initial_extra, desired_extra, expected_fields, reject_empty, expected_set in cases:
            with self.subTest(params=base_params):
                stored = {
                    "id": base_params["id"], "type": base_params["type"],
                    "server": base_params["server"], "port": str(base_params["port"]),
                    "disable": 0, **initial_extra,
                }
                stored["influxdbproto" if base_params["type"] == "influxdb" else "proto"] = base_params["protocol"]
                params = dict(base_params, **desired_extra)
                with mock.patch.object(
                        self.module.pvesh, "get",
                        side_effect=lambda r: [{"id": base_params["id"]}] if r == "cluster/metrics/server"
                        else {k: v for k, v in stored.items() if v != ""}), \
                        mock.patch.object(
                            self.module.pvesh, "set",
                            side_effect=pve_delete_aware_set(stored, reject_empty=reject_empty)) as set_mock:
                    for run in (1, 2):
                        code, result = run_module(self.module, params)
                        self.assertEqual(code, 0, result)
                        if run == 1:
                            self.assertTrue(result["changed"])
                            self.assertEqual(result["updated_fields"], expected_fields)
                            set_mock.assert_called_once_with(
                                "cluster/metrics/server/{}".format(base_params["id"]), **expected_set
                            )
                        else:
                            self.assertFalse(result["changed"])
                            set_mock.assert_called_once()

    def test_empty_string_absent_from_lookup_does_not_set_or_delete(self):
        detail = {
            "id": "graphite", "type": "graphite", "server": "metrics.example.com",
            "port": 2003, "proto": "udp", "disable": 0,
        }
        with mock.patch.object(
                self.module.pvesh, "get", side_effect=[[{"id": "graphite"}], detail]), \
                mock.patch.object(self.module.pvesh, "set") as set_mock:
            code, result = run_module(self.module, {
                "id": "graphite", "type": "graphite", "server": "metrics.example.com",
                "port": 2003, "protocol": "udp", "path": "",
            })

        self.assertEqual(code, 0, result)
        self.assertFalse(result["changed"])
        set_mock.assert_not_called()

    def test_empty_string_delete_in_check_mode_skips_set(self):
        detail = {
            "id": "graphite", "type": "graphite", "server": "metrics.example.com",
            "port": 2003, "proto": "udp", "disable": 0, "path": "proxmox.mycluster",
        }
        with mock.patch.object(
                self.module.pvesh, "get", side_effect=[[{"id": "graphite"}], detail]), \
                mock.patch.object(self.module.pvesh, "set") as set_mock:
            code, result = run_module(self.module, {
                "id": "graphite", "type": "graphite", "server": "metrics.example.com",
                "port": 2003, "protocol": "udp", "path": "", "_ansible_check_mode": True,
            })

        self.assertEqual(code, 0, result)
        self.assertTrue(result["changed"])
        self.assertEqual(result["expected_changes"], ["path"])
        set_mock.assert_not_called()

    def test_create_omits_empty_string_options(self):
        for params, absent_key in (
            ({"id": "graphite", "type": "graphite", "server": "metrics.example.com", "protocol": "udp", "path": ""}, "path"),
            ({"id": "influxdb", "type": "influxdb", "server": "metrics.example.com", "protocol": "http",
              "organization": "org", "bucket": "bkt", "token": "s3cret", "api_path_prefix": ""}, "api-path-prefix"),
        ):
            with self.subTest(id=params["id"]), \
                    mock.patch.object(self.module.pvesh, "get", return_value=[]), \
                    mock.patch.object(self.module.pvesh, "create") as create:
                code, result = run_module(self.module, params)

            self.assertEqual(code, 0, result)
            self.assertTrue(result["changed"])
            create.assert_called_once()
            self.assertNotIn(absent_key, create.call_args.kwargs)

    def test_delete_option_api_error_fails_json(self):
        detail = {
            "id": "graphite", "type": "graphite", "server": "metrics.example.com",
            "port": 2003, "proto": "udp", "disable": 0, "path": "proxmox.mycluster",
        }
        with mock.patch.object(
                self.module.pvesh, "get", side_effect=[[{"id": "graphite"}], detail]), \
                mock.patch.object(
                    self.module.pvesh, "set",
                    side_effect=shell_error(500, "delete path boom")) as set_mock:
            code, result = run_module(self.module, {
                "id": "graphite", "type": "graphite", "server": "metrics.example.com",
                "port": 2003, "protocol": "udp", "path": "",
            })

        self.assertEqual(code, 1, result)
        self.assertEqual(result["msg"], "delete path boom")
        self.assertEqual(set_mock.call_args.kwargs["delete"], "path")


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

    def _run_existing(self, existing, params, check_mode=False):
        pve_params = dict(params)
        if check_mode:
            pve_params["_ansible_check_mode"] = True
        with mock.patch.object(self.module.pvesh, "get", return_value=[existing]), \
                mock.patch.object(self.module.pvesh, "set") as set_mock, \
                mock.patch.object(self.module.pvesh, "create") as create:
            code, result = run_module(self.module, pve_params)
        return code, result, set_mock, create

    def test_aliases_storagetype_and_storagecontent_create_storage(self):
        with mock.patch.object(self.module.pvesh, "get", return_value=[]), \
                mock.patch.object(self.module.pvesh, "create") as create:
            code, result = run_module(self.module, {
                "name": "d1",
                "storagetype": "dir",
                "path": "/x",
                "storagecontent": ["iso"],
            })

        self.assertEqual(code, 0, result)
        self.assertTrue(result["changed"])
        create.assert_called_once_with(
            "storage", storage="d1", type="dir", content="iso", disable=0, path="/x"
        )

    def test_prune_backups_keep_all_bool_validation(self):
        with mock.patch.object(self.module.pvesh, "get", return_value=[]), \
                mock.patch.object(self.module.pvesh, "create") as create:
            code, result = run_module(self.module, {
                "name": "dir1",
                "type": "dir",
                "path": "/mydir",
                "content": ["images", "iso", "backup"],
                "prune_backups": [{"option": "keep-all", "value": True}],
            })

        self.assertEqual(code, 0, result)
        self.assertTrue(result["changed"])
        self.assertEqual(create.call_args.kwargs["prune-backups"], "keep-all=1")

        with mock.patch.object(self.module.pvesh, "get", return_value=[]), \
                mock.patch.object(self.module.pvesh, "create") as create:
            code, result = run_module(self.module, {
                "name": "dir1",
                "type": "dir",
                "path": "/mydir",
                "content": ["backup"],
                "prune_backups": [{"option": "keep-all", "value": 1}],
            })

        self.assertEqual(code, 1)
        self.assertIn("must be a boolean", result["msg"])
        create.assert_not_called()

    def test_prune_backups_idempotence_across_pve_formats(self):
        params = {
            "name": "local",
            "type": "dir",
            "path": "/var/lib/vz",
            "content": ["backup"],
            "prune_backups": [
                {"option": "keep-daily", "value": 7},
                {"option": "keep-last", "value": 3},
            ],
        }
        pve_values = (
            {"keep-daily": "7", "keep-last": "3"},
            {"keep-last": 3, "keep-daily": 7},
            '{"keep-daily":"7","keep-last":"3"}',
            '{"keep-last":3,"keep-daily":7}',
            'keep-daily=7,keep-last=3',
            'keep-last=3,keep-daily=7',
        )
        for pve_value in pve_values:
            with self.subTest(pve_value=pve_value):
                existing = {
                    "storage": "local", "type": "dir", "content": "backup",
                    "path": "/var/lib/vz", "disable": 0, "prune-backups": pve_value,
                }
                code, result, set_mock, create = self._run_existing(existing, params)
                self.assertEqual(code, 0, result)
                self.assertFalse(result["changed"])
                set_mock.assert_not_called()
                create.assert_not_called()

    def test_prune_backups_keep_all_idempotence(self):
        base = {
            "name": "local", "type": "dir", "path": "/var/lib/vz", "content": ["backup"],
        }
        cases = (
            (True, {"keep-all": "1"}),
            (True, {"keep-all": 1}),
            (True, {"keep-all": True}),
            (True, '{"keep-all":"1"}'),
            (True, 'keep-all=1'),
        )
        for value, pve_value in cases:
            with self.subTest(value=value, pve_value=pve_value):
                existing = {
                    "storage": "local", "type": "dir", "content": "backup",
                    "path": "/var/lib/vz", "disable": 0, "prune-backups": pve_value,
                }
                params = dict(base, prune_backups=[{"option": "keep-all", "value": value}])
                code, result, set_mock, _ = self._run_existing(existing, params)
                self.assertEqual(code, 0, result)
                self.assertFalse(result["changed"])
                set_mock.assert_not_called()

    def test_prune_backups_detects_changes_and_missing_lookup(self):
        params = {
            "name": "local", "type": "dir", "path": "/var/lib/vz", "content": ["backup"],
            "prune_backups": [{"option": "keep-daily", "value": 7}],
        }
        base = {"storage": "local", "type": "dir", "content": "backup", "path": "/var/lib/vz", "disable": 0}
        for pve_extra in ({"prune-backups": {"keep-daily": "5"}}, {"prune-backups": '{"keep-all":"1"}'}, {}):
            with self.subTest(pve_extra=pve_extra):
                code, result, set_mock, _ = self._run_existing(dict(base, **pve_extra), params)
                self.assertEqual(code, 0, result)
                self.assertTrue(result["changed"])
                self.assertEqual(result["updated_fields"], ["prune-backups"])
                set_mock.assert_called_once_with("storage/local", **{"prune-backups": "keep-daily=7"})

        code, result, set_mock, _ = self._run_existing(
            dict(base, **{"prune-backups": {"keep-daily": "5"}}), params, check_mode=True
        )
        self.assertEqual(code, 0, result)
        self.assertTrue(result["changed"])
        self.assertEqual(result["expected_changes"], ["prune-backups"])
        set_mock.assert_not_called()

    def test_prune_backups_validation_edges(self):
        base = {"name": "local", "type": "dir", "path": "/var/lib/vz"}
        cases = (
            ({"content": ["backup"], "prune_backups": [
                {"option": "keep-last", "value": 3}, {"option": "keep-last", "value": 5}]},
             "duplicate entries"),
            ({"content": ["backup"], "prune_backups": [
                {"option": "keep-all", "value": True}, {"option": "keep-last", "value": 3}]},
             "mutually exclusive"),
            ({"content": ["iso"], "prune_backups": [{"option": "keep-last", "value": 3}]},
             "no 'backup' in 'content'"),
            ({"content": ["backup"], "prune_backups": [{"option": "keep-last", "value": "7"}]},
             "must be integers"),
        )
        for extra, expected_msg in cases:
            with self.subTest(extra=extra):
                with mock.patch.object(self.module.pvesh, "get", return_value=[]), \
                        mock.patch.object(self.module.pvesh, "create") as create:
                    code, result = run_module(self.module, dict(base, **extra))
                self.assertEqual(code, 1)
                self.assertIn(expected_msg, result["msg"])
                create.assert_not_called()

    def test_prune_backups_rejects_keep_all_false_and_all_zero_retention(self):
        invalid_prunes = (
            [{"option": "keep-all", "value": False}],
            [{"option": "keep-last", "value": 0}],
            [{"option": "keep-hourly", "value": 0}, {"option": "keep-daily", "value": 0}],
            [{"option": "keep-last", "value": -1}],
        )
        base = {"name": "local", "type": "dir", "path": "/var/lib/vz", "content": ["backup"]}
        existing = {"storage": "local", "type": "dir", "content": "backup", "path": "/var/lib/vz", "disable": 0}
        for prune in invalid_prunes:
            with self.subTest(prune=prune, mode="create"), \
                    mock.patch.object(self.module.pvesh, "get", return_value=[]), \
                    mock.patch.object(self.module.pvesh, "create") as create:
                code, result = run_module(self.module, dict(base, prune_backups=prune))
                self.assertEqual(code, 1, result)
                self.assertTrue(result["failed"])
                self.assertIn("keep-all", result["msg"])
                create.assert_not_called()

            with self.subTest(prune=prune, mode="modify"):
                code, result, set_mock, create = self._run_existing(
                    existing, dict(base, prune_backups=prune)
                )
                self.assertEqual(code, 1, result)
                self.assertTrue(result["failed"])
                self.assertIn("keep-all", result["msg"])
                set_mock.assert_not_called()
                create.assert_not_called()

    def test_prune_backups_allows_zero_retention_when_another_is_positive(self):
        with mock.patch.object(self.module.pvesh, "get", return_value=[]), \
                mock.patch.object(self.module.pvesh, "create") as create:
            code, result = run_module(self.module, {
                "name": "local", "type": "dir", "path": "/var/lib/vz", "content": ["backup"],
                "prune_backups": [{"option": "keep-last", "value": 0}, {"option": "keep-daily", "value": 7}],
            })
        self.assertEqual(code, 0, result)
        self.assertEqual(create.call_args.kwargs["prune-backups"], "keep-last=0,keep-daily=7")

    def test_shared_false_rejected_on_forced_shared_types(self):
        cases = (
            ("nfs", ["iso"], {"server": "10.0.0.1", "export": "/data"}),
            ("cifs", ["iso"], {"server": "10.0.0.1", "share": "data"}),
            ("rbd", ["images"], {"pool": "rbd"}),
            ("cephfs", ["iso"], {}),
            ("pbs", ["backup"], {"server": "pbs", "username": "u@pbs", "password": "pw", "datastore": "main"}),
        )
        for stype, content, extra in cases:
            params = {"name": "st1", "type": stype, "content": content, "shared": False, **extra}
            for check_mode in (False, True):
                with self.subTest(stype=stype, check_mode=check_mode), \
                        mock.patch.object(self.module.pvesh, "get", return_value=[]) as get_mock, \
                        mock.patch.object(self.module.pvesh, "set") as set_mock, \
                        mock.patch.object(self.module.pvesh, "create") as create:
                    code, result = run_module(self.module, dict(params, _ansible_check_mode=check_mode))

                self.assertEqual(code, 1, result)
                self.assertTrue(result["failed"])
                self.assertIn("shared", result["msg"])
                get_mock.assert_not_called()
                set_mock.assert_not_called()
                create.assert_not_called()

    def test_content_with_spaces_is_idempotent(self):
        for pve_content in ("images, rootdir", " images , rootdir "):
            with self.subTest(pve_content=pve_content), \
                    mock.patch.object(self.module.pvesh, "get", return_value=[{
                        "storage": "ceph1", "type": "rbd", "content": pve_content,
                        "pool": "rbd", "disable": 0, "shared": 1,
                    }]), \
                    mock.patch.object(self.module.pvesh, "set") as set_mock:
                code, result = run_module(self.module, {
                    "name": "ceph1", "type": "rbd", "pool": "rbd", "content": ["images", "rootdir"],
                })
                self.assertEqual(code, 0, result)
                self.assertFalse(result["changed"])
                set_mock.assert_not_called()

    def test_normalize_list_strips_list_items_and_ignores_empty(self):
        self.assertEqual(
            self.module.ProxmoxStorage.normalize_list(["images ", " rootdir", "", "   ", None]),
            {"images", "rootdir"},
        )

    def test_empty_string_options_clear_via_delete_and_converge_on_second_run(self):
        cases = (
            (
                {"storage": "nfs1", "type": "nfs", "content": "iso",
                 "server": "10.0.0.1", "export": "/data", "options": "rw,hard",
                 "disable": 0, "shared": 1},
                {"name": "nfs1", "type": "nfs", "content": ["iso"],
                 "server": "10.0.0.1", "export": "/data", "options": ""},
                ["options"],
                ("options",),
                {"delete": "options"},
            ),
            (
                {"storage": "cifs1", "type": "cifs", "content": "iso",
                 "server": "10.0.0.1", "share": "data", "options": "rw",
                 "subdir": "/data", "domain": "CORP", "disable": 0, "shared": 1},
                {"name": "cifs1", "type": "cifs", "content": ["iso"],
                 "server": "10.0.0.1", "share": "data", "options": "",
                 "subdir": "", "domain": ""},
                ["options", "subdir", "domain"],
                ("options", "subdir"),
                {"delete": "options,subdir,domain"},
            ),
        )
        for existing, params, expected_fields, reject_empty, expected_set in cases:
            with self.subTest(name=params["name"]):
                stored = dict(existing)
                with mock.patch.object(
                        self.module.pvesh, "get",
                        side_effect=lambda resource: [{k: v for k, v in stored.items() if v != ""}]), \
                        mock.patch.object(
                            self.module.pvesh, "set",
                            side_effect=pve_delete_aware_set(stored, reject_empty=reject_empty)) as set_mock:
                    for run in (1, 2):
                        code, result = run_module(self.module, params)
                        self.assertEqual(code, 0, result)
                        if run == 1:
                            self.assertTrue(result["changed"])
                            self.assertEqual(result["updated_fields"], expected_fields)
                            set_mock.assert_called_once_with("storage/{}".format(params["name"]), **expected_set)
                        else:
                            self.assertFalse(result["changed"])
                            set_mock.assert_called_once()

    def test_empty_string_update_and_delete_combined(self):
        existing = {
            "storage": "nfs1", "type": "nfs", "content": "iso",
            "server": "10.0.0.1", "export": "/data", "options": "rw,hard",
            "disable": 0, "shared": 1,
        }
        stored = dict(existing)
        with mock.patch.object(self.module.pvesh, "get", return_value=[existing]), \
                mock.patch.object(
                    self.module.pvesh, "set",
                    side_effect=pve_delete_aware_set(stored, reject_empty=("options",))) as set_mock:
            code, result = run_module(self.module, {
                "name": "nfs1", "type": "nfs", "content": ["iso"],
                "server": "10.0.0.2", "export": "/data", "options": "",
            })

        self.assertEqual(code, 0, result)
        self.assertTrue(result["changed"])
        self.assertEqual(result["updated_fields"], ["server", "options"])
        set_mock.assert_called_once_with("storage/nfs1", server="10.0.0.2", delete="options")
        self.assertNotIn("options", stored)

    def test_empty_string_absent_from_lookup_does_not_set_or_delete(self):
        existing = {
            "storage": "nfs1", "type": "nfs", "content": "iso",
            "server": "10.0.0.1", "export": "/data", "disable": 0, "shared": 1,
        }
        code, result, set_mock, _ = self._run_existing(existing, {
            "name": "nfs1", "type": "nfs", "content": ["iso"],
            "server": "10.0.0.1", "export": "/data", "options": "",
        })
        self.assertEqual(code, 0, result)
        self.assertFalse(result["changed"])
        set_mock.assert_not_called()

    def test_empty_string_delete_in_check_mode_skips_set(self):
        existing = {
            "storage": "nfs1", "type": "nfs", "content": "iso",
            "server": "10.0.0.1", "export": "/data", "options": "rw,hard",
            "disable": 0, "shared": 1,
        }
        code, result, set_mock, _ = self._run_existing(existing, {
            "name": "nfs1", "type": "nfs", "content": ["iso"],
            "server": "10.0.0.1", "export": "/data", "options": "",
        }, check_mode=True)
        self.assertEqual(code, 0, result)
        self.assertTrue(result["changed"])
        self.assertEqual(result["expected_changes"], ["options"])
        set_mock.assert_not_called()

    def test_create_omits_empty_string_options(self):
        for params, absent_keys in (
            ({"name": "nfs1", "type": "nfs", "content": ["iso"], "server": "10.0.0.1",
              "export": "/data", "options": ""}, ("options",)),
            ({"name": "cifs1", "type": "cifs", "content": ["iso"], "server": "10.0.0.1",
              "share": "data", "options": "", "subdir": "", "domain": ""}, ("options", "subdir", "domain")),
        ):
            with self.subTest(name=params["name"]), \
                    mock.patch.object(self.module.pvesh, "get", return_value=[]), \
                    mock.patch.object(self.module.pvesh, "create") as create:
                code, result = run_module(self.module, params)

            self.assertEqual(code, 0, result)
            self.assertTrue(result["changed"])
            create.assert_called_once()
            for key in absent_keys:
                self.assertNotIn(key, create.call_args.kwargs)

    def test_delete_option_api_error_fails_json(self):
        existing = {
            "storage": "nfs1", "type": "nfs", "content": "iso",
            "server": "10.0.0.1", "export": "/data", "options": "rw,hard",
            "disable": 0, "shared": 1,
        }
        with mock.patch.object(self.module.pvesh, "get", return_value=[existing]), \
                mock.patch.object(
                    self.module.pvesh, "set",
                    side_effect=shell_error(500, "delete options boom")) as set_mock:
            code, result = run_module(self.module, {
                "name": "nfs1", "type": "nfs", "content": ["iso"],
                "server": "10.0.0.1", "export": "/data", "options": "",
            })

        self.assertEqual(code, 1, result)
        self.assertEqual(result["msg"], "delete options boom")
        set_mock.assert_called_once_with("storage/nfs1", delete="options")

    def test_write_errors_fail_json(self):
        existing = {"storage": "local", "type": "dir", "content": "images", "path": "/old", "disable": 0}
        with mock.patch.object(self.module.pvesh, "get", return_value=[existing]), \
                mock.patch.object(self.module.pvesh, "set", side_effect=shell_error(500, "set boom")):
            code, result = run_module(self.module, {
                "name": "local", "type": "dir", "content": ["images"], "path": "/new",
            })
        self.assertEqual(code, 1, result)
        self.assertTrue(result["failed"])
        self.assertEqual(result["msg"], "set boom")

        with mock.patch.object(self.module.pvesh, "get", return_value=[existing]), \
                mock.patch.object(self.module.pvesh, "delete", side_effect=shell_error(500, "delete boom")):
            code, result = run_module(self.module, {
                "name": "local", "type": "dir", "state": "absent",
            })
        self.assertEqual(code, 1, result)
        self.assertTrue(result["failed"])
        self.assertEqual(result["msg"], "delete boom")

    def test_pbs_secrets_are_ignored_on_update(self):
        existing = {
            "storage": "pbs1", "type": "pbs", "content": "backup", "server": "pbs",
            "username": "u@pbs", "datastore": "main", "disable": 0,
            "fingerprint": "AA:" * 31 + "AA",
        }
        params = {
            "name": "pbs1", "type": "pbs", "content": ["backup"], "server": "pbs",
            "username": "u@pbs", "datastore": "main", "password": "s3cret",
            "encryption_key": "autogen", "fingerprint": "aa:" * 31 + "aa",
        }
        pve_secret_cases = (
            {},
            {"encryption-key": "AA:" * 31 + "AA"},
            {"encryption-key": 1},
            {"encryption-key": "1"},
            {"password": "old-pw", "encryption-key": 1},
        )
        for pve_extra in pve_secret_cases:
            for desired_key in ("autogen", '{"kdf":{"algo":"scrypt"}}'):
                with self.subTest(pve_extra=pve_extra, desired_key=desired_key):
                    code, result, set_mock, _ = self._run_existing(
                        dict(existing, **pve_extra), dict(params, encryption_key=desired_key)
                    )
                    self.assertEqual(code, 0, result)
                    self.assertFalse(result["changed"])
                    self.assertNotIn("s3cret", json.dumps(result))
                    set_mock.assert_not_called()

    def test_pbs_secrets_sent_on_create_without_leaking(self):
        captured = []
        real_ansible_module = self.module.AnsibleModule

        def capture_module(*args, **kwargs):
            instance = real_ansible_module(*args, **kwargs)
            captured.append(instance)
            return instance

        spec_key = {"kdf": {"algo": "scrypt", "options": {}}}
        with mock.patch.object(self.module.pvesh, "get", return_value=[]), \
                mock.patch.object(self.module.pvesh, "create") as create, \
                mock.patch.object(self.module, "AnsibleModule", side_effect=capture_module):
            code, result = run_module(self.module, {
                "name": "pbs1", "type": "pbs", "content": ["backup"], "server": "pbs",
                "username": "u@pbs", "datastore": "main", "password": "s3cret",
                "encryption_key": spec_key,
            })

        self.assertEqual(code, 0, result)
        self.assertNotIn("s3cret", json.dumps(result))
        self.assertNotIn("scrypt", json.dumps(result))
        if mask_secrets is not None:
            # ansible-core >= 2.22: Display.display() applies mask_secrets() and
            # callbacks receive mask_object() after _ansible_new_secrets is consumed.
            self.assertNotIn("s3cret", mask_secrets(json.dumps(result)))
            self.assertNotIn("scrypt", mask_secrets(json.dumps(result)))
            self.assertNotIn("s3cret", json.dumps(mask_object(result)))
            self.assertNotIn("scrypt", json.dumps(mask_object(result)))
        self.assertEqual(create.call_args.kwargs["password"], "s3cret")
        self.assertEqual(create.call_args.kwargs["encryption-key"], json.dumps(spec_key))

        ansible_module = captured[0]
        for option in ("password", "encryption_key"):
            self.assertIs(ansible_module.argument_spec[option]["no_log"], True)
        scrubbed = json.dumps({"password": "s3cret", "encryption_key": json.dumps(spec_key)})
        for secret in ansible_module.no_log_values:
            scrubbed = scrubbed.replace(secret, "********")
        self.assertNotIn("s3cret", scrubbed)
        self.assertNotIn("scrypt", scrubbed)

    def test_create_storage_in_check_mode_skips_create(self):
        with mock.patch.object(self.module.pvesh, "get", return_value=[]), \
                mock.patch.object(self.module.pvesh, "create") as create:
            code, result = run_module(self.module, {
                "name": "zfs1",
                "type": "zfspool",
                "pool": "rpool/data",
                "content": ["images"],
                "_ansible_check_mode": True,
            })

        self.assertEqual(code, 0, result)
        self.assertTrue(result["changed"])
        create.assert_not_called()

    def test_nodes_and_monhost_normalization(self):
        base = {
            "storage": "ceph1", "type": "rbd", "content": "images,rootdir",
            "pool": "rbd", "disable": 0,
        }
        params = {
            "name": "ceph1", "type": "rbd", "content": ["images", "rootdir"], "pool": "rbd",
        }
        unchanged_cases = (
            ({"nodes": "pve1,pve2", "monhost": "10.0.0.1,10.0.0.2"},
             {"nodes": ["pve2", "pve1"], "monhost": ["10.0.0.2", "10.0.0.1"]}),
            ({"nodes": "pve1,,pve2,", "monhost": ""},
             {"nodes": ["pve1", "pve2", ""], "monhost": []}),
            ({"nodes": "pve1;pve2", "monhost": "10.0.0.1;10.0.0.2"},
             {"nodes": ["pve2", "pve1"], "monhost": ["10.0.0.2", "10.0.0.1"]}),
            ({"nodes": " ; pve1 , ; pve2 ; ", "monhost": " , 10.0.0.1; ; 10.0.0.2, "},
             {"nodes": ["pve2", "pve1"], "monhost": ["10.0.0.1", "10.0.0.2"]}),
            ({"nodes": "", "monhost": None},
             {"nodes": [], "monhost": []}),
            ({},
             {"nodes": [], "monhost": []}),
        )
        for pve_extra, desired in unchanged_cases:
            with self.subTest(pve_extra=pve_extra, desired=desired):
                code, result, set_mock, _ = self._run_existing(dict(base, **pve_extra), dict(params, **desired))
                self.assertEqual(code, 0, result)
                self.assertFalse(result["changed"])
                set_mock.assert_not_called()

        code, result, set_mock, _ = self._run_existing(
            dict(base, nodes="pve1,pve2", monhost="10.0.0.1"),
            dict(params, nodes=[], monhost=[]),
        )
        self.assertEqual(code, 0, result)
        self.assertTrue(result["changed"])
        self.assertEqual(result["updated_fields"], ["nodes", "monhost"])
        set_mock.assert_called_once_with("storage/ceph1", nodes="", monhost="")

        code, result, set_mock, _ = self._run_existing(base, dict(params, nodes=["pve1"]))
        self.assertEqual(code, 0, result)
        self.assertTrue(result["changed"])
        set_mock.assert_called_once_with("storage/ceph1", nodes="pve1")

    def test_omitted_boolean_options_default_to_zero(self):
        cases = (
            ("rbd", "krbd", {"pool": "rbd"}),
            ("zfspool", "sparse", {"pool": "rpool/data"}),
            ("lvm", "snapshot_as_volume_chain", {"vgname": "vg1"}),
            ("dir", "is_mountpoint", {"path": "/mnt/data"}),
            ("dir", "create_subdirs", {"path": "/mnt/data"}),
            ("dir", "shared", {"path": "/mnt/data"}),
        )
        for stype, option, extra in cases:
            for pve_value in (None, "0", 0, False):
                with self.subTest(option=option, pve_value=pve_value):
                    existing = {"storage": "st1", "type": stype, "content": "images", **extra}
                    if pve_value is not None:
                        api_key = {"snapshot_as_volume_chain": "snapshot-as-volume-chain",
                                   "create_subdirs": "create-subdirs"}.get(option, option)
                        existing[api_key] = pve_value
                    code, result, set_mock, _ = self._run_existing(
                        existing, dict({"name": "st1", "type": stype, "content": ["images"], **extra}, **{option: False})
                    )
                    self.assertEqual(code, 0, result)
                    self.assertFalse(result["changed"])
                    set_mock.assert_not_called()

    def test_boolean_true_and_disabled_changes_are_detected(self):
        existing = {"storage": "ceph1", "type": "rbd", "content": "images", "pool": "rbd", "krbd": 1}
        params = {"name": "ceph1", "type": "rbd", "content": ["images"], "pool": "rbd"}

        code, result, set_mock, _ = self._run_existing(existing, dict(params, krbd=False))
        self.assertEqual(code, 0, result)
        self.assertTrue(result["changed"])
        set_mock.assert_called_once_with("storage/ceph1", krbd=0)

        del existing["krbd"]
        code, result, set_mock, _ = self._run_existing(existing, dict(params, krbd=True))
        self.assertEqual(code, 0, result)
        self.assertTrue(result["changed"])
        set_mock.assert_called_once_with("storage/ceph1", krbd=1)

    def test_non_boolean_option_missing_from_lookup_still_changes(self):
        existing = {"storage": "local", "type": "dir", "content": "backup", "path": "/var/lib/vz"}
        code, result, set_mock, _ = self._run_existing(existing, {
            "name": "local", "type": "dir", "content": ["backup"], "path": "/var/lib/vz", "maxfiles": 0,
        })
        self.assertEqual(code, 0, result)
        self.assertTrue(result["changed"])
        self.assertEqual(result["updated_fields"], ["maxfiles"])
        set_mock.assert_called_once_with("storage/local", maxfiles=0)

    def test_fingerprint_comparison_is_case_insensitive(self):
        fp_lower = "aa:" * 31 + "aa"
        fp_upper = fp_lower.upper()
        base = {
            "storage": "pbs1", "type": "pbs", "content": "backup", "server": "pbs",
            "username": "u@pbs", "datastore": "main", "disable": 0,
        }
        params = {
            "name": "pbs1", "type": "pbs", "content": ["backup"], "server": "pbs",
            "username": "u@pbs", "password": "pw", "datastore": "main",
        }
        for pve_fp, desired_fp in ((fp_upper, fp_lower), (fp_lower, fp_upper)):
            with self.subTest(pve_fp=pve_fp[:5], desired_fp=desired_fp[:5]):
                code, result, set_mock, _ = self._run_existing(
                    dict(base, fingerprint=pve_fp), dict(params, fingerprint=desired_fp)
                )
                self.assertEqual(code, 0, result)
                self.assertFalse(result["changed"])
                set_mock.assert_not_called()

        new_fp_lower = "bb:" * 31 + "bb"
        for pve_extra in ({"fingerprint": fp_upper}, {}):
            with self.subTest(pve_extra=bool(pve_extra)):
                code, result, set_mock, _ = self._run_existing(
                    dict(base, **pve_extra), dict(params, fingerprint=new_fp_lower)
                )
                self.assertEqual(code, 0, result)
                self.assertTrue(result["changed"])
                set_mock.assert_called_once_with("storage/pbs1", fingerprint=new_fp_lower)

    def test_absent_minimal_name_and_type(self):
        for stype in ("nfs", "dir", "zfspool", "pbs", "cifs"):
            existing = {"storage": "st1", "type": stype}
            params = {"name": "st1", "type": stype, "state": "absent"}
            for check_mode in (False, True):
                with self.subTest(stype=stype, check_mode=check_mode), \
                        mock.patch.object(self.module.pvesh, "get", return_value=[existing]), \
                        mock.patch.object(self.module.pvesh, "delete") as delete:
                    pve_params = dict(params, _ansible_check_mode=check_mode)
                    code, result = run_module(self.module, pve_params)
                    self.assertEqual(code, 0, result)
                    self.assertTrue(result["changed"])
                    if check_mode:
                        delete.assert_not_called()
                    else:
                        delete.assert_called_once_with("storage/st1")

            with self.subTest(stype=stype, missing=True), \
                    mock.patch.object(self.module.pvesh, "get", return_value=[]), \
                    mock.patch.object(self.module.pvesh, "delete") as delete:
                code, result = run_module(self.module, params)
                self.assertEqual(code, 0, result)
                self.assertFalse(result["changed"])
                delete.assert_not_called()

    def test_present_required_validations_enforced_per_type(self):
        cases = (
            ({"name": "s", "type": "dir", "path": "/x"}, "content"),
            ({"name": "s", "type": "dir", "content": ["iso"]}, "path"),
            ({"name": "s", "type": "btrfs", "content": ["iso"]}, "path"),
            ({"name": "s", "type": "nfs", "content": ["iso"], "export": "/x"}, "server"),
            ({"name": "s", "type": "nfs", "content": ["iso"], "server": "h"}, "export"),
            ({"name": "s", "type": "rbd", "content": ["images"]}, "pool"),
            ({"name": "s", "type": "zfspool", "content": ["images"]}, "pool"),
            ({"name": "s", "type": "lvm", "content": ["images"]}, "vgname"),
            ({"name": "s", "type": "lvmthin", "content": ["images"], "vgname": "vg"}, "thinpool"),
            ({"name": "s", "type": "cephfs"}, "content"),
            ({"name": "s", "type": "pbs", "content": ["backup"], "server": "h",
              "username": "u@pbs", "password": "pw"}, "datastore"),
            ({"name": "s", "type": "cifs", "content": ["iso"], "server": "h"}, "share"),
        )
        for params, missing in cases:
            with self.subTest(params=params), \
                    mock.patch.object(self.module.pvesh, "get") as get_mock:
                code, result = run_module(self.module, params)
                self.assertEqual(code, 1)
                self.assertIn(missing, result["msg"])
                get_mock.assert_not_called()

    def test_present_type_specific_validations_still_enforced(self):
        cases = (
            ({"name": "s", "type": "pbs", "content": ["iso"], "server": "h",
              "username": "u@pbs", "password": "pw", "datastore": "main"},
             "only supports the 'backup'"),
            ({"name": "s", "type": "pbs", "content": ["backup"], "server": "h",
              "username": "u@pbs", "password": "pw", "datastore": "main", "encryption_key": "not-json"},
             "encryption_key needs to be valid JSON"),
            ({"name": "s", "type": "dir", "path": "/x", "content": ["iso"], "krbd": True},
             "krbd is only allowed"),
            ({"name": "s", "type": "dir", "path": "/x", "content": ["iso"], "snapshot_as_volume_chain": True},
             "snapshot_as_volume_chain is only allowed"),
            ({"name": "s", "type": "dir", "path": "/x", "content": ["iso"], "maxfiles": 3},
             "'maxfiles' parameter is not allowed"),
            ({"name": "s", "type": "dir", "path": "/x", "content": ["iso"], "fingerprint": "bad"},
             "fingerprint must be of the format"),
            ({"name": "s", "type": "pbs", "content": ["backup"], "server": "h",
              "username": "u@pbs", "password": "pw", "datastore": "main", "master_pubkey": "key"},
             "master_pubkey"),
        )
        for params, expected_msg in cases:
            with self.subTest(params=params), \
                    mock.patch.object(self.module.pvesh, "get", return_value=[]) as get_mock, \
                    mock.patch.object(self.module.pvesh, "create") as create:
                code, result = run_module(self.module, params)
                self.assertEqual(code, 1)
                self.assertIn(expected_msg, result["msg"])
                self.assertNotIn("pw", json.dumps({k: v for k, v in result.items() if k != "invocation"}))
                create.assert_not_called()
                if "fingerprint" not in expected_msg and "master_pubkey" not in expected_msg \
                        and "maxfiles" not in expected_msg:
                    get_mock.assert_not_called()

    def test_present_empty_content_list_maps_to_none(self):
        with mock.patch.object(self.module.pvesh, "get", return_value=[]), \
                mock.patch.object(self.module.pvesh, "create") as create:
            code, result = run_module(self.module, {
                "name": "d1", "type": "dir", "path": "/x", "content": [],
            })
        self.assertEqual(code, 0, result)
        self.assertTrue(result["changed"])
        self.assertEqual(create.call_args.kwargs["content"], "none")


class ProxmoxUserTest(unittest.TestCase):
    def setUp(self):
        self.module = _load_module("proxmox_user")

    def test_existing_user_with_null_or_missing_groups_is_idempotent(self):
        for existing in (
                {"userid": "root@pam", "enable": 1, "expire": 0, "groups": None, "email": "old@x"},
                {"userid": "root@pam", "enable": 1, "expire": 0, "email": "old@x"}):
            with self.subTest(existing=existing):
                with mock.patch.object(self.module.pvesh, "get", return_value=existing), \
                        mock.patch.object(self.module.pvesh, "set") as set_mock:
                    code, result = run_module(self.module, {
                        "name": "root@pam",
                        "email": "old@x",
                        "groups": [],
                    })

                self.assertEqual(code, 0, result)
                self.assertFalse(result["changed"])
                set_mock.assert_not_called()

    def test_existing_user_with_null_groups_can_update_other_fields(self):
        existing = {"userid": "root@pam", "enable": 1, "expire": 0, "groups": None, "email": "old@x"}
        with mock.patch.object(
                self.module.pvesh, "get",
                side_effect=lambda resource: existing if resource == "access/users/root@pam" else []), \
                mock.patch.object(self.module.pvesh, "set") as set_mock:
            code, result = run_module(self.module, {
                "name": "root@pam",
                "email": "new@x",
                "groups": [],
            })

        self.assertEqual(code, 0, result)
        self.assertTrue(result["changed"])
        self.assertEqual(result["updated_fields"], ["email"])
        set_mock.assert_called_once()
        self.assertEqual(set_mock.call_args.kwargs["groups"], "")

    def test_existing_user_with_string_enable_expire_is_idempotent(self):
        existing = {"userid": "a@pve", "enable": "1", "expire": "0", "groups": []}
        with mock.patch.object(self.module.pvesh, "get", return_value=existing), \
                mock.patch.object(self.module.pvesh, "set") as set_mock:
            code, result = run_module(self.module, {"name": "a@pve"})

        self.assertEqual(code, 0, result)
        self.assertFalse(result["changed"])
        set_mock.assert_not_called()

    def test_existing_user_enable_expire_normalizes_bool_int_and_none(self):
        for existing in (
                {"userid": "a@pve", "enable": True, "expire": None, "groups": []},
                {"userid": "a@pve", "enable": 1, "expire": "0", "groups": []}):
            with self.subTest(existing=existing):
                with mock.patch.object(self.module.pvesh, "get", return_value=existing), \
                        mock.patch.object(self.module.pvesh, "set") as set_mock:
                    code, result = run_module(self.module, {"name": "a@pve"})

                self.assertEqual(code, 0, result)
                self.assertFalse(result["changed"])
                set_mock.assert_not_called()

    def test_existing_user_string_enable_change_is_detected(self):
        existing = {"userid": "a@pve", "enable": "1", "expire": "0", "groups": []}
        with mock.patch.object(self.module.pvesh, "get", return_value=existing), \
                mock.patch.object(self.module.pvesh, "set") as set_mock:
            code, result = run_module(self.module, {"name": "a@pve", "enable": False})

        self.assertEqual(code, 0, result)
        self.assertTrue(result["changed"])
        self.assertEqual(result["updated_fields"], ["enable"])
        set_mock.assert_called_once()

    def test_create_user_forwards_password_without_leaking(self):
        password = "FAKE-USER-PW-7f3a9c1e5b2d4086"
        created = {"userid": "ops@pve", "enable": 1, "expire": 0, "groups": [], "email": ""}
        with mock.patch.object(self.module.pvesh, "get", side_effect=[None, created]), \
                mock.patch.object(self.module.pvesh, "create") as create_mock, \
                mock.patch.object(self.module.pvesh, "set") as set_mock:
            code, result = run_module(self.module, {"name": "ops@pve", "password": password})

        self.assertEqual(code, 0, result)
        self.assertTrue(result["changed"])
        self.assertEqual(result["password"], "NOT_LOGGING_PASSWORD")
        self.assertNotIn(password, json.dumps(result))
        create_mock.assert_called_once_with(
            "access/users", userid="ops@pve", enable=1, expire=0, password=password
        )
        set_mock.assert_not_called()

    def test_empty_comment_and_names_idempotent_when_omitted(self):
        existing = {"userid": "ops@pve", "enable": 1, "expire": 0, "groups": [], "email": ""}
        params = {"name": "ops@pve", "comment": "", "firstname": "", "lastname": ""}
        with mock.patch.object(self.module.pvesh, "get", return_value=existing), \
                mock.patch.object(self.module.pvesh, "set") as set_mock:
            code, result = run_module(self.module, params)

        self.assertEqual(code, 0, result)
        self.assertFalse(result["changed"])
        set_mock.assert_not_called()

    def test_clearing_comment_and_names_is_idempotent_on_second_run(self):
        record = {
            "userid": "ops@pve", "enable": 1, "expire": 0, "groups": [], "email": "",
            "comment": "old", "firstname": "Jane", "lastname": "Doe",
        }

        def fake_set(resource, **kwargs):
            self.assertEqual(resource, "access/users/ops@pve")
            for key, value in kwargs.items():
                if key in ("comment", "firstname", "lastname") and value == "":
                    record.pop(key, None)
                else:
                    record[key] = value

        params = {"name": "ops@pve", "comment": "", "firstname": "", "lastname": ""}
        with mock.patch.object(self.module.pvesh, "get", side_effect=lambda resource: dict(record)), \
                mock.patch.object(self.module.pvesh, "set", side_effect=fake_set) as set_mock:
            code, first = run_module(self.module, dict(params, _ansible_check_mode=True))
            self.assertEqual(code, 0, first)
            self.assertTrue(first["changed"])
            self.assertEqual(first["expected_changes"], ["comment", "firstname", "lastname"])
            set_mock.assert_not_called()

            code, first = run_module(self.module, params)
            self.assertEqual(code, 0, first)
            self.assertTrue(first["changed"])
            self.assertEqual(first["updated_fields"], ["comment", "firstname", "lastname"])
            set_mock.assert_called_once_with(
                "access/users/ops@pve", enable=1, expire=0, comment="", firstname="", lastname=""
            )

            code, second = run_module(self.module, params)
            self.assertEqual(code, 0, second)
            self.assertFalse(second["changed"])
            set_mock.assert_called_once()

    def test_groups_csv_with_spaces_trimmed_and_idempotent(self):
        groups = [{"groupid": "Admins"}, {"groupid": "APIUsers"}]
        existing = {"userid": "ops@pve", "enable": 1, "expire": 0, "groups": ["Admins", "APIUsers"], "email": ""}
        params = {"name": "ops@pve", "groups": "Admins, APIUsers, "}

        with mock.patch.object(
                self.module.pvesh, "get",
                side_effect=lambda resource: existing if resource.startswith("access/users/") else groups), \
                mock.patch.object(self.module.pvesh, "set") as set_mock:
            code, result = run_module(self.module, params)

        self.assertEqual(code, 0, result)
        self.assertFalse(result["changed"])
        set_mock.assert_not_called()

        with mock.patch.object(
                self.module.pvesh, "get",
                side_effect=lambda resource: (
                    groups if resource == "access/groups"
                    else existing if create_mock.called else None
                )), \
                mock.patch.object(self.module.pvesh, "create") as create_mock:
            code, result = run_module(self.module, params)

        self.assertEqual(code, 0, result)
        self.assertTrue(result["changed"])
        create_mock.assert_called_once_with(
            "access/users", userid="ops@pve", enable=1, expire=0, groups="Admins,APIUsers"
        )

    def test_missing_group_fails_without_create_or_set(self):
        groups = [{"groupid": "Admins"}]
        existing = {"userid": "ops@pve", "enable": 1, "expire": 0, "groups": ["Admins"], "email": "old@x"}
        for operation in ("create", "update"):
            with self.subTest(operation=operation):
                with mock.patch.object(
                        self.module.pvesh, "get",
                        side_effect=lambda resource: (
                            groups if resource == "access/groups"
                            else None if operation == "create" else existing
                        )), \
                        mock.patch.object(self.module.pvesh, "create") as create_mock, \
                        mock.patch.object(self.module.pvesh, "set") as set_mock:
                    code, result = run_module(self.module, {
                        "name": "ops@pve", "email": "new@x", "groups": ["Admins", "Missing"],
                    })

                self.assertEqual(code, 1, result)
                self.assertTrue(result["failed"])
                self.assertEqual(result["msg"], "One or more specified groups do not exist.")
                create_mock.assert_not_called()
                set_mock.assert_not_called()

    def test_absent_existing_missing_check_mode_and_delete_error(self):
        existing = {"userid": "ops@pve", "enable": 1, "expire": 0, "groups": [], "email": ""}
        params = {"name": "ops@pve", "state": "absent"}
        with mock.patch.object(
                self.module.pvesh, "get",
                side_effect=lambda resource: None if delete_mock.called else existing), \
                mock.patch.object(self.module.pvesh, "delete") as delete_mock:
            code, result = run_module(self.module, dict(params, _ansible_check_mode=True))
            self.assertEqual(code, 0, result)
            self.assertTrue(result["changed"])
            delete_mock.assert_not_called()

            code, result = run_module(self.module, params)
            self.assertEqual(code, 0, result)
            self.assertTrue(result["changed"])
            self.assertNotIn("user", result)
            delete_mock.assert_called_once_with("access/users/ops@pve")

        with mock.patch.object(self.module.pvesh, "get", return_value=None), \
                mock.patch.object(self.module.pvesh, "delete") as delete_mock:
            code, result = run_module(self.module, params)
        self.assertEqual(code, 0, result)
        self.assertFalse(result["changed"])
        delete_mock.assert_not_called()

        with mock.patch.object(self.module.pvesh, "get", return_value=existing), \
                mock.patch.object(
                    self.module.pvesh, "delete",
                    side_effect=shell_error(500, "delete denied")) as delete_mock:
            code, result = run_module(self.module, params)
        self.assertEqual(code, 1, result)
        self.assertTrue(result["failed"])
        self.assertEqual(result["msg"], "delete denied")
        delete_mock.assert_called_once_with("access/users/ops@pve")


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

    def test_empty_subject_lists_fail_json_without_pvesh_call(self):
        for state in ("present", "absent"):
            with self.subTest(state=state):
                with mock.patch.object(self.module.pvesh, "get") as get_mock, \
                        mock.patch.object(self.module.pvesh, "set") as set_mock:
                    code, result = run_module(self.module, {
                        "path": "/",
                        "roles": ["Administrator"],
                        "groups": [],
                        "users": [],
                        "tokens": [],
                        "state": state,
                    })

                self.assertEqual(code, 1)
                self.assertTrue(result["failed"])
                self.assertIn("at least one entry", result["msg"])
                get_mock.assert_not_called()
                set_mock.assert_not_called()

    def test_single_subject_category_omits_other_empty_parameters(self):
        cases = (
            ({"groups": ["Admins"], "users": [], "tokens": []}, {"groups": "Admins"}),
            ({"users": ["pveapi@pve"], "groups": [], "tokens": []}, {"users": "pveapi@pve"}),
            ({"tokens": ["pveapi@pve!terraform"], "groups": [], "users": []},
             {"tokens": "pveapi@pve!terraform"}),
        )
        for subjects, expected in cases:
            with self.subTest(subjects=subjects):
                with mock.patch.object(self.module.pvesh, "get", return_value=[]), \
                        mock.patch.object(self.module.pvesh, "set") as set_mock:
                    code, result = run_module(self.module, {
                        "path": "/",
                        "roles": ["Administrator"],
                        **subjects,
                    })

                self.assertEqual(code, 0, result)
                self.assertTrue(result["changed"])
                set_mock.assert_called_once_with(
                    "access/acl",
                    delete=0,
                    path="/",
                    roles="Administrator",
                    **expected,
                )

    def test_empty_roles_fail_json_without_pvesh_call(self):
        for state in ("present", "absent"):
            for check_mode in (False, True):
                with self.subTest(state=state, check_mode=check_mode), \
                        mock.patch.object(self.module.pvesh, "get") as get_mock, \
                        mock.patch.object(self.module.pvesh, "set") as set_mock:
                    code, result = run_module(self.module, {
                        "path": "/vms",
                        "roles": [],
                        "users": ["pveapi@pve"],
                        "state": state,
                        "_ansible_check_mode": check_mode,
                    })

                self.assertEqual(code, 1)
                self.assertTrue(result["failed"])
                self.assertIn("roles", result["msg"])
                self.assertIn("at least one entry", result["msg"])
                get_mock.assert_not_called()
                set_mock.assert_not_called()

    def test_comma_separated_string_lists_still_accepted(self):
        with mock.patch.object(self.module.pvesh, "get", return_value=[]), \
                mock.patch.object(self.module.pvesh, "set") as set_mock:
            code, result = run_module(self.module, {
                "path": "/vms",
                "roles": "PVEVMAdmin,PVEAuditor",
                "users": "pveapi@pve",
            })

        self.assertEqual(code, 0, result)
        self.assertTrue(result["changed"])
        set_mock.assert_called_once_with(
            "access/acl",
            delete=0,
            path="/vms",
            roles="PVEVMAdmin,PVEAuditor",
            users="pveapi@pve",
        )

    def test_path_normalized_for_present_and_absent(self):
        existing = [{
            "path": "/vms/100",
            "propagate": 1,
            "roleid": "PVEVMAdmin",
            "type": "user",
            "ugid": "pveapi@pve",
        }]
        for raw_path in ("/vms/100/", "vms/100", "/vms//100", "///vms//100//"):
            params = {"path": raw_path, "roles": ["PVEVMAdmin"], "users": ["pveapi@pve"]}
            with self.subTest(path=raw_path, state="present"):
                with mock.patch.object(self.module.pvesh, "get", return_value=[dict(existing[0])]), \
                        mock.patch.object(self.module.pvesh, "set") as set_mock:
                    code, result = run_module(self.module, params)
                self.assertEqual(code, 0, result)
                self.assertFalse(result["changed"])
                set_mock.assert_not_called()

            for check_mode in (True, False):
                with self.subTest(path=raw_path, state="absent", check_mode=check_mode):
                    with mock.patch.object(self.module.pvesh, "get", return_value=[dict(existing[0])]), \
                            mock.patch.object(self.module.pvesh, "set") as set_mock:
                        code, result = run_module(self.module, dict(
                            params, state="absent", _ansible_check_mode=check_mode,
                        ))
                    self.assertEqual(code, 0, result)
                    self.assertTrue(result["changed"])
                    if check_mode:
                        set_mock.assert_not_called()
                    else:
                        set_mock.assert_called_once_with(
                            "access/acl",
                            delete=1,
                            path="/vms/100",
                            roles="PVEVMAdmin",
                            users="pveapi@pve",
                        )

        with mock.patch.object(self.module.pvesh, "get", return_value=[]), \
                mock.patch.object(self.module.pvesh, "set") as set_mock:
            code, result = run_module(self.module, {
                "path": "/vms/100/", "roles": ["PVEVMAdmin"], "users": ["pveapi@pve"],
            })
        self.assertEqual(code, 0, result)
        self.assertTrue(result["changed"])
        self.assertEqual(set_mock.call_args.kwargs["path"], "/vms/100")

        with mock.patch.object(self.module.pvesh, "get", return_value=[]), \
                mock.patch.object(self.module.pvesh, "set") as set_mock:
            code, result = run_module(self.module, {
                "path": "///", "roles": ["Administrator"], "groups": ["Admins"],
            })
        self.assertEqual(code, 0, result)
        self.assertEqual(set_mock.call_args.kwargs["path"], "/")

    def test_empty_path_fails_json_without_pvesh_call(self):
        with mock.patch.object(self.module.pvesh, "get") as get_mock, \
                mock.patch.object(self.module.pvesh, "set") as set_mock:
            code, result = run_module(self.module, {
                "path": "",
                "roles": ["PVEVMAdmin"],
                "users": ["pveapi@pve"],
            })

        self.assertEqual(code, 1, result)
        self.assertTrue(result["failed"])
        self.assertIn("path", result["msg"])
        get_mock.assert_not_called()
        set_mock.assert_not_called()

    def test_csv_lists_with_spaces_trimmed_for_present_and_absent(self):
        subjects = (
            ("user", "pveapi@pve"),
            ("group", "Admins"),
            ("token", "pveapi@pve!tf"),
        )
        existing = [
            {"path": "/vms", "propagate": 1, "roleid": role, "type": typ, "ugid": ugid}
            for role in ("PVEVMAdmin", "PVEAuditor")
            for typ, ugid in subjects
        ]
        params = {
            "path": "/vms/",
            "roles": "PVEVMAdmin, PVEAuditor, ",
            "users": " pveapi@pve ",
            "groups": " Admins, ",
            "tokens": " pveapi@pve!tf , ",
        }
        expected_args = {
            "path": "/vms",
            "roles": "PVEVMAdmin,PVEAuditor",
            "users": "pveapi@pve",
            "groups": "Admins",
            "tokens": "pveapi@pve!tf",
        }
        with mock.patch.object(self.module.pvesh, "get", return_value=existing), \
                mock.patch.object(self.module.pvesh, "set") as set_mock:
            code, result = run_module(self.module, params)
            self.assertEqual(code, 0, result)
            self.assertFalse(result["changed"])
            set_mock.assert_not_called()

            code, result = run_module(self.module, dict(params, state="absent"))
            self.assertEqual(code, 0, result)
            self.assertTrue(result["changed"])
            set_mock.assert_called_once_with("access/acl", delete=1, **expected_args)

        with mock.patch.object(self.module.pvesh, "get", return_value=[]), \
                mock.patch.object(self.module.pvesh, "set") as set_mock:
            code, result = run_module(self.module, params)
        self.assertEqual(code, 0, result)
        self.assertTrue(result["changed"])
        set_mock.assert_called_once_with("access/acl", delete=0, **expected_args)

    def test_absent_missing_acl_is_unchanged(self):
        with mock.patch.object(self.module.pvesh, "get", return_value=[]), \
                mock.patch.object(self.module.pvesh, "set") as set_mock:
            code, result = run_module(self.module, {
                "path": "/vms/100",
                "roles": ["PVEVMAdmin"],
                "users": ["pveapi@pve"],
                "state": "absent",
            })

        self.assertEqual(code, 0, result)
        self.assertFalse(result["changed"])
        set_mock.assert_not_called()

    def test_set_error_fails_json(self):
        existing = [{
            "path": "/bad",
            "propagate": 1,
            "roleid": "PVEVMAdmin",
            "type": "user",
            "ugid": "pveapi@pve",
        }]
        for state, lookup, status, message in (
                ("present", [], 400, "invalid ACL path"),
                ("absent", existing, 500, "ACL delete denied")):
            with self.subTest(state=state):
                with mock.patch.object(self.module.pvesh, "get", return_value=lookup), \
                        mock.patch.object(
                            self.module.pvesh, "set",
                            side_effect=shell_error(status, message)) as set_mock:
                    code, result = run_module(self.module, {
                        "path": "/bad",
                        "roles": ["PVEVMAdmin"],
                        "users": ["pveapi@pve"],
                        "state": state,
                    })

                self.assertEqual(code, 1, result)
                self.assertTrue(result["failed"])
                self.assertEqual(result["msg"], message)
                set_mock.assert_called_once()


class ProxmoxQueryTest(unittest.TestCase):
    def setUp(self):
        self.module = _load_module("proxmox_query")
        self.pvesh = importlib.import_module("{}.plugins.module_utils.pvesh".format(COLLECTION))

    def test_error_without_data_fails_json_without_attribute_error(self):
        error = self.pvesh.ProxmoxShellError({"status": 500, "message": "boom (no data key)"})
        with mock.patch.object(self.module.pvesh, "get", side_effect=error):
            code, result = run_module(self.module, {"query": "cluster/status"})

        self.assertEqual(code, 1)
        self.assertTrue(result["failed"])
        self.assertEqual(result["msg"], "boom (no data key)")
        self.assertEqual(result["status_code"], 500)
        self.assertNotIn("response", result)

    def test_error_with_empty_data_preserves_response(self):
        for data in ({}, [], ""):
            with self.subTest(data=data):
                error = self.pvesh.ProxmoxShellError({"status": 400, "message": "bad", "data": data})
                with mock.patch.object(self.module.pvesh, "get", side_effect=error):
                    code, result = run_module(self.module, {"query": "cluster/status"})

                self.assertEqual(code, 1)
                self.assertTrue(result["failed"])
                self.assertEqual(result["response"], data)

    def test_empty_pvesh_stdout_returns_null_response(self):
        proc = mock.Mock()
        proc.returncode = 0
        proc.communicate.return_value = (b"", b"")
        with mock.patch.object(self.pvesh.subprocess, "Popen", return_value=proc):
            code, result = run_module(self.module, {"query": "cluster/status"})

        self.assertEqual(code, 0, result)
        self.assertFalse(result["changed"])
        self.assertIsNone(result["response"])


class PveshTest(unittest.TestCase):
    def setUp(self):
        self.pvesh = importlib.import_module("{}.plugins.module_utils.pvesh".format(COLLECTION))

    def _mock_popen(self, returncode=0, stdout=b"", stderr=b""):
        proc = mock.Mock()
        proc.returncode = returncode
        proc.communicate.return_value = (stdout, stderr)
        return mock.patch.object(self.pvesh.subprocess, "Popen", return_value=proc)

    def test_shell_error_always_defines_data_and_str(self):
        err = self.pvesh.ProxmoxShellError({"status": 500, "message": "boom"})
        self.assertEqual(err.status_code, 500)
        self.assertEqual(err.message, "boom")
        self.assertIsNone(err.data)
        self.assertEqual(str(err), "boom")

        err_with_data = self.pvesh.ProxmoxShellError({"status": 400, "message": "bad", "data": {}})
        self.assertEqual(err_with_data.data, {})
        self.assertEqual(str(err_with_data), "bad")

    def test_run_command_rc0_with_stderr_is_success(self):
        with self._mock_popen(returncode=0, stdout=b'{"ok": true}', stderr=b"warning: deprecated\n"):
            self.assertEqual(self.pvesh.run_command("get", "cluster/status"), {
                "status": 200,
                "data": {"ok": True},
            })

        with self._mock_popen(returncode=0, stdout=b"", stderr=b"warning: empty\n"):
            self.assertEqual(self.pvesh.run_command("get", "cluster/status"), {"status": 200})

    def test_run_command_400_parameter_verification_keeps_all_detail_lines(self):
        cases = (
            [b"400 Parameter verification failed.", b"roles: invalid role 'Bogus'"],
            [b"400 Parameter verification failed.", b"roles: invalid role 'Bogus'", b"path: missing"],
            [
                b"400 Parameter verification failed.",
                b"roles: invalid role 'Bogus'",
                b"path: missing",
                b"USAGE: pvesh set access/acl [OPTIONS]",
            ],
        )
        for lines in cases:
            with self.subTest(lines=lines):
                with self._mock_popen(returncode=1, stderr=b"\n".join(lines) + b"\n"):
                    response = self.pvesh.run_command("set", "access/acl", roles="Bogus")

                self.assertEqual(response["status"], 400)
                self.assertEqual(response["message"], "\n".join(line.decode() for line in lines[1:]))

    def test_run_command_400_unable_to_parse_on_any_stderr_line(self):
        cases = (
            [b"400 unable to parse 'bad'"],
            [b"warning: something", b"400 unable to parse 'bad'"],
            [b"400 unable to parse 'bad'", b"USAGE: pvesh set access/acl [OPTIONS]"],
        )
        for lines in cases:
            with self.subTest(lines=lines):
                with self._mock_popen(returncode=1, stderr=b"\n".join(lines) + b"\n"):
                    response = self.pvesh.run_command("set", "access/acl", prune_backups="bad")

                self.assertEqual(response["status"], 400)
                self.assertIn("400 unable to parse 'bad'", response["message"])

    def test_get_404_returns_none(self):
        with self._mock_popen(returncode=1, stderr=b"no such user ('ghost@pam')\n"):
            self.assertIsNone(self.pvesh.get("access/users/ghost@pam"))

    def test_get_empty_stdout_returns_none(self):
        with self._mock_popen(returncode=0, stdout=b"", stderr=b""):
            self.assertIsNone(self.pvesh.get("cluster/status"))

    def test_500_without_data_raises_shell_error(self):
        with self._mock_popen(returncode=1, stderr=b""):
            with self.assertRaises(self.pvesh.ProxmoxShellError) as ctx:
                self.pvesh.get("cluster/status")

        self.assertEqual(ctx.exception.status_code, 500)
        self.assertIsNone(ctx.exception.data)
        self.assertEqual(str(ctx.exception), ctx.exception.message)
        self.assertIn("no error message", ctx.exception.message)

    def test_500_with_stderr_raises_shell_error(self):
        with self._mock_popen(returncode=1, stderr=b"permission denied\n"):
            with self.assertRaises(self.pvesh.ProxmoxShellError) as ctx:
                self.pvesh.set("access/acl", path="/")

        self.assertEqual(ctx.exception.status_code, 500)
        self.assertEqual(ctx.exception.message, "permission denied")
        self.assertEqual(ctx.exception.data, "")
        self.assertEqual(str(ctx.exception), "permission denied")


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


class ProxmoxRoleTest(unittest.TestCase):
    def setUp(self):
        self.module = _load_module("proxmox_role")

    def test_short_description_mentions_roles(self):
        self.assertIn("roles", self.module.DOCUMENTATION)
        self.assertNotIn("Manages the Access Control List", self.module.DOCUMENTATION)

    def test_lookup_does_not_reset_roles(self):
        fake_module = mock.Mock()
        fake_module.params = {"name": "monitoring", "privileges": ["Sys.Audit"], "state": "present"}
        with mock.patch.object(
                self.module.pvesh, "get",
                return_value=[{"roleid": "monitoring", "privs": "Sys.Audit"}]):
            role = self.module.ProxmoxRole(fake_module)
            self.assertTrue(role.exists())
            self.assertEqual(role.lookup(), {"roleid": "monitoring", "privs": "Sys.Audit"})
            self.assertTrue(role.exists())

    def test_duplicate_privileges_deduplicated_on_create(self):
        with mock.patch.object(self.module.pvesh, "get", return_value=[]), \
                mock.patch.object(self.module.pvesh, "create") as create:
            code, result = run_module(self.module, {
                "name": "monitoring",
                "privileges": ["VM.Monitor", "Sys.Audit", "VM.Monitor"],
            })

        self.assertEqual(code, 0, result)
        self.assertTrue(result["changed"])
        create.assert_called_once_with(
            "access/roles", roleid="monitoring", privs="Sys.Audit,VM.Monitor"
        )

    def test_duplicate_privileges_are_idempotent(self):
        existing = [{"roleid": "monitoring", "privs": "VM.Monitor,Sys.Audit"}]
        with mock.patch.object(self.module.pvesh, "get", return_value=existing), \
                mock.patch.object(self.module.pvesh, "set") as set_mock:
            code, result = run_module(self.module, {
                "name": "monitoring",
                "privileges": ["Sys.Audit", "VM.Monitor", "Sys.Audit"],
            })

        self.assertEqual(code, 0, result)
        self.assertFalse(result["changed"])
        set_mock.assert_not_called()

    def test_privilege_change_detected_and_check_mode(self):
        existing = [{"roleid": "monitoring", "privs": "Sys.Audit"}]
        params = {
            "name": "monitoring",
            "privileges": ["VM.Monitor", "Sys.Audit", "VM.Monitor"],
            "_ansible_check_mode": True,
        }
        with mock.patch.object(self.module.pvesh, "get", return_value=existing), \
                mock.patch.object(self.module.pvesh, "set") as set_mock:
            code, result = run_module(self.module, params)
            self.assertEqual(code, 0, result)
            self.assertTrue(result["changed"])
            self.assertEqual(result["expected_changes"], ["privs"])
            set_mock.assert_not_called()

            params["_ansible_check_mode"] = False
            code, result = run_module(self.module, params)
            self.assertEqual(code, 0, result)
            self.assertTrue(result["changed"])
            self.assertEqual(result["updated_fields"], ["privs"])
            set_mock.assert_called_once_with("access/roles/monitoring", privs="Sys.Audit,VM.Monitor")

    def test_privileges_csv_with_spaces_trimmed_and_idempotent(self):
        stored = {"roleid": "monitoring", "privs": "Sys.Audit,VM.Monitor"}
        params = {"name": "monitoring", "privileges": "Sys.Audit, VM.Monitor, "}
        with mock.patch.object(self.module.pvesh, "get", return_value=[stored]), \
                mock.patch.object(self.module.pvesh, "set") as set_mock:
            code, result = run_module(self.module, params)

        self.assertEqual(code, 0, result)
        self.assertFalse(result["changed"])
        set_mock.assert_not_called()

        with mock.patch.object(self.module.pvesh, "get", return_value=[]), \
                mock.patch.object(self.module.pvesh, "create") as create_mock:
            code, result = run_module(self.module, params)

        self.assertEqual(code, 0, result)
        self.assertTrue(result["changed"])
        create_mock.assert_called_once_with(
            "access/roles", roleid="monitoring", privs="Sys.Audit,VM.Monitor"
        )

        stored["privs"] = "Sys.Audit"
        with mock.patch.object(self.module.pvesh, "get", return_value=[stored]), \
                mock.patch.object(self.module.pvesh, "set") as set_mock:
            code, first = run_module(self.module, params)
            self.assertEqual(code, 0, first)
            self.assertTrue(first["changed"])
            set_mock.assert_called_once_with("access/roles/monitoring", privs="Sys.Audit,VM.Monitor")

            stored["privs"] = "Sys.Audit,VM.Monitor"
            code, second = run_module(self.module, params)
            self.assertEqual(code, 0, second)
            self.assertFalse(second["changed"])
            set_mock.assert_called_once()

    def test_absent_existing_missing_and_check_mode(self):
        existing = [{"roleid": "monitoring", "privs": "Sys.Audit"}]
        params = {"name": "monitoring", "privileges": ["Sys.Audit"], "state": "absent"}
        with mock.patch.object(self.module.pvesh, "get", return_value=existing), \
                mock.patch.object(self.module.pvesh, "delete") as delete_mock:
            code, result = run_module(self.module, dict(params, _ansible_check_mode=True))
            self.assertEqual(code, 0, result)
            self.assertTrue(result["changed"])
            delete_mock.assert_not_called()

            code, result = run_module(self.module, params)
            self.assertEqual(code, 0, result)
            self.assertTrue(result["changed"])
            delete_mock.assert_called_once_with("access/roles/monitoring")

        with mock.patch.object(self.module.pvesh, "get", return_value=[]), \
                mock.patch.object(self.module.pvesh, "delete") as delete_mock:
            code, result = run_module(self.module, params)
        self.assertEqual(code, 0, result)
        self.assertFalse(result["changed"])
        delete_mock.assert_not_called()

    def test_errors_fail_json(self):
        existing = [{"roleid": "monitoring", "privs": "Sys.Audit"}]
        params = {"name": "monitoring", "privileges": ["VM.Monitor"]}
        cases = (
            ("lookup", shell_error(500, "lookup failed"), existing, "lookup failed"),
            ("create", shell_error(500, "create failed"), [], "create failed"),
            ("set", shell_error(500, "set failed"), existing, "set failed"),
        )
        for operation, error, lookup, expected_msg in cases:
            with self.subTest(operation=operation):
                get_kwargs = {"side_effect": error} if operation == "lookup" else {"return_value": lookup}
                with mock.patch.object(self.module.pvesh, "get", **get_kwargs), \
                        mock.patch.object(self.module.pvesh, "create", side_effect=error) as create_mock, \
                        mock.patch.object(self.module.pvesh, "set", side_effect=error) as set_mock, \
                        mock.patch.object(self.module.pvesh, "delete", side_effect=error) as delete_mock:
                    code, result = run_module(self.module, params)

                self.assertEqual(code, 1, result)
                self.assertTrue(result["failed"])
                self.assertEqual(result["msg"], expected_msg)
                if operation == "create":
                    create_mock.assert_called_once()
                else:
                    create_mock.assert_not_called()
                if operation == "set":
                    set_mock.assert_called_once()
                else:
                    set_mock.assert_not_called()
                delete_mock.assert_not_called()

        with mock.patch.object(self.module.pvesh, "get", return_value=existing), \
                mock.patch.object(
                    self.module.pvesh, "delete",
                    side_effect=shell_error(500, "delete failed")) as delete_mock:
            code, result = run_module(self.module, dict(params, state="absent"))

        self.assertEqual(code, 1, result)
        self.assertTrue(result["failed"])
        self.assertEqual(result["msg"], "delete failed")
        delete_mock.assert_called_once_with("access/roles/monitoring")


class CollectKernelInfoTest(unittest.TestCase):
    def setUp(self):
        self.module = _load_module("collect_kernel_info")

    def _run_kernel_module(self, kernels, uname, params=None, compare=None, query=None, non_dirs=()):
        def fake_run(cmd, **_kwargs):
            if cmd == ["uname", "-r"]:
                return subprocess.CompletedProcess(cmd, 0, stdout=uname, stderr=b"")
            if cmd[0] == "dpkg":
                rc = (compare or (lambda c: 0 if c[2] == "6.8.12-1-pve" else 1))(cmd)
                return subprocess.CompletedProcess(cmd, rc, stdout=b"", stderr=b"")
            if query is not None:
                return query(cmd[2])
            return subprocess.CompletedProcess(cmd, 0, stdout=b"", stderr=b"")

        with mock.patch.object(self.module.glob, "glob", return_value=kernels), \
                mock.patch.object(
                    self.module.os.path, "isdir",
                    side_effect=lambda path: path not in non_dirs), \
                mock.patch.object(self.module.subprocess, "run", side_effect=fake_run):
            return run_module(self.module, params or {})

    def _run_real_dpkg_module(self, root, uname, params=None, query=None):
        real_glob = glob.glob
        real_run = subprocess.run

        def fake_run(cmd, **kwargs):
            if cmd == ["uname", "-r"]:
                return subprocess.CompletedProcess(cmd, 0, stdout=uname, stderr=b"")
            if query is not None and cmd[0] == "dpkg-query":
                return query(cmd[2])
            return real_run(cmd, **kwargs)

        with tempfile.TemporaryFile() as err_file, \
                mock.patch.object(
                    self.module.glob, "glob",
                    side_effect=lambda pattern: real_glob(os.path.join(root, "*"))), \
                mock.patch.object(self.module.subprocess, "run", side_effect=fake_run):
            saved_stderr = os.dup(2)
            try:
                os.dup2(err_file.fileno(), 2)
                code, result = run_module(self.module, params or {})
            finally:
                os.dup2(saved_stderr, 2)
                os.close(saved_stderr)
            err_file.seek(0)
            stderr = err_file.read().decode("utf-8", errors="replace")
        return code, result, stderr

    def test_no_modules_directory_avoids_false_reboot_and_returns_lists(self):
        for params in ({}, {"lookup_packages": False}):
            with self.subTest(params=params):
                code, result = self._run_kernel_module([], b"6.8.12-1-pve\n", params=params)

                self.assertEqual(code, 0, result)
                self.assertFalse(result["changed"])
                self.assertIs(result["new_kernel_exists"], False)
                self.assertEqual(result["booted_packages"], [])
                self.assertEqual(result["old_packages"], [])

    def test_new_kernel_exists_with_lookup_disabled_returns_empty_lists(self):
        code, result = self._run_kernel_module(
            ["/lib/modules/6.8.11-1-pve", "/lib/modules/6.8.12-1-pve"],
            b"6.8.11-1-pve\n",
            params={"lookup_packages": False},
        )

        self.assertEqual(code, 0, result)
        self.assertIs(result["new_kernel_exists"], True)
        self.assertEqual(result["booted_packages"], [])
        self.assertEqual(result["old_packages"], [])

    def test_dpkg_query_parses_all_lines_and_multiple_packages(self):
        outputs = {
            "/lib/modules/6.8.11-1-pve": (
                b"linux-image-6.8.11-1-pve, linux-image-amd64: /lib/modules/6.8.11-1-pve\n"
                b"linux-headers-6.8.11-1-pve: /lib/modules/6.8.11-1-pve/build\n"
            ),
            "/lib/modules/6.8.10-1-pve": b"linux-image-6.8.10-1-pve: /lib/modules/6.8.10-1-pve\n",
        }
        code, result = self._run_kernel_module(
            ["/lib/modules/6.8.11-1-pve", "/lib/modules/6.8.12-1-pve", "/lib/modules/6.8.10-1-pve"],
            b"6.8.11-1-pve\n",
            query=lambda path: subprocess.CompletedProcess(
                ["dpkg-query", "-S", path], 0, stdout=outputs.get(path, b""), stderr=b""),
        )

        self.assertEqual(code, 0, result)
        self.assertIs(result["new_kernel_exists"], True)
        self.assertEqual(result["booted_packages"], [
            "linux-headers-6.8.11-1-pve",
            "linux-image-6.8.11-1-pve",
            "linux-image-amd64",
        ])
        self.assertEqual(result["old_packages"], ["linux-image-6.8.10-1-pve"])

    def test_dpkg_query_unowned_directory_is_ignored(self):
        def query(path):
            raise subprocess.CalledProcessError(
                1, ["dpkg-query", "-S", path],
                stderr=b'dpkg-query: no path found matching directory "/lib/modules/6.8.10-1-pve".')

        code, result = self._run_kernel_module(
            ["/lib/modules/6.8.11-1-pve", "/lib/modules/6.8.12-1-pve"],
            b"6.8.11-1-pve\n",
            query=query,
        )

        self.assertEqual(code, 0, result)
        self.assertEqual(result["booted_packages"], [])
        self.assertEqual(result["old_packages"], [])

    def test_backup_suffixes_and_non_directories_are_ignored(self):
        code, result = self._run_kernel_module(
            [
                "/lib/modules/6.8.12-1-pve",
                "/lib/modules/6.8.12-1-pve.bak",
                "/lib/modules/6.8.12-1-pve.old",
                "/lib/modules/6.8.12-1-pve-",
                "/lib/modules/backup",
                "/lib/modules/6.8.99-1-pve",
            ],
            b"6.8.12-1-pve\n",
            params={"lookup_packages": False},
            compare=lambda cmd: 0 if cmd[2] in ("6.8.12-1-pve", "6.8.12-1-pve-") else 1,
            non_dirs={"/lib/modules/6.8.99-1-pve"},
        )

        self.assertEqual(code, 0, result)
        self.assertIs(result["new_kernel_exists"], False)

    @unittest.skipUnless(shutil.which("dpkg") and shutil.which("dpkg-query"), "requires dpkg")
    def test_real_dpkg_ignores_backups_and_non_kernel_entries_when_booted_latest(self):
        with tempfile.TemporaryDirectory() as tmp:
            for name in (
                "6.8.11-1-pve", "6.8.12-1-pve", "6.8.12-1-pve.bak",
                "6.8.12-1-pve.old", "6.8.11_bad", "6.8.12-1-pve-", "6.8.12-1-pve+",
                "backup",
            ):
                os.mkdir(os.path.join(tmp, name))
            Path(tmp, "6.8.99-1-pve").write_text("not a directory", encoding="utf-8")
            os.symlink("missing", os.path.join(tmp, "6.8.98-1-pve"))

            for params in ({"lookup_packages": False}, {"lookup_packages": True}):
                with self.subTest(params=params):
                    code, result, stderr = self._run_real_dpkg_module(tmp, b"6.8.12-1-pve\n", params=params)

                    self.assertEqual(code, 0, result)
                    self.assertFalse(result["changed"])
                    self.assertIs(result["new_kernel_exists"], False)
                    self.assertEqual(result["booted_packages"], [])
                    self.assertEqual(result["old_packages"], [])
                    self.assertEqual(stderr, "")

    @unittest.skipUnless(shutil.which("dpkg") and shutil.which("dpkg-query"), "requires dpkg")
    def test_real_dpkg_detects_newer_pve_debian_and_custom_kernels(self):
        for newer in ("6.8.13-1-pve", "6.12.1+deb13-amd64", "6.8.13-custom"):
            with self.subTest(newer=newer), tempfile.TemporaryDirectory() as tmp:
                for name in ("6.8.12-1-pve", "6.8.12-1-pve.bak", "6.8.12-1-pve.old", "backup", newer):
                    os.mkdir(os.path.join(tmp, name))
                Path(tmp, "6.8.99-1-pve").write_text("not a directory", encoding="utf-8")

                code, result, stderr = self._run_real_dpkg_module(
                    tmp, b"6.8.12-1-pve\n", params={"lookup_packages": True})

                self.assertEqual(code, 0, result)
                self.assertIs(result["new_kernel_exists"], True)
                self.assertEqual(stderr, "")

    @unittest.skipUnless(shutil.which("dpkg"), "requires dpkg")
    def test_booted_latest_classifies_booted_packages_with_backups_and_non_dir(self):
        with tempfile.TemporaryDirectory() as tmp:
            for name in ("6.8.11-1-pve", "6.8.12-1-pve", "6.8.12-1-pve.bak", "6.8.12-1-pve.old", "backup"):
                os.mkdir(os.path.join(tmp, name))
            Path(tmp, "6.8.99-1-pve").write_text("not a directory", encoding="utf-8")
            queried = []

            def query(path):
                queried.append(os.path.basename(path))
                outputs = {
                    "6.8.11-1-pve": b"linux-image-6.8.11-1-pve: /lib/modules/6.8.11-1-pve\n",
                    "6.8.12-1-pve": b"linux-image-6.8.12-1-pve, linux-image-amd64: /lib/modules/6.8.12-1-pve\n",
                }
                return subprocess.CompletedProcess(
                    ["dpkg-query", "-S", path], 0, stdout=outputs[os.path.basename(path)], stderr=b"")

            code, result, stderr = self._run_real_dpkg_module(
                tmp, b"6.8.12-1-pve\n", params={"lookup_packages": True}, query=query)

            self.assertEqual(code, 0, result)
            self.assertIs(result["new_kernel_exists"], False)
            self.assertEqual(sorted(queried), ["6.8.11-1-pve", "6.8.12-1-pve"])
            self.assertEqual(result["booted_packages"], ["linux-image-6.8.12-1-pve", "linux-image-amd64"])
            self.assertEqual(result["old_packages"], ["linux-image-6.8.11-1-pve"])
            self.assertEqual(stderr, "")


class PveCephVolumeTest(unittest.TestCase):
    def setUp(self):
        self.module = _load_module("pve_ceph_volume")

    def test_documentation_data_optional_and_fqcn_examples(self):
        self.assertRegex(self.module.DOCUMENTATION, r"data:\n(?:.*\n)*?\s+required: false")
        self.assertIn("thystips.proxmox.pve_ceph_volume:", self.module.EXAMPLES)
        self.assertNotIn("\n  ceph_volume:", self.module.EXAMPLES)

    def test_check_mode_executes_read_only_command_and_returns_stdout(self):
        stdout = '[{"devices": ["/dev/sdc"]}]\n'
        with mock.patch.object(
                self.module.AnsibleModule, "run_command",
                return_value=(0, stdout, "")) as run_cmd:
            code, result = run_module(self.module, {"_ansible_check_mode": True})

        self.assertEqual(code, 0, result)
        self.assertFalse(result["changed"])
        self.assertEqual(result["rc"], 0)
        self.assertEqual(result["stdout"], '[{"devices": ["/dev/sdc"]}]')
        self.assertEqual(result["cmd"], ["ceph-volume", "--cluster", "ceph", "lvm", "list", "--format=json"])
        run_cmd.assert_called_once()

    def test_data_vg_builds_expected_command(self):
        with mock.patch.object(
                self.module.AnsibleModule, "run_command",
                return_value=(0, "[]\n", "")) as run_cmd:
            code, result = run_module(self.module, {
                "cluster": "test",
                "data": "lv1",
                "data_vg": "vg1",
            })

        self.assertEqual(code, 0, result)
        self.assertEqual(result["stdout"], "[]")
        run_cmd.assert_called_once_with(
            ["ceph-volume", "--cluster", "test", "lvm", "list", "vg1/lv1", "--format=json"],
            data=None,
            binary_data=False,
        )

    def test_nonzero_rc_fails_json(self):
        with mock.patch.object(
                self.module.AnsibleModule, "run_command",
                return_value=(1, "", "boom")):
            code, result = run_module(self.module, {})

        self.assertEqual(code, 1)
        self.assertTrue(result["failed"])
        self.assertEqual(result["msg"], "non-zero return code")
        self.assertEqual(result["stderr"], "boom")

    def test_data_vg_without_data_fails_before_run_command(self):
        with mock.patch.object(
                self.module.AnsibleModule, "run_command",
                return_value=(0, "[]\n", "")) as run_cmd:
            code, result = run_module(self.module, {"data_vg": "vg1"})

        self.assertEqual(code, 1, result)
        self.assertTrue(result["failed"])
        self.assertIn("data", result["msg"])
        run_cmd.assert_not_called()


class ProxmoxGroupPoolLookupTest(unittest.TestCase):
    CASES = (
        ("proxmox_group", "group", "access/groups", "groupid"),
        ("proxmox_pool", "pool", "pools", "poolid"),
    )

    def test_present_unchanged_reads_once(self):
        for mod_name, key, base, id_key in self.CASES:
            with self.subTest(module=mod_name):
                module = _load_module(mod_name)
                existing = {id_key: "admins", "comment": "same"}
                with mock.patch.object(module.pvesh, "get", return_value=existing) as get_mock, \
                        mock.patch.object(module.pvesh, "set") as set_mock, \
                        mock.patch.object(module.pvesh, "create") as create_mock:
                    code, result = run_module(module, {"name": "admins", "comment": "same"})

                self.assertEqual(code, 0, result)
                self.assertFalse(result["changed"])
                self.assertEqual(result[key], existing)
                get_mock.assert_called_once_with("{}/admins".format(base))
                set_mock.assert_not_called()
                create_mock.assert_not_called()

    def test_present_changed_check_mode_reads_once(self):
        for mod_name, key, base, id_key in self.CASES:
            with self.subTest(module=mod_name):
                module = _load_module(mod_name)
                existing = {id_key: "admins", "comment": "old"}
                with mock.patch.object(module.pvesh, "get", return_value=existing) as get_mock, \
                        mock.patch.object(module.pvesh, "set") as set_mock:
                    code, result = run_module(module, {
                        "name": "admins",
                        "comment": "new",
                        "_ansible_check_mode": True,
                    })

                self.assertEqual(code, 0, result)
                self.assertTrue(result["changed"])
                self.assertEqual(result["expected_changes"], ["comment"])
                get_mock.assert_called_once_with("{}/admins".format(base))
                set_mock.assert_not_called()

    def test_present_changed_refreshes_once_after_set(self):
        for mod_name, key, base, id_key in self.CASES:
            with self.subTest(module=mod_name):
                module = _load_module(mod_name)
                old = {id_key: "admins", "comment": "old"}
                new = {id_key: "admins", "comment": "new"}
                with mock.patch.object(module.pvesh, "get", side_effect=[old, new]) as get_mock, \
                        mock.patch.object(module.pvesh, "set") as set_mock:
                    code, result = run_module(module, {"name": "admins", "comment": "new"})

                self.assertEqual(code, 0, result)
                self.assertTrue(result["changed"])
                self.assertEqual(result["updated_fields"], ["comment"])
                self.assertEqual(result[key], new)
                self.assertEqual(get_mock.call_count, 2)
                set_mock.assert_called_once_with("{}/admins".format(base), comment="new")

    def test_present_missing_create_and_check_mode(self):
        for mod_name, key, base, id_key in self.CASES:
            module = _load_module(mod_name)
            created = {id_key: "admins", "comment": "new"}
            with self.subTest(module=mod_name, mode="check"):
                with mock.patch.object(module.pvesh, "get", return_value=None) as get_mock, \
                        mock.patch.object(module.pvesh, "create") as create_mock:
                    code, result = run_module(module, {
                        "name": "admins",
                        "comment": "new",
                        "_ansible_check_mode": True,
                    })
                self.assertEqual(code, 0, result)
                self.assertTrue(result["changed"])
                get_mock.assert_called_once_with("{}/admins".format(base))
                create_mock.assert_not_called()

            with self.subTest(module=mod_name, mode="real"):
                with mock.patch.object(module.pvesh, "get", side_effect=[None, created]) as get_mock, \
                        mock.patch.object(module.pvesh, "create") as create_mock:
                    code, result = run_module(module, {"name": "admins", "comment": "new"})
                self.assertEqual(code, 0, result)
                self.assertTrue(result["changed"])
                self.assertEqual(result[key], created)
                self.assertEqual(get_mock.call_count, 2)
                create_mock.assert_called_once_with(base, **{id_key: "admins", "comment": "new"})

    def test_absent_existing_and_missing(self):
        for mod_name, key, base, id_key in self.CASES:
            module = _load_module(mod_name)
            existing = {id_key: "admins"}
            for check_mode in (True, False):
                with self.subTest(module=mod_name, check_mode=check_mode):
                    with mock.patch.object(module.pvesh, "get", return_value=existing) as get_mock, \
                            mock.patch.object(module.pvesh, "delete") as delete_mock:
                        code, result = run_module(module, {
                            "name": "admins",
                            "state": "absent",
                            "_ansible_check_mode": check_mode,
                        })
                    self.assertEqual(code, 0, result)
                    self.assertTrue(result["changed"])
                    self.assertNotIn(key, result)
                    get_mock.assert_called_once_with("{}/admins".format(base))
                    if check_mode:
                        delete_mock.assert_not_called()
                    else:
                        delete_mock.assert_called_once_with("{}/admins".format(base))

            with self.subTest(module=mod_name, missing=True):
                with mock.patch.object(module.pvesh, "get", return_value=None) as get_mock, \
                        mock.patch.object(module.pvesh, "delete") as delete_mock:
                    code, result = run_module(module, {"name": "admins", "state": "absent"})
                self.assertEqual(code, 0, result)
                self.assertFalse(result["changed"])
                get_mock.assert_called_once_with("{}/admins".format(base))
                delete_mock.assert_not_called()

    def test_empty_comment_idempotent_when_omitted_and_cleared(self):
        for mod_name, key, base, id_key in self.CASES:
            module = _load_module(mod_name)
            resource = "{}/admins".format(base)
            with self.subTest(module=mod_name, case="omitted"):
                with mock.patch.object(module.pvesh, "get", return_value={id_key: "admins"}), \
                        mock.patch.object(module.pvesh, "set") as set_mock:
                    code, result = run_module(module, {"name": "admins", "comment": ""})
                self.assertEqual(code, 0, result)
                self.assertFalse(result["changed"])
                set_mock.assert_not_called()

            with self.subTest(module=mod_name, case="cleared"):
                record = {id_key: "admins", "comment": "old"}

                def fake_set(res, **kwargs):
                    for field, value in kwargs.items():
                        if value == "":
                            record.pop(field, None)
                        else:
                            record[field] = value

                with mock.patch.object(module.pvesh, "get", side_effect=lambda res: dict(record)), \
                        mock.patch.object(module.pvesh, "set", side_effect=fake_set) as set_mock:
                    code, first = run_module(module, {"name": "admins", "comment": ""})
                    self.assertEqual(code, 0, first)
                    self.assertTrue(first["changed"])
                    self.assertEqual(first["updated_fields"], ["comment"])
                    set_mock.assert_called_once_with(resource, comment="")

                    code, second = run_module(module, {"name": "admins", "comment": ""})
                    self.assertEqual(code, 0, second)
                    self.assertFalse(second["changed"])
                    set_mock.assert_called_once()

    def test_errors_fail_without_extra_lookup(self):
        for mod_name, key, base, id_key in self.CASES:
            module = _load_module(mod_name)
            resource = "{}/admins".format(base)
            for operation, existing, expected_calls in (
                    ("lookup", shell_error(500, "lookup failed"), 1),
                    ("set", {id_key: "admins", "comment": "old"}, 1),
                    ("create", None, 1),
                    ("delete", {id_key: "admins"}, 1)):
                with self.subTest(module=mod_name, operation=operation):
                    with mock.patch.object(module.pvesh, "get", return_value=existing) as get_mock, \
                            mock.patch.object(module.pvesh, "set", side_effect=shell_error(500, "set failed")) as set_mock, \
                            mock.patch.object(module.pvesh, "create", side_effect=shell_error(500, "create failed")) as create_mock, \
                            mock.patch.object(module.pvesh, "delete", side_effect=shell_error(500, "delete failed")) as delete_mock:
                        if operation == "lookup":
                            get_mock.side_effect = existing
                        params = (
                            {"name": "admins", "state": "absent"}
                            if operation == "delete" else {"name": "admins", "comment": "new"}
                        )
                        code, result = run_module(module, params)

                    self.assertEqual(code, 1)
                    self.assertTrue(result["failed"])
                    self.assertIn("failed", result["msg"])
                    self.assertEqual(get_mock.call_count, expected_calls)
                    if operation == "delete":
                        delete_mock.assert_called_once_with(resource)
                    else:
                        delete_mock.assert_not_called()
                    if operation == "set":
                        set_mock.assert_called_once_with(resource, comment="new")
                    else:
                        set_mock.assert_not_called()
                    if operation == "create":
                        create_mock.assert_called_once()
                    else:
                        create_mock.assert_not_called()

    def test_no_caching_between_module_instances(self):
        for mod_name, key, base, id_key in self.CASES:
            with self.subTest(module=mod_name):
                module = _load_module(mod_name)
                backend = {id_key: "admins", "comment": "old"}

                def fake_set(resource, **kwargs):
                    backend.update(kwargs)

                with mock.patch.object(module.pvesh, "get", side_effect=lambda resource: dict(backend)) as get_mock, \
                        mock.patch.object(module.pvesh, "set", side_effect=fake_set) as set_mock:
                    code, first = run_module(module, {"name": "admins", "comment": "new"})
                    code2, second = run_module(module, {"name": "admins", "comment": "new"})

                self.assertEqual(code, 0, first)
                self.assertTrue(first["changed"])
                self.assertEqual(code2, 0, second)
                self.assertFalse(second["changed"])
                self.assertEqual(second[key], backend)
                self.assertEqual(get_mock.call_count, 3)
                set_mock.assert_called_once_with("{}/admins".format(base), comment="new")


class RunModuleWarningsTest(unittest.TestCase):
    def setUp(self):
        self.module = _load_module("proxmox_storage")

    def test_real_warnings_are_reported_without_leaking_to_next_run(self):
        with mock.patch.object(self.module.pvesh, "get", return_value=[]), \
                mock.patch.object(self.module.pvesh, "create"):
            code, first = run_module(self.module, {
                "name": "s1",
                "type": "dir",
                "path": "/x",
                "content": ["backup"],
                "maxfiles": 0,
            })
        self.assertEqual(code, 0, first)
        self.assertEqual(
            [w["event"]["msg"] for w in first["warnings"]],
            ["'maxfiles' parameter is deprecated, use 'prune_backups' parameter instead"],
        )

        existing = {"storage": "s1", "type": "dir", "path": "/x", "content": "backup"}
        with mock.patch.object(self.module.pvesh, "get", return_value=[existing]), \
                mock.patch.object(self.module.pvesh, "set"):
            code, second = run_module(self.module, {
                "name": "s1",
                "type": "dir",
                "path": "/x",
                "content": ["backup"],
            })
        self.assertEqual(code, 0, second)
        self.assertNotIn("warnings", second)
        self.assertNotIn("deprecations", second)

    def test_preexisting_ansible_warnings_are_isolated_and_cleaned_up(self):
        with mock.patch.object(_internal, "is_controller", False):
            module_warnings.warn("stale warning from an earlier test")
            module_warnings.deprecate("stale deprecation from an earlier test", version="2.20")
        self.assertTrue(module_warnings.get_warnings())
        self.assertTrue(module_warnings.get_deprecations())

        with mock.patch.object(self.module.pvesh, "get", return_value=[]), \
                mock.patch.object(self.module.pvesh, "create"):
            code, result = run_module(self.module, {
                "name": "s1",
                "type": "dir",
                "path": "/x",
                "content": ["iso"],
            })
        self.assertEqual(code, 0, result)
        self.assertNotIn("warnings", result)
        self.assertNotIn("deprecations", result)
        self.assertEqual(module_warnings.get_warnings(), [])
        self.assertEqual(module_warnings.get_deprecations(), [])


class _SpecCaptured(Exception):
    pass


class ModuleDocumentationContractTest(unittest.TestCase):
    MODULES = (
        "collect_kernel_info",
        "proxmox_acl",
        "proxmox_group",
        "proxmox_metric_server",
        "proxmox_pool",
        "proxmox_query",
        "proxmox_role",
        "proxmox_storage",
        "proxmox_user",
        "proxmox_user_token",
        "pve_ceph_volume",
    )
    STRING_LIST_OPTIONS = {
        "proxmox_acl": ("roles", "groups", "users", "tokens"),
        "proxmox_role": ("privileges",),
        "proxmox_storage": ("content", "nodes", "monhost"),
        "proxmox_user": ("groups",),
    }

    @staticmethod
    def _capture_spec(module):
        captured = {}

        class FakeAnsibleModule:
            def __init__(self, argument_spec, **_kwargs):
                captured["spec"] = argument_spec
                raise _SpecCaptured()

        with mock.patch.object(module, "AnsibleModule", FakeAnsibleModule):
            try:
                module.main()
            except _SpecCaptured:
                pass
        return captured["spec"]

    def test_documentation_and_return_match_argument_spec(self):
        for name in self.MODULES:
            with self.subTest(module=name):
                module = _load_module(name)
                doc = yaml.safe_load(module.DOCUMENTATION)
                spec = self._capture_spec(module)
                self.assertEqual(set(doc["options"]), set(spec))

                for option, opt_spec in spec.items():
                    doc_opt = doc["options"][option]
                    spec_type = opt_spec.get("type", "str")
                    self.assertEqual(doc_opt.get("type", "str"), spec_type)
                    if spec_type == "list":
                        self.assertEqual(doc_opt.get("elements"), opt_spec.get("elements"))
                    if "choices" in opt_spec:
                        self.assertEqual(doc_opt.get("choices"), opt_spec["choices"])
                    if opt_spec.get("default") is not None:
                        expected_default = opt_spec["default"]
                        if spec_type == "bool" and isinstance(expected_default, str):
                            expected_default = expected_default.lower() in ("yes", "true", "1")
                        self.assertEqual(doc_opt.get("default"), expected_default)
                    else:
                        self.assertNotIn("default", doc_opt)

                for option in self.STRING_LIST_OPTIONS.get(name, ()):
                    self.assertEqual(spec[option].get("elements"), "str")

                returns = yaml.safe_load(getattr(module, "RETURN", ""))
                if returns:
                    for key, value in returns.items():
                        self.assertIn("returned", value, key)
                        self.assertNotEqual(value.get("type"), "json", key)

    def test_comma_separated_string_lists_remain_compatible(self):
        role_module = _load_module("proxmox_role")
        with mock.patch.object(role_module.pvesh, "get", return_value=[]), \
                mock.patch.object(role_module.pvesh, "create") as create_role:
            code, result = run_module(role_module, {
                "name": "monitoring",
                "privileges": "Sys.Audit,VM.Monitor",
            })
        self.assertEqual(code, 0, result)
        create_role.assert_called_once_with(
            "access/roles", roleid="monitoring", privs="Sys.Audit,VM.Monitor"
        )

        user_module = _load_module("proxmox_user")
        groups = [{"groupid": "Admins"}, {"groupid": "APIUsers"}]
        created_user = {"userid": "ops@pve", "enable": 1, "expire": 0, "groups": ["Admins", "APIUsers"]}
        with mock.patch.object(user_module.pvesh, "get", return_value=None) as get_user, \
                mock.patch.object(user_module.pvesh, "create") as create_user:
            get_user.side_effect = lambda resource: (
                groups if resource == "access/groups"
                else created_user if create_user.called else None
            )
            code, result = run_module(user_module, {
                "name": "ops@pve",
                "groups": "Admins,APIUsers",
            })
        self.assertEqual(code, 0, result)
        self.assertEqual(create_user.call_args.kwargs["groups"], "Admins,APIUsers")

        storage_module = _load_module("proxmox_storage")
        with mock.patch.object(storage_module.pvesh, "get", return_value=[]), \
                mock.patch.object(storage_module.pvesh, "create") as create_storage:
            code, result = run_module(storage_module, {
                "name": "ceph1",
                "type": "rbd",
                "pool": "rbd",
                "content": "images,rootdir",
                "nodes": "pve1,pve2",
                "monhost": "10.0.0.1,10.0.0.2",
            })
        self.assertEqual(code, 0, result)
        self.assertEqual(create_storage.call_args.kwargs["content"], "images,rootdir")
        self.assertEqual(create_storage.call_args.kwargs["nodes"], "pve1,pve2")
        self.assertEqual(create_storage.call_args.kwargs["monhost"], "10.0.0.1,10.0.0.2")


if __name__ == "__main__":
    unittest.main()
