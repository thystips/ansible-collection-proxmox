"""Security regression tests for secret masking and API/CLI input validation."""

import json
import unittest
from unittest import mock

import ansible
from ansible._internal._task import UnifiedTaskResult

from test_modules_pvesh import (
    _load_module,
    mask_object,
    mask_secrets,
    register_secrets,
    run_module,
    shell_error,
)

HAS_CONTROLLER_MASKER = tuple(int(part) for part in ansible.__version__.split(".")[:2]) >= (2, 22)


def controller_output(result):
    """Return (display_text, callback_result) after real controller-side masking."""
    if HAS_CONTROLLER_MASKER:
        # Display.display() calls mask_secrets(); callbacks receive mask_object().
        return mask_secrets(json.dumps(result)), mask_object(result)
    # ansible-core <= 2.21 scrubs no_log values inside the module before output.
    return json.dumps(result), result


class HarnessSecretMaskerTest(unittest.TestCase):
    def test_run_module_resets_controller_secret_masker(self):
        if not HAS_CONTROLLER_MASKER:
            self.skipTest("controller secret masker exists on ansible-core >= 2.22 only")
        stale_secret = "FAKE-STALE-SECRET-112233445566"
        register_secrets([stale_secret])
        self.assertNotIn(stale_secret, mask_secrets("echo " + stale_secret))

        mod = _load_module("proxmox_query")
        with mock.patch.object(mod.pvesh, "get", return_value=[]):
            code, _ = run_module(mod, {"query": "cluster/status"})
        self.assertEqual(code, 0)
        self.assertIn(stale_secret, mask_secrets("echo " + stale_secret))


class TokenSecretMaskingTest(unittest.TestCase):
    def setUp(self):
        self.module = _load_module("proxmox_user_token")
        self.secret = "FAKE-TOKEN-SECRET-9f8e7d6c5b4a3210"
        self.created = {"value": self.secret, "full-tokenid": "pveapi@pve!terraform"}
        self.existing = [{"tokenid": "terraform", "privsep": 0, "expire": 0}]

    def test_created_token_secret_masked_without_task_no_log(self):
        with mock.patch.object(self.module.pvesh, "get", side_effect=[[], self.existing]), \
                mock.patch.object(self.module.pvesh, "create", return_value=self.created):
            code, result = run_module(self.module, {
                "userid": "pveapi@pve",
                "tokenid": "terraform",
                "privsep": False,
            })

        self.assertEqual(code, 0, result)
        self.assertTrue(result["changed"])
        # register must keep the real secret on every supported ansible-core.
        self.assertEqual(result["value"], self.secret)

        display_text, callback = controller_output(result)
        if HAS_CONTROLLER_MASKER:
            self.assertNotIn(self.secret, display_text)
            self.assertNotIn(self.secret, json.dumps(callback))
            # A later task echoing the token secret is masked too.
            self.assertNotIn(self.secret, mask_secrets("token is " + self.secret))
        else:
            # Legacy cores have no controller masker for generated secrets:
            # task-level no_log=true is mandatory and must be documented.
            self.assertIn("no_log=true", self.module.DOCUMENTATION)
            self.assertIn("< 2.22", self.module.DOCUMENTATION)

    def test_task_no_log_censors_callback_without_destroying_registered_value(self):
        with mock.patch.object(self.module.pvesh, "get", side_effect=[[], self.existing]), \
                mock.patch.object(self.module.pvesh, "create", return_value=self.created):
            code, result = run_module(self.module, {
                "userid": "pveapi@pve",
                "tokenid": "terraform",
            })

        self.assertEqual(code, 0, result)
        self.assertEqual(result["value"], self.secret)
        task_result = UnifiedTaskResult._from_result_dict(result, source_is_module=True)
        task_result.no_log = True
        censored = task_result.as_result_dict(for_callback=True, censor_callback_result=True)
        self.assertNotIn(self.secret, json.dumps(censored))
        self.assertIn("censored", censored)


