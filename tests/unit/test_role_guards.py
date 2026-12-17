"""Static and localhost runtime checks for role guards (R-F10, R-F11, R-F12)."""

import ast
import json
import os
import shutil
import stat
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
ROLES = REPO_ROOT / "roles"
ANSIBLE_PLAYBOOK = Path(sys.executable).with_name("ansible-playbook")
OPENSSL = "/usr/bin/openssl"

try:
    import yaml
except ImportError:
    yaml = None

try:
    from ansible import constants as ansible_constants
    from ansible.parsing.dataloader import DataLoader
    from ansible.template import Templar, trust_as_template
except ImportError:
    ansible_constants = None
    DataLoader = Templar = trust_as_template = None

FAKE_MODPROBE_MODULE = '''"""Hermetic stand-in for community.general.modprobe (never touches the host kernel)."""
import os
from ansible.module_utils.basic import AnsibleModule

module = AnsibleModule(
    argument_spec={
        "name": {"type": "str", "required": True},
        "state": {"type": "str", "default": "present", "choices": ["absent", "present"]},
        "params": {"type": "str", "default": ""},
    },
    supports_check_mode=True,
)
name = module.params["name"]
state = module.params["state"]
params = module.params["params"]
with open("/proc/modules", encoding="utf-8") as fh:
    loaded = any(line.startswith(name.replace("-", "_") + " ") for line in fh)
if state == "present" or loaded:
    with open(os.environ["FAKE_MODPROBE_LOG"], "a", encoding="utf-8") as fh:
        fh.write(" ".join(part for part in (state, name, params) if part) + "\\n")
if state == "present" and (name == "none" or name.startswith("bogus")):
    module.fail_json(msg="modprobe: FATAL: Module %s not found." % name)
module.exit_json(changed=state == "present")
'''

FAKE_TOOL = '''#!/usr/bin/env bash
echo "$0 $@" >> "$FAKE_TOOL_LOG"
exit 0
'''

STORAGE_PVESH_MOCK = '''"""Check-mode/runtime wrapper delegating to the real proxmox_storage module."""
import importlib.util
import json
import os

from ansible_collections.thystips.proxmox.plugins.module_utils import pvesh

_spec = importlib.util.spec_from_file_location("_real_proxmox_storage", {module_path!r})
_real = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_real)


def _log(op, resource, params):
    with open(os.environ["FAKE_PVESH_LOG"], "a", encoding="utf-8") as fh:
        fh.write(json.dumps({{"op": op, "resource": resource, "params": params}}) + "\\n")


pvesh.get = lambda resource: json.loads(os.environ.get("FAKE_PVESH_GET", "[]"))
pvesh.create = lambda resource, **kw: _log("create", resource, kw)
pvesh.set = lambda resource, **kw: _log("set", resource, kw)
pvesh.delete = lambda resource: _log("delete", resource, {{}})

if __name__ == "__main__":
    _real.main()
'''


def _walk_tasks(tasks):
    for task in tasks:
        yield task
        for section in ("block", "always", "rescue"):
            if section in task:
                yield from _walk_tasks(task[section])


def _rewrite_tmp(value, replacements):
    """Redirect absolute host paths to /tmp and drop root-only owner/group for unprivileged runs."""
    if isinstance(value, dict):
        return {
            key: _rewrite_tmp(item, replacements)
            for key, item in value.items()
            if key not in ("owner", "group")
        }
    if isinstance(value, list):
        return [_rewrite_tmp(item, replacements) for item in value]
    if isinstance(value, str):
        for old, new in replacements.items():
            value = value.replace(old, new)
        return value
    return value


def _eval_when(templar, when, variables):
    conditions = when if isinstance(when, list) else [when]
    scoped = templar.copy_with_new_env(available_variables=variables)
    return all(scoped.evaluate_conditional(trust_as_template(cond)) for cond in conditions)


