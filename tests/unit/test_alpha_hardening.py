"""Targeted checks for alpha hardening: secret masking and cluster conditions."""

import importlib.util
import re
import sys
import types
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
MODULE_PATH = REPO_ROOT / "plugins" / "modules" / "proxmox_metric_server.py"
TASKS_DIR = REPO_ROOT / "roles" / "pve" / "tasks"
NO_LOG = "{{ pve_no_log }}"
CLUSTER_WHEN = (
    "not pve_cluster_enabled | bool or "
    "(pve_cluster_enabled | bool and inventory_hostname == _init_node)"
)

try:
    import yaml
except ImportError:
    yaml = None


class _CapturedSpec(Exception):
    """Stop main() right after AnsibleModule receives its argument_spec."""


def _capture_metric_server_spec():
    captured = {}

    class FakeAnsibleModule:
        def __init__(self, argument_spec, **_kwargs):
            captured["spec"] = argument_spec
            raise _CapturedSpec()

    stubs = {
        "ansible": {},
        "ansible.module_utils": {},
        "ansible.module_utils.basic": {"AnsibleModule": FakeAnsibleModule},
        "ansible.module_utils._text": {"to_text": lambda value: value},
        "ansible_collections": {},
        "ansible_collections.thystips": {},
        "ansible_collections.thystips.proxmox": {},
        "ansible_collections.thystips.proxmox.plugins": {},
        "ansible_collections.thystips.proxmox.plugins.module_utils": {},
        "ansible_collections.thystips.proxmox.plugins.module_utils.pvesh": {
            "ProxmoxShellError": Exception,
        },
    }
    saved = {name: sys.modules.get(name) for name in stubs}
    try:
        for name, attrs in stubs.items():
            stub = types.ModuleType(name)
            for key, value in attrs.items():
                setattr(stub, key, value)
            sys.modules[name] = stub
        spec = importlib.util.spec_from_file_location(
            "proxmox_metric_server", MODULE_PATH
        )
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        try:
            module.main()
        except _CapturedSpec:
            pass
    finally:
        for name, previous in saved.items():
            if previous is None:
                sys.modules.pop(name, None)
            else:
                sys.modules[name] = previous
    return captured["spec"]


def _load_tasks(path):
    text = path.read_text(encoding="utf-8")
    if yaml is not None:
        return {task["name"]: task for task in yaml.safe_load(text)}
    tasks = {}
    for block in re.split(r"(?m)^(?=- name: )", text):
        match = re.match(r"- name: (.+)", block)
        if match:
            tasks[match.group(1).strip()] = block
    return tasks


def _has_no_log(task):
    if isinstance(task, dict):
        return task.get("no_log") == NO_LOG
    return 'no_log: "%s"' % NO_LOG in task


def _when_text(task):
    if isinstance(task, dict):
        when = task.get("when", [])
        return " ".join(when if isinstance(when, list) else [when])
    match = re.search(r"(?ms)^  when:.*", task)
    return " ".join(match.group(0).split()) if match else ""


class AlphaHardeningTest(unittest.TestCase):
    def test_metric_server_token_is_no_log(self):
        spec = _capture_metric_server_spec()
        self.assertIs(spec["token"].get("no_log"), True)

    def test_realm_secret_tasks_are_no_log(self):
        for filename, names in (
            (
                "realms_config.yml",
                (
                    "Configure domains.cfg",
                    "Ensure ldap-based realm secret files exists",
                    "Update ldap-based realm secret files",
                ),
            ),
            (
                "realms.yml",
                (
                    "Sync ldap-based realms",
                ),
            ),
        ):
            tasks = _load_tasks(TASKS_DIR / filename)
            for name in names:
                with self.subTest(file=filename, task=name):
                    self.assertTrue(_has_no_log(tasks[name]))
            text = (TASKS_DIR / filename).read_text(encoding="utf-8")
            self.assertNotIn("pve_ldap_realms_with_", text)

    def test_metric_server_task_is_no_log(self):
        tasks = _load_tasks(TASKS_DIR / "metrics.yml")
        self.assertTrue(_has_no_log(tasks["Add metric servers"]))

    def test_access_pools_and_groups_filter_cluster_enabled_bool(self):
        tasks = _load_tasks(TASKS_DIR / "access.yml")
        for name in ("Configure Proxmox pools", "Configure Proxmox groups"):
            with self.subTest(task=name):
                self.assertIn(CLUSTER_WHEN, _when_text(tasks[name]))
        self.assertNotIn("not pve_cluster_enabled or", (TASKS_DIR / "access.yml").read_text())

    def test_realm_includes_use_elected_init_node(self):
        for filename, name in (
            ("main.yml", "Configure PVE authentication realms"),
            ("main.yml", "Sync PVE authentication realms"),
            ("realms.yml", "Sync ldap-based realms"),
        ):
            with self.subTest(task=name):
                when = _when_text(_load_tasks(TASKS_DIR / filename)[name])
                self.assertIn(CLUSTER_WHEN, when)
                self.assertNotIn("groups[pve_group][0]", when)
                if filename == "main.yml":
                    self.assertIn("pve_domains_cfg | length > 0", when)


if __name__ == "__main__":
    unittest.main()