class UserPasswordMaskingTest(unittest.TestCase):
    def setUp(self):
        self.module = _load_module("proxmox_user")
        self.password = "FAKE-USER-PW-51a9e2c74b6d43f0"

    def test_password_no_log_spec_and_error_echo_masked(self):
        captured = []
        real_ansible_module = self.module.AnsibleModule

        def capture_module(*args, **kwargs):
            instance = real_ansible_module(*args, **kwargs)
            captured.append(instance)
            return instance

        echo = "rejected password " + self.password
        with mock.patch.object(self.module.pvesh, "get", return_value=None), \
                mock.patch.object(self.module.pvesh, "create", side_effect=shell_error(500, echo)), \
                mock.patch.object(self.module, "AnsibleModule", side_effect=capture_module):
            code, result = run_module(self.module, {
                "name": "ops@pve",
                "password": self.password,
            })

        self.assertEqual(code, 1, result)
        self.assertTrue(result["failed"])
        self.assertIs(captured[0].argument_spec["password"].get("no_log"), True)
        if not HAS_CONTROLLER_MASKER:
            self.assertNotIn(self.password, json.dumps(result))
        display_text, callback = controller_output(result)
        self.assertNotIn(self.password, display_text)
        self.assertNotIn(self.password, json.dumps(callback))

        task_result = UnifiedTaskResult._from_result_dict(result, source_is_module=True)
        task_result.no_log = True
        censored = task_result.as_result_dict(for_callback=True, censor_callback_result=True)
        self.assertNotIn(self.password, json.dumps(censored))
        self.assertIn("censored", censored)