@unittest.skipIf(yaml is None or Templar is None, "PyYAML and ansible-core are required")
class RoleGuardsTest(unittest.TestCase):
    def setUp(self):
        if not ANSIBLE_PLAYBOOK.is_file():
            self.skipTest("ansible-playbook binary not available in the active Python environment")
        self._tmp = tempfile.TemporaryDirectory(prefix="rgt-", dir="/tmp")
        self.addCleanup(self._tmp.cleanup)
        self.workdir = Path(self._tmp.name)
        self.bin_dir = self.workdir / "bin"
        self.bin_dir.mkdir()
        self.templar = Templar(loader=DataLoader())

    def write_bin(self, name, content):
        path = self.bin_dir / name
        path.write_text(content, encoding="utf-8")
        path.chmod(0o755)
        return path

    def make_skeleton(self, roles, replacements=None, storage_mock=False, mock_modprobe=False):
        """Copy roles into a /tmp collection tree so include_role never touches host /etc."""
        colls_root = self.workdir / "colls" / "ansible_collections"
        coll = colls_root / "thystips" / "proxmox"
        coll.mkdir(parents=True, exist_ok=True)
        shutil.copy2(REPO_ROOT / "galaxy.yml", coll / "galaxy.yml")
        for role in roles:
            dst = coll / "roles" / role
            shutil.copytree(ROLES / role, dst, ignore=shutil.ignore_patterns("__pycache__"))
            if replacements:
                for task_file in (dst / "tasks").glob("*.yml"):
                    data = _rewrite_tmp(
                        yaml.safe_load(task_file.read_text(encoding="utf-8")), replacements
                    )
                    task_file.write_text(yaml.safe_dump(data, sort_keys=False), encoding="utf-8")
        if mock_modprobe:
            modprobe_dir = colls_root / "community" / "general" / "plugins" / "modules"
            modprobe_dir.mkdir(parents=True, exist_ok=True)
            (modprobe_dir / "modprobe.py").write_text(FAKE_MODPROBE_MODULE, encoding="utf-8")
        if storage_mock:
            module_utils = coll / "plugins" / "module_utils"
            module_utils.mkdir(parents=True, exist_ok=True)
            shutil.copy2(
                REPO_ROOT / "plugins" / "module_utils" / "pvesh.py",
                module_utils / "pvesh.py",
            )
            modules = coll / "plugins" / "modules"
            modules.mkdir(parents=True, exist_ok=True)
            (modules / "proxmox_storage.py").write_text(
                STORAGE_PVESH_MOCK.format(
                    module_path=str(REPO_ROOT / "plugins" / "modules" / "proxmox_storage.py")
                ),
                encoding="utf-8",
            )
        return coll

    def run_play(self, tasks, variables=None, extra_args=(), extra_env=None, handlers=None, collections=None):
        play = [{
            "hosts": "localhost",
            "connection": "local",
            "gather_facts": False,
            "vars": {
                "ansible_python_interpreter": sys.executable,
                **(variables or {}),
            },
            "tasks": tasks,
        }]
        if handlers:
            play[0]["handlers"] = handlers
        playbook = self.workdir / "play.yml"
        playbook.write_text(yaml.safe_dump(play, sort_keys=False), encoding="utf-8")
        env = {
            **os.environ,
            "PATH": str(self.bin_dir) + os.pathsep + os.environ.get("PATH", "/usr/bin:/bin"),
            "ANSIBLE_LOCAL_TEMP": str(self.workdir / "local_tmp"),
            "ANSIBLE_REMOTE_TMP": str(self.workdir / "remote_tmp"),
            "TMPDIR": str(self.workdir / "tmp"),
            "ANSIBLE_NOCOLOR": "1",
            "ANSIBLE_RETRY_FILES_ENABLED": "0",
            "ANSIBLE_LOCALHOST_WARNING": "false",
            "ANSIBLE_INVENTORY_UNPARSED_WARNING": "false",
            **(extra_env or {}),
        }
        if collections is not None:
            paths = [str(collections), *(str(p) for p in ansible_constants.COLLECTIONS_PATHS)]
            env["ANSIBLE_COLLECTIONS_PATH"] = os.pathsep.join(dict.fromkeys(paths))
        proc = subprocess.run(
            [str(ANSIBLE_PLAYBOOK), "-i", "localhost,", *extra_args, str(playbook)],
            cwd=self.workdir,
            env=env,
            capture_output=True,
            text=True,
            check=False,
        )
        return proc.returncode, proc.stdout + proc.stderr

    def include_role_task(self, role, tasks_from=None):
        task = {"name": "Include %s" % role, "ansible.builtin.include_role": {"name": "thystips.proxmox.%s" % role}}
        if tasks_from:
            task["ansible.builtin.include_role"]["tasks_from"] = tasks_from
        return task

    def test_pcie_standalone_guard_static(self):
        tasks = yaml.safe_load((ROLES / "pcie" / "tasks" / "main.yml").read_text(encoding="utf-8"))
        self.assertEqual(tasks[0].get("ansible.builtin.meta"), "end_role")
        for value, expected in ((False, True), ("false", True), (None, True), (True, False), ("true", False)):
            with self.subTest(value=value):
                self.assertEqual(
                    _eval_when(self.templar, tasks[0]["when"], {"pve_pcie_passthrough_enabled": value}),
                    expected,
                )
        self.assertTrue(_eval_when(self.templar, tasks[0]["when"], {}))

    def test_ssl_standalone_guard_static(self):
        tasks = yaml.safe_load((ROLES / "ssl" / "tasks" / "main.yml").read_text(encoding="utf-8"))
        self.assertEqual(tasks[0].get("ansible.builtin.meta"), "end_role")
        missing = object()
        for key, cert, expected in (
            (missing, missing, True),
            ("", "cert", True),
            ("key", "", True),
            ("", "", True),
            (None, "cert", True),
            ("key", None, True),
            (missing, "cert", True),
            ("key", missing, True),
            ("key", "cert", False),
        ):
            with self.subTest(key=key, cert=cert):
                variables = {}
                if key is not missing:
                    variables["pve_ssl_private_key"] = key
                if cert is not missing:
                    variables["pve_ssl_certificate"] = cert
                self.assertEqual(_eval_when(self.templar, tasks[0]["when"], variables), expected)

        names = [task["name"] for task in tasks]
        self.assertIn("Copy PVE SSL certificate chain and key to /etc/ssl", names)
        self.assertIn("Verify PVE SSL private key matches the certificate", names)
        self.assertIn("Install PVE SSL certificate chain and key", names)
        self.assertLess(
            names.index("Verify PVE SSL private key matches the certificate"),
            names.index("Install PVE SSL certificate chain and key"),
        )

    def test_pcie_standalone_role_runtime(self):
        etc = self.workdir / "etc"
        (etc / "default").mkdir(parents=True)
        (etc / "modprobe.d").mkdir()
        (etc / "default" / "grub").write_text('GRUB_CMDLINE_LINUX=""\n', encoding="utf-8")
        (etc / "modules").write_text("# modules\n", encoding="utf-8")
        tool_log = self.workdir / "pcie-tools.log"
        self.write_bin("update-grub", FAKE_TOOL)
        self.write_bin("update-initramfs", FAKE_TOOL)
        coll = self.make_skeleton(
            ["pcie"],
            {"/etc/default/grub": str(etc / "default" / "grub"),
             "/etc/modprobe.d": str(etc / "modprobe.d"),
             "/etc/modules": str(etc / "modules")},
        )
        env = {"FAKE_TOOL_LOG": str(tool_log)}
        task = self.include_role_task("pcie")

        for extra_vars in ({}, {"pve_pcie_passthrough_enabled": False}, {"pve_pcie_passthrough_enabled": "false"}):
            with self.subTest(disabled=extra_vars):
                rc, out = self.run_play(
                    [task],
                    {"ansible_facts": {"processor": ["GenuineIntel"]},
                     "pve_iommu_unsafe_interrupts": True,
                     "pve_pcie_report_msrs": False,
                     **extra_vars},
                    extra_env=env,
                    collections=coll.parents[2],
                )
                self.assertEqual(rc, 0, out)
                self.assertIn("changed=0", out)
                self.assertEqual((etc / "default" / "grub").read_text(encoding="utf-8"), 'GRUB_CMDLINE_LINUX=""\n')
                self.assertEqual((etc / "modules").read_text(encoding="utf-8"), "# modules\n")
                self.assertEqual(list((etc / "modprobe.d").iterdir()), [])
                self.assertFalse(tool_log.exists())

        rc, out = self.run_play(
            [task],
            {"pve_pcie_passthrough_enabled": True,
             "pve_pci_device_ids": [{"id": "10de:1234"}],
             "ansible_facts": {"processor": ["GenuineIntel"]}},
            extra_env=env,
            collections=coll.parents[2],
        )
        self.assertEqual(rc, 0, out)
        self.assertNotIn("changed=0", out)
        self.assertIn("vfio-pci.ids=10de:1234", (etc / "default" / "grub").read_text(encoding="utf-8"))
        self.assertIn("vfio_pci", (etc / "modules").read_text(encoding="utf-8"))
        self.assertTrue((etc / "modprobe.d" / "vfio.conf").is_file())
        calls = tool_log.read_text(encoding="utf-8")
        self.assertIn("update-grub", calls)
        self.assertIn("update-initramfs", calls)

    def _make_ssl_pair(self, name):
        key = self.workdir / ("%s.key" % name)
        cert = self.workdir / ("%s.pem" % name)
        subprocess.run(
            [OPENSSL, "req", "-x509", "-newkey", "ec", "-pkeyopt", "ec_paramgen_curve:prime256v1",
             "-nodes", "-days", "1", "-subj", "/CN=%s.invalid" % name,
             "-keyout", str(key), "-out", str(cert)],
            check=True,
            capture_output=True,
        )
        return key.read_text(encoding="utf-8"), cert.read_text(encoding="utf-8")

    def test_ssl_standalone_role_runtime(self):
        stage = self.workdir / "etc-ssl"
        local = self.workdir / "pve-local"
        stage.mkdir()
        local.mkdir()
        coll = self.make_skeleton(["ssl"], {"/etc/ssl": str(stage), "/etc/pve/local": str(local)})
        task = self.include_role_task("ssl")
        key_a, cert_a = self._make_ssl_pair("guard")

        for extra_vars in (
            {},
            {"pve_ssl_private_key": key_a},
            {"pve_ssl_certificate": cert_a},
            {"pve_ssl_private_key": "", "pve_ssl_certificate": cert_a},
            {"pve_ssl_private_key": key_a, "pve_ssl_certificate": ""},
            {"pve_ssl_private_key": None, "pve_ssl_certificate": cert_a},
        ):
            with self.subTest(disabled=list(extra_vars)):
                rc, out = self.run_play([task], {"pve_no_log": True, **extra_vars}, collections=coll.parents[2])
                self.assertEqual(rc, 0, out)
                self.assertIn("changed=0", out)
                self.assertEqual(list(stage.iterdir()), [])
                self.assertEqual(list(local.iterdir()), [])

        rc, out = self.run_play(
            [task],
            {"pve_no_log": True, "pve_ssl_private_key": key_a, "pve_ssl_certificate": cert_a},
            ("--check",),
            collections=coll.parents[2],
        )
        self.assertEqual(rc, 0, out)
        self.assertNotIn("changed=0", out)
        self.assertEqual(list(stage.iterdir()), [])
        self.assertEqual(list(local.iterdir()), [])

        # Real pair install + PR25 validation/idempotence via rewritten task list and a local handler.
        handler_marker = self.workdir / "pveproxy-restarted"
        handlers = [{
            "name": "Restart pveproxy",
            "ansible.builtin.file": {"path": str(handler_marker), "state": "touch"},
        }]
        raw_tasks = yaml.safe_load((ROLES / "ssl" / "tasks" / "main.yml").read_text(encoding="utf-8"))
        tasks = _rewrite_tmp(raw_tasks, {"/etc/ssl": str(stage), "/etc/pve/local": str(local)})[1:]
        variables = {"pve_no_log": True, "pve_ssl_private_key": key_a, "pve_ssl_certificate": cert_a}
        rc, out = self.run_play(tasks, variables, handlers=handlers)
        self.assertEqual(rc, 0, out)
        self.assertTrue(handler_marker.exists())
        for folder in (stage, local):
            self.assertEqual((folder / "pveproxy-ssl.key").read_text(encoding="utf-8"), key_a)
            self.assertEqual((folder / "pveproxy-ssl.pem").read_text(encoding="utf-8"), cert_a)
            self.assertEqual(stat.S_IMODE((folder / "pveproxy-ssl.key").stat().st_mode), 0o640)

        handler_marker.unlink()
        rc, out = self.run_play(tasks, variables, handlers=handlers)
        self.assertEqual(rc, 0, out)
        self.assertIn("changed=0", out)
        self.assertFalse(handler_marker.exists())

        key_b, _ = self._make_ssl_pair("other")
        rc, out = self.run_play(tasks, {**variables, "pve_ssl_private_key": key_b}, handlers=handlers)
        self.assertNotEqual(rc, 0, out)
        self.assertEqual((local / "pveproxy-ssl.key").read_text(encoding="utf-8"), key_a)
        self.assertFalse(handler_marker.exists())

    def test_watchdog_allowlist_static(self):
        tasks = yaml.safe_load((ROLES / "kernel" / "tasks" / "kernel_module_cleanup.yml").read_text(encoding="utf-8"))
        self.assertIn("ansible.builtin.assert", tasks[0], "watchdog must be validated before any write")
        check = tasks[0]["ansible.builtin.assert"]["that"]
        for value, expected in (
            ("none", True), ("None", True), (None, True),
            ("softdog", True), ("ipmi", True), ("i6300esb", True), ("iTCO_wdt", True),
            ("bogus", False), ("IPMI", False), ("Softdog", False), ("iTCO", False),
            ("", False), (123, False), (True, False), ([], False), ("__missing__", False),
        ):
            with self.subTest(value=value):
                variables = {} if value == "__missing__" else {"pve_watchdog": value}
                self.assertEqual(_eval_when(self.templar, check, variables), expected, tasks[0])

    def test_watchdog_cleanup_runtime(self):
        etc = self.workdir / "etc"
        for sub in ("default", "modprobe.d", "modules-load.d"):
            (etc / sub).mkdir(parents=True)
        (etc / "default" / "grub").write_text('GRUB_CMDLINE_LINUX="$GRUB_CMDLINE_LINUX nmi_watchdog=0"\n', encoding="utf-8")
        (etc / "modules").write_text("# modules\n", encoding="utf-8")
        modprobe_log = self.workdir / "modprobe.log"
        coll = self.make_skeleton([], mock_modprobe=True)
        env = {"FAKE_MODPROBE_LOG": str(modprobe_log)}
        handlers = [
            {"name": "Restart watchdog-mux", "ansible.builtin.file": {"path": str(self.workdir / "wd-restarted"), "state": "touch"}},
            {"name": "Update GRUB", "ansible.builtin.file": {"path": str(self.workdir / "grub-updated"), "state": "touch"}},
            {"name": "Update initramfs", "ansible.builtin.file": {"path": str(self.workdir / "initramfs-updated"), "state": "touch"}},
        ]
        replacements = {
            "/etc/default/grub": str(etc / "default" / "grub"),
            "/etc/default/pve-ha-manager": str(etc / "default" / "pve-ha-manager"),
            "/etc/modprobe.d": str(etc / "modprobe.d"),
            "/etc/modules-load.d": str(etc / "modules-load.d"),
            "/etc/modules": str(etc / "modules"),
        }
        cleanup_tasks = _rewrite_tmp(
            yaml.safe_load((ROLES / "kernel" / "tasks" / "kernel_module_cleanup.yml").read_text(encoding="utf-8")),
            replacements,
        )
        raw_ipmi = yaml.safe_load((ROLES / "kernel" / "tasks" / "ipmi_watchdog.yml").read_text(encoding="utf-8"))
        disable_nmi = yaml.safe_load((ROLES / "kernel" / "tasks" / "disable_nmi_watchdog.yml").read_text(encoding="utf-8"))
        expanded_ipmi = []
        for ipmi_task in raw_ipmi:
            if ipmi_task.get("ansible.builtin.import_tasks") == "disable_nmi_watchdog.yml":
                expanded_ipmi.extend(disable_nmi)
            else:
                expanded_ipmi.append(ipmi_task)
        ipmi_tasks = _rewrite_tmp(expanded_ipmi, replacements)
        defaults = yaml.safe_load((ROLES / "kernel" / "defaults" / "main.yml").read_text(encoding="utf-8"))
        ha_file = etc / "default" / "pve-ha-manager"

        def modprobe_calls():
            return modprobe_log.read_text(encoding="utf-8").splitlines() if modprobe_log.exists() else []

        rc, out = self.run_play(cleanup_tasks, defaults, handlers=handlers, extra_env=env, collections=coll.parents[2])
        self.assertEqual(rc, 0, out)
        self.assertEqual(modprobe_calls(), [], "pve_watchdog=none must not modprobe softdog or none")
        self.assertEqual(ha_file.read_text(encoding="utf-8"), "WATCHDOG_MODULE=none")

        for driver in ("softdog", "i6300esb", "iTCO_wdt"):
            with self.subTest(driver=driver):
                modprobe_log.unlink(missing_ok=True)
                ha_file.unlink(missing_ok=True)
                rc, out = self.run_play(
                    cleanup_tasks, {**defaults, "pve_watchdog": driver},
                    handlers=handlers, extra_env=env, collections=coll.parents[2],
                )
                self.assertEqual(rc, 0, out)
                self.assertEqual(modprobe_calls(), ["present %s" % driver])
                self.assertEqual(ha_file.read_text(encoding="utf-8"), "WATCHDOG_MODULE=%s" % driver)

        # ipmi still runs ipmi_watchdog.yml and is left untouched by cleanup.
        modprobe_log.unlink(missing_ok=True)
        ha_file.unlink(missing_ok=True)
        rc, out = self.run_play(
            [*ipmi_tasks, *cleanup_tasks], {**defaults, "pve_watchdog": "ipmi"},
            handlers=handlers, extra_env=env, collections=coll.parents[2],
        )
        self.assertEqual(rc, 0, out)
        self.assertEqual(modprobe_calls(), ["present ipmi_watchdog action=power_cycle timeout=10 panic_wdt_timeout=10"])
        self.assertEqual(ha_file.read_text(encoding="utf-8"), "WATCHDOG_MODULE=ipmi_watchdog")

        # Unknown driver fails before any write (zfs.conf preserved, no modprobe, no HA/GRUB write).
        modprobe_log.unlink(missing_ok=True)
        ha_file.unlink(missing_ok=True)
        zfs_conf = etc / "modprobe.d" / "zfs.conf"
        zfs_conf.write_text("options zfs\n", encoding="utf-8")
        grub_before = (etc / "default" / "grub").read_text(encoding="utf-8")
        rc, out = self.run_play(
            cleanup_tasks, {**defaults, "pve_watchdog": "bogus"},
            handlers=handlers, extra_env=env, collections=coll.parents[2],
        )
        self.assertNotEqual(rc, 0, out)
        self.assertIn("Unsupported pve_watchdog", out)
        self.assertEqual(modprobe_calls(), [])
        self.assertFalse(ha_file.exists())
        self.assertTrue(zfs_conf.exists())
        self.assertEqual((etc / "default" / "grub").read_text(encoding="utf-8"), grub_before)

    def test_storage_role_module_option_parity(self):
        tree = ast.parse((REPO_ROOT / "plugins" / "modules" / "proxmox_storage.py").read_text(encoding="utf-8"))
        module_args = None
        for node in ast.walk(tree):
            if isinstance(node, ast.Assign) and any(isinstance(t, ast.Name) and t.id == "module_args" for t in node.targets):
                module_args = {kw.arg for kw in node.value.keywords}
        self.assertIsNotNone(module_args)

        task = next(
            t for t in yaml.safe_load((ROLES / "pve" / "tasks" / "storage.yml").read_text(encoding="utf-8"))
            if t["name"] == "Configure Proxmox Storage"
        )
        role_args = task["thystips.proxmox.proxmox_storage"]
        self.assertEqual(set(role_args), module_args)
        self.assertEqual(role_args["prune_backups"], "{{ item.prune_backups | default(omit) }}")
        self.assertEqual(role_args["master_pubkey"], "{{ item.master_pubkey | default(omit) }}")

    def test_storage_role_effective_call_check_mode(self):
        coll = self.make_skeleton(["pve"], storage_mock=True)
        pvesh_log = self.workdir / "pvesh-calls.jsonl"
        env = {"FAKE_PVESH_LOG": str(pvesh_log)}
        base_storage = {
            "name": "pbs1",
            "type": "pbs",
            "server": "pbs.invalid",
            "username": "backup@pbs",
            "password": "fake-secret",
            "datastore": "store1",
            "content": ["backup"],
        }
        existing = [{
            "storage": "pbs1",
            "type": "pbs",
            "server": "pbs.invalid",
            "username": "backup@pbs",
            "content": "backup",
            "datastore": "store1",
            "disable": 0,
        }]
        task = self.include_role_task("pve", tasks_from="storage.yml")
        retention = [{"option": "keep-last", "value": 3}, {"option": "keep-daily", "value": 7}]
        pubkey = "ssh-rsa AAAAFakeKeyForUnitTestsOnly"

        # 1. Existing storage without retention/master key: check mode previews both new fields.
        env["FAKE_PVESH_GET"] = json.dumps(existing)
        rc, out = self.run_play(
            [task],
            {"pve_no_log": False, "pve_storages": [{**base_storage, "encryption_key": "autogen",
                                                    "prune_backups": retention, "master_pubkey": pubkey}]},
            ("--check", "-v"),
            extra_env=env,
            collections=coll.parents[2],
        )
        self.assertEqual(rc, 0, out)
        self.assertIn("prune-backups", out)
        self.assertIn("master-pubkey", out)
        self.assertIn("changed=1", out)
        self.assertFalse(pvesh_log.exists(), "check mode must not call pvesh set")

        # 2. Real run (mocked transport) forwards both options as PVE API arguments.
        rc, out = self.run_play(
            [task],
            {"pve_no_log": False, "pve_storages": [{**base_storage, "encryption_key": "autogen",
                                                    "prune_backups": retention, "master_pubkey": pubkey}]},
            extra_env=env,
            collections=coll.parents[2],
        )
        self.assertEqual(rc, 0, out)
        calls = [json.loads(line) for line in pvesh_log.read_text(encoding="utf-8").splitlines()]
        set_calls = [c for c in calls if c["op"] == "set"]
        self.assertEqual(len(set_calls), 1, calls)
        self.assertEqual(set_calls[0]["resource"], "storage/pbs1")
        self.assertEqual(set_calls[0]["params"]["prune-backups"], "keep-last=3,keep-daily=7")
        self.assertEqual(set_calls[0]["params"]["master-pubkey"], pubkey)

        # 3. Omitting both keys in pve_storages leaves existing PVE values untouched (default(omit)).
        pvesh_log.unlink()
        env["FAKE_PVESH_GET"] = json.dumps([{
            **existing[0], "prune-backups": "keep-last=3,keep-daily=7", "master-pubkey": pubkey,
        }])
        rc, out = self.run_play(
            [task],
            {"pve_no_log": False, "pve_storages": [base_storage]},
            ("--check", "-v"),
            extra_env=env,
            collections=coll.parents[2],
        )
        self.assertEqual(rc, 0, out)
        self.assertIn("changed=0", out)
        self.assertFalse(pvesh_log.exists())


if __name__ == "__main__":
    unittest.main()