class StorageEncryptionKeyMaskingTest(unittest.TestCase):
    def setUp(self):
        self.module = _load_module("proxmox_storage")
        self.key_hex = "FAKE-PBS-KEY-0123456789abcdef"
        self.compact_key = '{"kdf":"scrypt","data":"' + self.key_hex + '"}'
        self.reformatted_echo = json.dumps({"data": self.key_hex, "kdf": "scrypt"})
        self.params = {
            "name": "pbs1",
            "type": "pbs",
            "content": ["backup"],
            "server": "pbs",
            "username": "u@pbs",
            "datastore": "main",
            "password": "FAKE-PBS-PW-1",
            "encryption_key": self.compact_key,
        }

    def test_json_string_reformatted_error_echo_masked_on_all_cores(self):
        with mock.patch.object(self.module.pvesh, "get", return_value=[]), \
                mock.patch.object(
                    self.module.pvesh, "create",
                    side_effect=shell_error(500, "backend rejected: " + self.reformatted_echo)):
            code, result = run_module(self.module, self.params)

        self.assertEqual(code, 1, result)
        self.assertNotIn(self.key_hex, json.dumps(result))
        display_text, callback = controller_output(result)
        self.assertNotIn(self.key_hex, display_text)
        self.assertNotIn(self.key_hex, json.dumps(callback))
        if HAS_CONTROLLER_MASKER:
            self.assertNotIn("scrypt", display_text)
            self.assertNotIn("scrypt", json.dumps(callback))

    def test_json_string_nested_leaf_reformatted_echo_masked(self):
        nested_key = '{"kdf":{"algo":"scrypt","salt":"' + self.key_hex + '"},"data":"xyz"}'
        echo = 'backend rejected: {"data":"xyz","kdf":{"salt":"' + self.key_hex + '","algo":"scrypt"}}'
        with mock.patch.object(self.module.pvesh, "get", return_value=[]), \
                mock.patch.object(self.module.pvesh, "create", side_effect=shell_error(400, echo)):
            code, result = run_module(self.module, dict(self.params, encryption_key=nested_key))

        self.assertEqual(code, 1, result)
        display_text, callback = controller_output(result)
        self.assertNotIn(self.key_hex, display_text)
        self.assertNotIn(self.key_hex, json.dumps(callback))

    def test_json_string_unicode_escaped_leaf_echo_masked_on_controller(self):
        leaf = "clé-secrète-9988"
        escaped_leaf = json.dumps(leaf)[1:-1]
        key_str = json.dumps({"kdf": "scrypt", "data": leaf})
        echo = 'backend rejected: {"data": "' + escaped_leaf + '", "kdf": "scrypt"}'
        with mock.patch.object(self.module.pvesh, "get", return_value=[]), \
                mock.patch.object(self.module.pvesh, "create", side_effect=shell_error(400, echo)), \
                mock.patch.object(
                    self.module.pvesh, "register_secrets",
                    wraps=self.module.pvesh.register_secrets) as register_mock:
            code, result = run_module(self.module, dict(self.params, encryption_key=key_str))

        self.assertEqual(code, 1, result)
        register_mock.assert_called_once_with(["scrypt", leaf])
        display_text, callback = controller_output(result)
        self.assertNotIn(leaf, display_text)
        self.assertNotIn(escaped_leaf, display_text)
        self.assertNotIn(leaf, callback["msg"])
        self.assertNotIn(escaped_leaf, callback["msg"])

    def test_json_string_sent_verbatim_on_create(self):
        spaced_key = '{ "kdf" : "scrypt", "data" : "' + self.key_hex + '" }'
        with mock.patch.object(self.module.pvesh, "get", return_value=[]), \
                mock.patch.object(self.module.pvesh, "create", return_value=None) as create:
            code, result = run_module(self.module, dict(self.params, encryption_key=spaced_key))

        self.assertEqual(code, 0, result)
        self.assertTrue(result["changed"])
        create.assert_called_once()
        self.assertEqual(create.call_args.kwargs["encryption-key"], spaced_key)

    def test_dict_key_reformatted_error_echo_masked_on_all_cores(self):
        key_dict = {"kdf": "scrypt", "data": self.key_hex}
        with mock.patch.object(self.module.pvesh, "get", return_value=[]), \
                mock.patch.object(
                    self.module.pvesh, "create",
                    side_effect=shell_error(500, "backend rejected: " + self.reformatted_echo)):
            code, result = run_module(self.module, dict(self.params, encryption_key=key_dict))

        self.assertEqual(code, 1, result)
        display_text, callback = controller_output(result)
        self.assertNotIn(self.key_hex, display_text)
        self.assertNotIn(self.key_hex, json.dumps(callback))

    def test_dict_unicode_escaped_leaf_echo_masked_on_all_cores(self):
        leaf = "clé-secrète-9988"
        escaped_leaf = json.dumps(leaf)[1:-1]
        key_dict = {"kdf": "scrypt", "data": leaf}
        for echoed_leaf in (leaf, escaped_leaf):
            echo = 'backend rejected: {"data": "' + echoed_leaf + '", "kdf": "scrypt"}'
            with self.subTest(escaped=echoed_leaf == escaped_leaf), \
                    mock.patch.object(self.module.pvesh, "get", return_value=[]), \
                    mock.patch.object(self.module.pvesh, "create", side_effect=shell_error(400, echo)):
                code, result = run_module(self.module, dict(self.params, encryption_key=key_dict))

            self.assertEqual(code, 1, result)
            self.assertNotIn(leaf, result["msg"])
            self.assertNotIn(escaped_leaf, result["msg"])
            self.assertIn("********", result["msg"])
            display_text, callback = controller_output(result)
            self.assertNotIn(leaf, display_text)
            self.assertNotIn(escaped_leaf, display_text)
            self.assertNotIn(leaf, json.dumps(callback))
            self.assertNotIn(escaped_leaf, json.dumps(callback))


class SingleSegmentIdentifierTest(unittest.TestCase):
    CASES = (
        ("proxmox_user", "name", {"name": "pveapi@pve/token/terraform"}),
        ("proxmox_group", "name", {"name": "admins/users"}),
        ("proxmox_pool", "name", {"name": "mypool/vms"}),
        ("proxmox_role", "name", {"name": "PVEAdmin/privs", "privileges": ["VM.Audit"]}),
        ("proxmox_metric_server", "id", {"id": "influx/extra", "server": "influx"}),
        ("proxmox_storage", "name", {"name": "dir1/extra", "type": "dir", "path": "/tmp", "content": ["iso"]}),
        ("proxmox_user_token", "userid", {"userid": "a@pve/token", "tokenid": "tok"}),
        ("proxmox_user_token", "tokenid", {"userid": "a@pve", "tokenid": "tok/extra"}),
    )

    def test_rejects_slash_and_leading_dash_before_any_pvesh_call(self):
        for module_name, param, base_params in self.CASES:
            mod = _load_module(module_name)
            bad_values = ("-rf", "--help", base_params[param])
            for bad_value in bad_values:
                for state in ("present", "absent"):
                    params = dict(base_params, state=state, **{param: bad_value})
                    with self.subTest(module=module_name, param=param, value=bad_value, state=state), \
                            mock.patch.object(mod.pvesh, "get", return_value=[]) as get_mock, \
                            mock.patch.object(mod.pvesh, "create") as create_mock, \
                            mock.patch.object(mod.pvesh, "set") as set_mock, \
                            mock.patch.object(mod.pvesh, "delete") as delete_mock:
                        code, result = run_module(mod, params)
                        self.assertEqual(code, 1, result)
                        self.assertTrue(result["failed"])
                        self.assertIn(param, result["msg"])
                        for transport in (get_mock, create_mock, set_mock, delete_mock):
                            transport.assert_not_called()

    def test_legitimate_slashes_in_acl_path_and_storage_pool_still_allowed(self):
        acl = _load_module("proxmox_acl")
        with mock.patch.object(acl.pvesh, "get", return_value=[]), \
                mock.patch.object(acl.pvesh, "set") as set_mock:
            code, result = run_module(acl, {
                "path": "/vms/100",
                "roles": ["PVEVMAdmin"],
                "users": ["pveapi@pve"],
            })
        self.assertEqual(code, 0, result)
        self.assertEqual(set_mock.call_args.kwargs["path"], "/vms/100")

        storage = _load_module("proxmox_storage")
        with mock.patch.object(storage.pvesh, "get", return_value=[]), \
                mock.patch.object(storage.pvesh, "create") as create_mock:
            code, result = run_module(storage, {
                "name": "zfs1",
                "type": "zfspool",
                "pool": "rpool/data",
                "content": ["images"],
            })
        self.assertEqual(code, 0, result)
        self.assertEqual(create_mock.call_args.kwargs["pool"], "rpool/data")


class CliOptionInjectionTest(unittest.TestCase):
    def test_proxmox_query_rejects_empty_or_option_like_query(self):
        mod = _load_module("proxmox_query")
        for query in ("", "/", "///", "--help", "-rf", "/--help", "/-x/"):
            with self.subTest(query=query), \
                    mock.patch.object(mod.pvesh, "get", return_value=[]) as get_mock:
                code, result = run_module(mod, {"query": query})
                self.assertEqual(code, 1, result)
                get_mock.assert_not_called()

    def test_proxmox_query_uses_normalized_query(self):
        mod = _load_module("proxmox_query")
        with mock.patch.object(mod.pvesh, "get", return_value=[{"id": "pve1"}]) as get_mock:
            code, result = run_module(mod, {"query": "/cluster/status/"})
        self.assertEqual(code, 0, result)
        self.assertEqual(result["response"], [{"id": "pve1"}])
        get_mock.assert_called_once_with("cluster/status")

    def test_pve_ceph_volume_rejects_option_like_arguments_before_exec(self):
        mod = _load_module("pve_ceph_volume")
        for params in (
                {"cluster": "--version"},
                {"data": "--help"},
                {"data_vg": "-rf"},
                {"data": "osd", "data_vg": "--help"}):
            with self.subTest(params=params), \
                    mock.patch.object(mod.AnsibleModule, "run_command", return_value=(0, "{}", "")) as rc_mock:
                code, result = run_module(mod, params)
                self.assertEqual(code, 1, result)
                rc_mock.assert_not_called()

    def test_pve_ceph_volume_valid_argv_preserved(self):
        mod = _load_module("pve_ceph_volume")
        with mock.patch.object(mod.AnsibleModule, "run_command", return_value=(0, "{}", "")) as rc_mock:
            code, result = run_module(mod, {"cluster": "ceph", "data": "osd", "data_vg": "vg0"})
        self.assertEqual(code, 0, result)
        rc_mock.assert_called_once_with(
            ["ceph-volume", "--cluster", "ceph", "lvm", "list", "vg0/osd", "--format=json"],
            data=None,
            binary_data=False,
        )


if __name__ == "__main__":
    unittest.main()
