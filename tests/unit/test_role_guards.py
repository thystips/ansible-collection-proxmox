"""Static and localhost runtime checks for role guards (R-F10, R-F11, R-F12)."""

import ast
import json
import os
import re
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
loaded_file = os.environ.get("FAKE_MODPROBE_LOADED")
if loaded_file:
    with open(loaded_file, encoding="utf-8") as fh:
        loaded = name in fh.read().splitlines()
else:
    with open("/proc/modules", encoding="utf-8") as fh:
        loaded = any(line.startswith(name.replace("-", "_") + " ") for line in fh)
if state == "present" or loaded:
    with open(os.environ["FAKE_MODPROBE_LOG"], "a", encoding="utf-8") as fh:
        fh.write(" ".join(part for part in (state, name, params) if part) + "\\n")
    if os.environ.get("FAKE_ORDER_LOG"):
        with open(os.environ["FAKE_ORDER_LOG"], "a", encoding="utf-8") as fh:
            fh.write("modprobe %s %s\\n" % (state, name))
if state == "present" and (name == "none" or name.startswith("bogus")):
    module.fail_json(msg="modprobe: FATAL: Module %s not found." % name)
if loaded_file and not module.check_mode:
    with open(loaded_file, encoding="utf-8") as fh:
        modules = set(fh.read().splitlines())
    if state == "present":
        modules.add(name)
    else:
        modules.discard(name)
    with open(loaded_file, "w", encoding="utf-8") as fh:
        fh.write("".join("%s\\n" % mod for mod in sorted(modules)))
changed = ((state == "present" and not loaded) or (state == "absent" and loaded)) if loaded_file else (state == "present")
module.exit_json(changed=changed)
'''

FAKE_SERVICE_MODULE = '''"""Hermetic stand-in for ansible.builtin.service (never calls systemctl/service)."""
import json
import os
from ansible.module_utils.basic import AnsibleModule

module = AnsibleModule(
    argument_spec={
        "name": {"type": "str", "required": True},
        "state": {"type": "str", "choices": ["started", "stopped", "restarted", "reloaded"]},
        "enabled": {"type": "bool"},
    },
    supports_check_mode=True,
)
name = module.params["name"]
state = module.params["state"]
enabled = module.params["enabled"]
state_file = os.environ["FAKE_SERVICE_STATE"]
with open(state_file, encoding="utf-8") as fh:
    current = json.load(fh)
actions = []
if enabled is not None and current["enabled"] != enabled:
    actions.append("disable" if not enabled else "enable")
    current["enabled"] = enabled
if state == "stopped" and current["active"]:
    actions.append("stop")
    current["active"] = False
elif state == "started" and not current["active"]:
    actions.append("start")
    current["active"] = True
if actions:
    with open(os.environ["FAKE_SERVICE_LOG"], "a", encoding="utf-8") as fh:
        fh.write(json.dumps({"name": name, "state": state, "enabled": enabled}) + "\\n")
    if os.environ.get("FAKE_ORDER_LOG"):
        with open(os.environ["FAKE_ORDER_LOG"], "a", encoding="utf-8") as fh:
            for action in actions:
                fh.write("service %s %s\\n" % (name, action))
if actions and not module.check_mode:
    with open(state_file, "w", encoding="utf-8") as fh:
        json.dump(current, fh)
module.exit_json(changed=bool(actions))
'''

FAKE_SERVICE_FACTS_MODULE = '''"""Hermetic stand-in for ansible.builtin.service_facts (never calls systemctl/service)."""
import json
import os
from ansible.module_utils.basic import AnsibleModule

module = AnsibleModule(argument_spec={}, supports_check_mode=True)
with open(os.environ["FAKE_SERVICE_FACTS"], encoding="utf-8") as fh:
    services = json.load(fh)
if os.environ.get("FAKE_ORDER_LOG"):
    with open(os.environ["FAKE_ORDER_LOG"], "a", encoding="utf-8") as fh:
        fh.write("service_facts\\n")
module.exit_json(ansible_facts={"services": services})
'''

FAKE_SERVICE_MODULES = {
    "ansible.builtin.service": "thystips.proxmox.fake_service",
    "ansible.builtin.service_facts": "thystips.proxmox.fake_service_facts",
}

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


def _use_fake_service(value):
    """Route service and service_facts to the hermetic fake modules in the /tmp collection."""
    if isinstance(value, dict):
        return {
            (FAKE_SERVICE_MODULES.get(key, key)): _use_fake_service(item)
            for key, item in value.items()
        }
    if isinstance(value, list):
        return [_use_fake_service(item) for item in value]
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

    def make_skeleton(self, roles, replacements=None, storage_mock=False, mock_modprobe=False, mock_service=False):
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
                    if mock_service:
                        data = _use_fake_service(data)
                    task_file.write_text(yaml.safe_dump(data, sort_keys=False), encoding="utf-8")
        if mock_modprobe:
            modprobe_dir = colls_root / "community" / "general" / "plugins" / "modules"
            modprobe_dir.mkdir(parents=True, exist_ok=True)
            (modprobe_dir / "modprobe.py").write_text(FAKE_MODPROBE_MODULE, encoding="utf-8")
        if mock_service:
            modules = coll / "plugins" / "modules"
            modules.mkdir(parents=True, exist_ok=True)
            (modules / "fake_service.py").write_text(FAKE_SERVICE_MODULE, encoding="utf-8")
            (modules / "fake_service_facts.py").write_text(FAKE_SERVICE_FACTS_MODULE, encoding="utf-8")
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

    def run_play(self, tasks, variables=None, extra_args=(), extra_env=None, handlers=None, collections=None,
                 hosts="localhost", inventory=None):
        play = [{
            "hosts": hosts,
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
            [str(ANSIBLE_PLAYBOOK), "-i", inventory or "localhost,", *extra_args, str(playbook)],
            cwd=self.workdir,
            env=env,
            capture_output=True,
            text=True,
            check=False,
        )
        output = proc.stdout + proc.stderr
        self.assertNotIn("DEPRECATION WARNING", output, output)
        return proc.returncode, output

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

    def test_install_standalone_cluster_addr0_runtime(self):
        coll = self.make_skeleton(["install"])
        include = self.include_role_task("install", tasks_from="load_variables.yml")
        check = {
            "name": "Verify computed cluster addresses",
            "ansible.builtin.assert": {
                "that": [
                    "pve_cluster_addr0 is defined and pve_cluster_addr0 is string",
                    "pve_cluster_addr0 == _expected_addr0",
                    "pve_cluster_ssh_addrs == _expected_ssh_addrs",
                ],
            },
        }
        base_facts = {"distribution_release": "bookworm", "fqdn": "node1.example.com", "hostname": "node1"}
        for facts, extra_vars, expected_addr0 in (
            ({"default_ipv4": {"address": "192.0.2.10"}, "default_ipv6": {}}, {}, "192.0.2.10"),
            ({"default_ipv4": {}, "default_ipv6": {"address": "2001:db8::10"}}, {}, "2001:db8::10"),
            ({"default_ipv4": {}, "default_ipv6": {}}, {}, ""),
            ({}, {}, ""),
            ({"default_ipv4": {"address": "192.0.2.10"}}, {"pve_cluster_addr0": "10.0.0.5"}, "10.0.0.5"),
        ):
            with self.subTest(facts=facts, extra_vars=extra_vars):
                expected_ssh = ["node1.example.com", "node1"] + ([expected_addr0] if expected_addr0 else [])
                variables = {
                    "ansible_facts": {**base_facts, **facts},
                    "_expected_addr0": expected_addr0,
                    "_expected_ssh_addrs": expected_ssh,
                    **extra_vars,
                }
                rc, out = self.run_play([include, check], variables, collections=coll.parents[2])
                self.assertEqual(rc, 0, out)

    def test_cluster_and_proxmox_addr0_defaults_and_guard_runtime(self):
        etc_hosts = self.workdir / "etc_hosts"
        etc_hosts.write_text("127.0.0.1 localhost\n", encoding="utf-8")
        coll = self.make_skeleton(["cluster", "proxmox"], replacements={"/etc/hosts": str(etc_hosts)})
        check_addr0 = {
            "name": "Verify computed cluster address",
            "ansible.builtin.assert": {
                "that": [
                    "pve_cluster_addr0 is defined and pve_cluster_addr0 is string",
                    "pve_cluster_addr0 == _expected_addr0",
                ],
            },
        }
        # Probe proxmox defaults without running the umbrella package/system tasks.
        (coll / "roles" / "proxmox" / "tasks" / "addr0_probe.yml").write_text(
            yaml.safe_dump([check_addr0]), encoding="utf-8"
        )
        base_facts = {
            "distribution_release": "bookworm",
            "fqdn": "{{ inventory_hostname }}.example.test",
            "hostname": "{{ inventory_hostname }}",
        }
        seed = {
            "name": "Seed minimal Debian facts",
            "ansible.builtin.set_fact": {"ansible_facts": "{{ _base_facts | combine(_facts) }}"},
        }
        disabled = {"pve_cluster_enabled": False, "pve_manage_hosts_enabled": False}
        for role, tasks_from, role_vars in (
            ("cluster", "pre_install.yml", disabled),
            ("proxmox", "addr0_probe.yml", {}),
        ):
            include = self.include_role_task(role, tasks_from=tasks_from)
            # Role defaults stay scoped to include_role; cluster also exports addr0 via set_fact.
            play_tasks = [seed, include, check_addr0] if role == "cluster" else [seed, include]
            for facts, override, expected_addr0 in (
                ({"default_ipv4": {"address": "192.0.2.10"}, "default_ipv6": {}}, {}, "192.0.2.10"),
                ({"default_ipv4": {}, "default_ipv6": {"address": "2001:db8::10"}}, {}, "2001:db8::10"),
                ({}, {}, ""),
                ({"default_ipv4": {"address": "192.0.2.10"}}, {"pve_cluster_addr0": "10.0.0.5"}, "10.0.0.5"),
            ):
                with self.subTest(role=role, facts=facts, override=override):
                    variables = {
                        "_base_facts": base_facts,
                        "_facts": facts,
                        "_expected_addr0": expected_addr0,
                        **role_vars,
                        **override,
                    }
                    rc, out = self.run_play(play_tasks, variables, collections=coll.parents[2])
                    self.assertEqual(rc, 0, out)
        # Disabled cluster + hosts management must not touch /etc/hosts, even without a route.
        self.assertEqual(etc_hosts.read_text(encoding="utf-8"), "127.0.0.1 localhost\n")

        inventory = self.workdir / "inventory"
        inventory.write_text("[proxmox]\nnode1\nnode2\n", encoding="utf-8")
        include_pre = self.include_role_task("cluster", tasks_from="pre_install.yml")
        env = {"ANSIBLE_FORKS": "1"}
        for flags in (
            {"pve_cluster_enabled": True, "pve_manage_hosts_enabled": False},
            {"pve_cluster_enabled": False, "pve_manage_hosts_enabled": True},
            {"pve_cluster_enabled": True, "pve_manage_hosts_enabled": True},
            {"pve_cluster_enabled": False, "pve_manage_hosts_enabled": True, "pve_cluster_addr0": "  "},
            {"pve_cluster_enabled": True, "pve_manage_hosts_enabled": False, "pve_cluster_addr0": 123},
        ):
            with self.subTest(missing_or_empty_addr0=flags):
                rc, out = self.run_play(
                    [seed, include_pre],
                    {"_base_facts": base_facts, "_facts": {}, **flags},
                    extra_env=env,
                    collections=coll.parents[2],
                    hosts="proxmox",
                    inventory=str(inventory),
                )
                self.assertNotEqual(rc, 0, out)
                self.assertIn("Ensure pve_cluster_addr0 is available when cluster networking is required", out)
                self.assertIn("No default IPv4 or IPv6 route exists to derive pve_cluster_addr0", out)
                self.assertIn("Define pve_cluster_addr0 explicitly", out)
                self.assertEqual(etc_hosts.read_text(encoding="utf-8"), "127.0.0.1 localhost\n")

        # Explicit addr0 passes the guard and configures cluster peers without a default route.
        rc, out = self.run_play(
            [seed, include_pre, check_addr0],
            {
                "_base_facts": base_facts,
                "_facts": {},
                "_expected_addr0": "10.0.0.5",
                "pve_cluster_enabled": True,
                "pve_manage_hosts_enabled": True,
                "pve_manage_ssh": False,
                "pve_cluster_addr0": "10.0.0.5",
            },
            extra_env=env,
            collections=coll.parents[2],
            hosts="proxmox",
            inventory=str(inventory),
        )
        self.assertEqual(rc, 0, out)
        rendered_hosts = etc_hosts.read_text(encoding="utf-8")
        self.assertIn("10.0.0.5 node1.example.test node1", rendered_hosts)
        self.assertIn("10.0.0.5 node2.example.test node2", rendered_hosts)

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

        for extra_vars in (
            {},
            {"pve_pcie_passthrough_enabled": False},
            {"pve_pcie_passthrough_enabled": "false"},
            {"pve_pcie_passthrough_enabled": None},
        ):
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

    def test_ssl_null_conditions_static(self):
        readme = (ROLES / "ssl" / "README.md").read_text(encoding="utf-8")
        example = readme.split("## Example", 1)[1].split("```yaml", 1)[1].split("```", 1)[0]
        readme_when = yaml.safe_load(example)[0]["when"]
        umbrella = yaml.safe_load((ROLES / "proxmox" / "tasks" / "main.yml").read_text(encoding="utf-8"))
        umbrella_when = next(t["when"] for t in umbrella if t["name"] == "Manage PVE TLS certificate")
        for label, when in (("ssl README", readme_when), ("proxmox umbrella", umbrella_when)):
            for key, cert, expected in (
                (None, None, False),
                (None, "cert", False),
                ("key", None, False),
                ("", "cert", False),
                ("key", "", False),
                ("key", "cert", True),
            ):
                with self.subTest(source=label, key=key, cert=cert):
                    self.assertEqual(
                        _eval_when(self.templar, when, {"pve_ssl_private_key": key, "pve_ssl_certificate": cert}),
                        expected,
                    )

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

        # Real pair install + PR25 validation/idempotence from absent destinations via rewritten task list.
        self.assertEqual(list(local.iterdir()), [])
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
            self.assertEqual(stat.S_IMODE((folder / "pveproxy-ssl.pem").stat().st_mode), 0o640)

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

    def test_watchdog_ha_guard_static(self):
        raw = yaml.safe_load((ROLES / "kernel" / "tasks" / "kernel_module_cleanup.yml").read_text(encoding="utf-8"))
        self.assertIn("ansible.builtin.assert", raw[0], "allowlist must stay first")
        facts_task, guard_task = raw[1], raw[2]
        self.assertIn("ansible.builtin.service_facts", facts_task)
        self.assertIn("ansible.builtin.assert", guard_task)

        none_when = "pve_watchdog is none or pve_watchdog | lower == 'none'"
        for task in (facts_task, guard_task):
            self.assertEqual(task.get("when"), none_when)
            for value in (None, "none", "None"):
                self.assertTrue(_eval_when(self.templar, task["when"], {"pve_watchdog": value}))
            for value in ("softdog", "ipmi", "i6300esb", "iTCO_wdt"):
                self.assertFalse(_eval_when(self.templar, task["when"], {"pve_watchdog": value}))

        conditions = guard_task["ansible.builtin.assert"]["that"]
        for services, expected in (
            ({}, True),
            ({"pve-ha-lrm": {"state": "stopped"}, "pve-ha-crm": {"state": "stopped"}}, True),
            ({"pve-ha-lrm.service": {"state": "stopped"}, "pve-ha-crm.service": {"state": "stopped"}}, True),
            ({"pve-ha-lrm": {"state": "running"}}, False),
            ({"pve-ha-crm": {"state": "running"}}, False),
            ({"pve-ha-lrm.service": {"state": "running"}}, False),
            ({"pve-ha-crm.service": {"state": "running"}}, False),
        ):
            with self.subTest(services=services):
                variables = {"pve_watchdog": "none", "ansible_facts": {"services": services}}
                self.assertEqual(_eval_when(self.templar, conditions, variables), expected)

        fail_msg = guard_task["ansible.builtin.assert"]["fail_msg"]
        for needle in ("pve-ha-lrm", "pve-ha-crm", "Drain and disable HA", "pve_watchdog: none"):
            self.assertIn(needle, fail_msg)

        flat = list(_walk_tasks(raw))
        mutating_modules = (
            "ansible.builtin.file", "ansible.builtin.lineinfile", "ansible.builtin.copy",
            "ansible.builtin.blockinfile", "ansible.builtin.service", "community.general.modprobe",
        )
        mutating = [
            t for t in flat
            if any(m in t for m in mutating_modules) or "notify" in t
        ]
        self.assertTrue(mutating)
        for task in mutating:
            self.assertLess(flat.index(guard_task), flat.index(task), "HA guard must precede %s" % task["name"])

    def test_watchdog_stop_static(self):
        raw = yaml.safe_load((ROLES / "kernel" / "tasks" / "kernel_module_cleanup.yml").read_text(encoding="utf-8"))
        flat = list(_walk_tasks(raw))
        all_services = [t for t in flat if "ansible.builtin.service" in t]
        self.assertEqual(len(all_services), 2)
        for service in all_services:
            self.assertEqual(
                service["ansible.builtin.service"],
                {"name": "watchdog-mux", "state": "stopped"},
            )
        stop_task = next(t for t in all_services if t["name"] == "Stop watchdog-mux")
        ipmi_stat = next(t for t in flat if t.get("register") == "_pve_ipmi_watchdog_module")
        self.assertEqual(ipmi_stat["ansible.builtin.stat"], {"path": "/sys/module/ipmi_watchdog"})
        ipmi_stop = next(t for t in all_services if t["name"] == "Stop watchdog-mux before unloading ipmi_watchdog")
        ipmi_unload = next(
            t for t in flat
            if t.get("community.general.modprobe", {}).get("name") == "ipmi_watchdog"
            and t["community.general.modprobe"].get("state") == "absent"
        )
        for task in (ipmi_stop, ipmi_unload):
            self.assertEqual(task["when"], "_pve_ipmi_watchdog_module.stat.exists")
            self.assertNotIn("notify", task)
        self.assertIn("skiponlxc", ipmi_unload.get("tags", []))
        self.assertLess(flat.index(ipmi_stat), flat.index(ipmi_stop))
        self.assertLess(flat.index(ipmi_stop), flat.index(ipmi_unload))
        unloads = [
            t for t in flat
            if t.get("community.general.modprobe", {}).get("name") == "softdog"
            and t["community.general.modprobe"].get("state") == "absent"
        ]
        self.assertEqual(len(unloads), 1)
        self.assertIn("skiponlxc", unloads[0].get("tags", []))
        self.assertLess(flat.index(stop_task), flat.index(unloads[0]), "watchdog-mux must stop before softdog unload")

        removals = [
            t for t in flat
            if "ansible.builtin.lineinfile" in t
            and t["ansible.builtin.lineinfile"].get("dest") == "/etc/default/pve-ha-manager"
        ]
        self.assertEqual(len(removals), 1)
        self.assertEqual(removals[0]["ansible.builtin.lineinfile"]["state"], "absent")
        self.assertTrue(re.search(removals[0]["ansible.builtin.lineinfile"]["regexp"], "WATCHDOG_MODULE=softdog"))
        for task in (stop_task, unloads[0], removals[0]):
            self.assertNotIn("notify", task)

        copies = [
            t for t in flat
            if t.get("ansible.builtin.copy", {}).get("dest") == "/etc/default/pve-ha-manager"
        ]
        self.assertEqual(len(copies), 1)
        self.assertEqual(copies[0]["ansible.builtin.copy"]["content"], "WATCHDOG_MODULE={{ pve_watchdog }}")
        for value in (None, "none", "None"):
            self.assertFalse(_eval_when(self.templar, copies[0]["when"], {"pve_watchdog": value}))
        self.assertTrue(_eval_when(self.templar, copies[0]["when"], {"pve_watchdog": "softdog"}))
        for task in flat:
            self.assertNotIn("WATCHDOG_MODULE=none", yaml.safe_dump(task))

    def test_watchdog_stop_runtime(self):
        etc = self.workdir / "etc"
        for sub in ("default", "modprobe.d", "modules-load.d"):
            (etc / sub).mkdir(parents=True)
        (etc / "default" / "grub").write_text('GRUB_CMDLINE_LINUX=""\n', encoding="utf-8")
        (etc / "modules").write_text("# modules\n", encoding="utf-8")
        modprobe_log = self.workdir / "modprobe.log"
        loaded_file = self.workdir / "loaded-modules"
        service_state = self.workdir / "service-state.json"
        service_log = self.workdir / "service.log"
        service_facts_file = self.workdir / "service-facts.json"
        service_facts_file.write_text("{}", encoding="utf-8")
        order_log = self.workdir / "order.log"
        coll = self.make_skeleton(
            ["kernel"],
            {"/etc/default/grub": str(etc / "default" / "grub"),
             "/etc/default/pve-ha-manager": str(etc / "default" / "pve-ha-manager"),
             "/etc/modprobe.d": str(etc / "modprobe.d"),
             "/etc/modules-load.d": str(etc / "modules-load.d"),
             "/etc/modules": str(etc / "modules")},
            mock_modprobe=True,
            mock_service=True,
        )
        env = {
            "FAKE_MODPROBE_LOG": str(modprobe_log),
            "FAKE_MODPROBE_LOADED": str(loaded_file),
            "FAKE_SERVICE_STATE": str(service_state),
            "FAKE_SERVICE_LOG": str(service_log),
            "FAKE_SERVICE_FACTS": str(service_facts_file),
            "FAKE_ORDER_LOG": str(order_log),
        }
        wd_restarted = self.workdir / "wd-restarted"
        handlers = [
            {"name": "Restart watchdog-mux", "ansible.builtin.file": {"path": str(wd_restarted), "state": "touch"}},
            {"name": "Update GRUB", "ansible.builtin.file": {"path": str(self.workdir / "grub-updated"), "state": "touch"}},
            {"name": "Update initramfs", "ansible.builtin.file": {"path": str(self.workdir / "initramfs-updated"), "state": "touch"}},
        ]
        ha_file = etc / "default" / "pve-ha-manager"
        task = self.include_role_task("kernel", tasks_from="kernel_module_cleanup.yml")

        def reset_running_softdog(ha_content):
            loaded_file.write_text("softdog\n", encoding="utf-8")
            service_state.write_text(json.dumps({"active": True, "enabled": True}), encoding="utf-8")
            ha_file.write_text(ha_content, encoding="utf-8")
            modprobe_log.unlink(missing_ok=True)
            service_log.unlink(missing_ok=True)
            order_log.unlink(missing_ok=True)
            wd_restarted.unlink(missing_ok=True)

        def read_lines(path):
            return path.read_text(encoding="utf-8").splitlines() if path.exists() else []

        # 1. Default (pve_watchdog omitted -> role default 'none'): stop static watchdog-mux before softdog unload, no disable or restart.
        reset_running_softdog("# keep me\nWATCHDOG_MODULE=softdog\n")
        rc, out = self.run_play([task], handlers=handlers, extra_env=env, collections=coll.parents[2])
        self.assertEqual(rc, 0, out)
        self.assertEqual(read_lines(order_log), [
            "service_facts",
            "service watchdog-mux stop",
            "modprobe absent softdog",
        ])
        service_calls = [json.loads(line) for line in read_lines(service_log)]
        self.assertEqual(service_calls, [{"name": "watchdog-mux", "state": "stopped", "enabled": None}])
        self.assertEqual(read_lines(modprobe_log), ["absent softdog"])
        self.assertEqual(ha_file.read_text(encoding="utf-8"), "# keep me\n")
        self.assertFalse(wd_restarted.exists(), "stop path must not notify Restart watchdog-mux")

        # 2. Idempotence: second run changes nothing and issues no service/modprobe calls.
        rc, out = self.run_play([task], handlers=handlers, extra_env=env, collections=coll.parents[2])
        self.assertEqual(rc, 0, out)
        self.assertIn("changed=0", out)
        self.assertEqual(len(read_lines(service_log)), 1)
        self.assertEqual(read_lines(modprobe_log), ["absent softdog"])
        self.assertFalse(wd_restarted.exists())

        # 3. Explicit null and 'None' (case-insensitive) remove a leftover WATCHDOG_MODULE line without restart.
        for value in (None, "None"):
            with self.subTest(pve_watchdog=value):
                reset_running_softdog("WATCHDOG_MODULE=i6300esb\n")
                rc, out = self.run_play(
                    [task], {"pve_watchdog": value}, handlers=handlers, extra_env=env, collections=coll.parents[2],
                )
                self.assertEqual(rc, 0, out)
                self.assertEqual(read_lines(modprobe_log), ["absent softdog"])
                self.assertNotIn("WATCHDOG_MODULE", ha_file.read_text(encoding="utf-8"))
                self.assertFalse(wd_restarted.exists())

    def test_watchdog_ipmi_transition_runtime(self):
        etc = self.workdir / "etc"
        for sub in ("default", "modprobe.d", "modules-load.d"):
            (etc / sub).mkdir(parents=True)
        grub_file = etc / "default" / "grub"
        (etc / "modules").write_text("# modules\n", encoding="utf-8")
        ha_file = etc / "default" / "pve-ha-manager"
        ipmi_conf = etc / "modprobe.d" / "ipmi_watchdog.conf"
        keep_conf = etc / "modprobe.d" / "keep.conf"
        ipmi_sysfs = self.workdir / "sys-module-ipmi_watchdog"
        modprobe_log = self.workdir / "modprobe.log"
        loaded_file = self.workdir / "loaded-modules"
        service_state = self.workdir / "service-state.json"
        service_log = self.workdir / "service.log"
        facts_file = self.workdir / "service-facts.json"
        order_log = self.workdir / "order.log"
        coll = self.make_skeleton([], mock_modprobe=True, mock_service=True)
        replacements = {
            "/etc/default/grub": str(grub_file),
            "/etc/default/pve-ha-manager": str(ha_file),
            "/etc/modprobe.d": str(etc / "modprobe.d"),
            "/etc/modules-load.d": str(etc / "modules-load.d"),
            "/etc/modules": str(etc / "modules"),
            "/sys/module/ipmi_watchdog": str(ipmi_sysfs),
        }
        raw_tasks = yaml.safe_load(
            (ROLES / "kernel" / "tasks" / "kernel_module_cleanup.yml").read_text(encoding="utf-8")
        )
        cleanup = _use_fake_service(_rewrite_tmp(raw_tasks, replacements))
        raw_ipmi = yaml.safe_load((ROLES / "kernel" / "tasks" / "ipmi_watchdog.yml").read_text(encoding="utf-8"))
        disable_nmi = yaml.safe_load((ROLES / "kernel" / "tasks" / "disable_nmi_watchdog.yml").read_text(encoding="utf-8"))
        expanded_ipmi = []
        for ipmi_task in raw_ipmi:
            if ipmi_task.get("ansible.builtin.import_tasks") == "disable_nmi_watchdog.yml":
                expanded_ipmi.extend(disable_nmi)
            else:
                expanded_ipmi.append(ipmi_task)
        ipmi = _use_fake_service(_rewrite_tmp(expanded_ipmi, replacements))
        defaults = yaml.safe_load((ROLES / "kernel" / "defaults" / "main.yml").read_text(encoding="utf-8"))
        env = {
            "FAKE_MODPROBE_LOG": str(modprobe_log),
            "FAKE_MODPROBE_LOADED": str(loaded_file),
            "FAKE_SERVICE_STATE": str(service_state),
            "FAKE_SERVICE_LOG": str(service_log),
            "FAKE_SERVICE_FACTS": str(facts_file),
            "FAKE_ORDER_LOG": str(order_log),
        }
        wd_restarted = self.workdir / "wd-restarted"
        grub_updated = self.workdir / "grub-updated"
        handlers = [
            {"name": "Restart watchdog-mux", "ansible.builtin.file": {"path": str(wd_restarted), "state": "touch"}},
            {"name": "Update GRUB", "ansible.builtin.file": {"path": str(grub_updated), "state": "touch"}},
            {"name": "Update initramfs", "ansible.builtin.file": {"path": str(self.workdir / "initramfs-updated"), "state": "touch"}},
        ]
        grub_ipmi = 'GRUB_CMDLINE_LINUX="$GRUB_CMDLINE_LINUX nmi_watchdog=0"\n'
        stopped_ha = {
            "pve-ha-lrm.service": {"name": "pve-ha-lrm.service", "state": "stopped", "source": "systemd"},
            "pve-ha-crm.service": {"name": "pve-ha-crm.service", "state": "stopped", "source": "systemd"},
        }
        running_ha = {
            "pve-ha-lrm.service": {"name": "pve-ha-lrm.service", "state": "running", "source": "systemd"},
            "pve-ha-crm.service": {"name": "pve-ha-crm.service", "state": "running", "source": "systemd"},
        }

        def clear_logs():
            for path in (modprobe_log, service_log, order_log, wd_restarted, grub_updated):
                path.unlink(missing_ok=True)

        def seed_loaded_ipmi(services, modules="ipmi_watchdog\nsoftdog\n"):
            grub_file.write_text(grub_ipmi, encoding="utf-8")
            ha_file.write_text("WATCHDOG_MODULE=ipmi_watchdog\n", encoding="utf-8")
            ipmi_conf.write_text("options ipmi_watchdog\n", encoding="utf-8")
            keep_conf.write_text("options keep\n", encoding="utf-8")
            ipmi_sysfs.write_text("", encoding="utf-8")
            loaded_file.write_text(modules, encoding="utf-8")
            service_state.write_text(json.dumps({"active": True, "enabled": True}), encoding="utf-8")
            facts_file.write_text(json.dumps(services), encoding="utf-8")
            clear_logs()

        def read_lines(path):
            return path.read_text(encoding="utf-8").splitlines() if path.exists() else []

        # 1. Active HA still refuses pve_watchdog=none before any IPMI stop/unload or write.
        for services in (running_ha, {"pve-ha-lrm": {"state": "running"}}, {"pve-ha-crm": {"state": "running"}}):
            with self.subTest(running_ha=list(services)):
                seed_loaded_ipmi(services)
                rc, out = self.run_play(
                    cleanup, {**defaults, "pve_watchdog": "none"}, handlers=handlers,
                    extra_env=env, collections=coll.parents[2],
                )
                self.assertNotEqual(rc, 0, out)
                self.assertIn("Drain and disable HA", out)
                self.assertEqual(read_lines(order_log), ["service_facts"])
                self.assertFalse(service_log.exists())
                self.assertFalse(modprobe_log.exists())
                self.assertEqual(ha_file.read_text(encoding="utf-8"), "WATCHDOG_MODULE=ipmi_watchdog\n")
                self.assertEqual(grub_file.read_text(encoding="utf-8"), grub_ipmi)
                self.assertTrue(ipmi_conf.exists())
                self.assertTrue(ipmi_sysfs.exists())
                self.assertEqual(loaded_file.read_text(encoding="utf-8"), "ipmi_watchdog\nsoftdog\n")
                self.assertEqual(
                    json.loads(service_state.read_text(encoding="utf-8")),
                    {"active": True, "enabled": True},
                )
                self.assertFalse(wd_restarted.exists())
                self.assertFalse(grub_updated.exists())

        # 2. Loaded IPMI + none + stopped HA: stop watchdog-mux before IPMI unload, then none path without restart.
        seed_loaded_ipmi(stopped_ha)
        rc, out = self.run_play(
            cleanup, {**defaults, "pve_watchdog": "none"}, handlers=handlers,
            extra_env=env, collections=coll.parents[2],
        )
        self.assertEqual(rc, 0, out)
        self.assertEqual(read_lines(order_log), [
            "service_facts",
            "service watchdog-mux stop",
            "modprobe absent ipmi_watchdog",
            "modprobe absent softdog",
        ])
        self.assertEqual(
            [json.loads(line) for line in read_lines(service_log)],
            [{"name": "watchdog-mux", "state": "stopped", "enabled": None}],
        )
        self.assertEqual(read_lines(modprobe_log), ["absent ipmi_watchdog", "absent softdog"])
        self.assertEqual(loaded_file.read_text(encoding="utf-8"), "")
        self.assertEqual(ha_file.read_text(encoding="utf-8"), "")
        self.assertEqual(grub_file.read_text(encoding="utf-8"), "")
        self.assertFalse(ipmi_conf.exists())
        self.assertTrue(keep_conf.exists())
        self.assertTrue(ipmi_sysfs.exists(), "stat must not remove the sysfs fixture")
        self.assertFalse(wd_restarted.exists(), "none transition must not restart watchdog-mux")

        # 3. Second run once /sys/module/ipmi_watchdog is gone: no extra stop/unload, idempotent.
        ipmi_sysfs.unlink()
        clear_logs()
        rc, out = self.run_play(
            cleanup, {**defaults, "pve_watchdog": "none"}, handlers=handlers,
            extra_env=env, collections=coll.parents[2],
        )
        self.assertEqual(rc, 0, out)
        self.assertIn("changed=0", out)
        self.assertEqual(read_lines(order_log), ["service_facts"])
        self.assertFalse(service_log.exists())
        self.assertFalse(modprobe_log.exists())
        self.assertFalse(wd_restarted.exists())

        # 4. Loaded IPMI + softdog: stop, unload IPMI, load softdog, then run Restart watchdog-mux handler.
        seed_loaded_ipmi(stopped_ha, modules="ipmi_watchdog\n")
        rc, out = self.run_play(
            cleanup, {**defaults, "pve_watchdog": "softdog"}, handlers=handlers,
            extra_env=env, collections=coll.parents[2],
        )
        self.assertEqual(rc, 0, out)
        self.assertEqual(read_lines(order_log), [
            "service watchdog-mux stop",
            "modprobe absent ipmi_watchdog",
            "modprobe present softdog",
        ])
        self.assertEqual(read_lines(modprobe_log), ["absent ipmi_watchdog", "present softdog"])
        self.assertEqual(loaded_file.read_text(encoding="utf-8"), "softdog\n")
        self.assertEqual(ha_file.read_text(encoding="utf-8"), "WATCHDOG_MODULE=softdog")
        self.assertNotIn("nmi_watchdog=0", grub_file.read_text(encoding="utf-8"))
        self.assertFalse(ipmi_conf.exists())
        self.assertTrue(keep_conf.exists())
        self.assertTrue(ipmi_sysfs.exists())
        self.assertTrue(wd_restarted.exists(), "softdog transition must notify Restart watchdog-mux")

        # 5. Second softdog run without /sys/module/ipmi_watchdog: no stop/unload and no restart.
        ipmi_sysfs.unlink()
        service_state.write_text(json.dumps({"active": True, "enabled": True}), encoding="utf-8")
        clear_logs()
        rc, out = self.run_play(
            cleanup, {**defaults, "pve_watchdog": "softdog"}, handlers=handlers,
            extra_env=env, collections=coll.parents[2],
        )
        self.assertEqual(rc, 0, out)
        self.assertIn("changed=0", out)
        self.assertEqual(read_lines(order_log), ["modprobe present softdog"])
        self.assertFalse(service_log.exists())
        self.assertFalse(wd_restarted.exists())

        # 6. pve_watchdog=ipmi keeps the existing IPMI path; cleanup leaves it untouched.
        seed_loaded_ipmi(stopped_ha, modules="")
        grub_file.write_text('GRUB_CMDLINE_LINUX=""\n', encoding="utf-8")
        ha_file.write_text("WATCHDOG_MODULE=softdog\n", encoding="utf-8")
        rc, out = self.run_play(
            [*ipmi, *cleanup], {**defaults, "pve_watchdog": "ipmi"}, handlers=handlers,
            extra_env=env, collections=coll.parents[2],
        )
        self.assertEqual(rc, 0, out)
        self.assertEqual(read_lines(order_log), ["modprobe present ipmi_watchdog"])
        self.assertEqual(
            read_lines(modprobe_log),
            ["present ipmi_watchdog action=power_cycle timeout=10 panic_wdt_timeout=10"],
        )
        self.assertEqual(ha_file.read_text(encoding="utf-8"), "WATCHDOG_MODULE=ipmi_watchdog")
        self.assertTrue(ipmi_conf.exists())
        self.assertIn("nmi_watchdog=0", grub_file.read_text(encoding="utf-8"))
        self.assertTrue(wd_restarted.exists())

        clear_logs()
        rc, out = self.run_play(
            cleanup, {**defaults, "pve_watchdog": "ipmi"}, handlers=handlers,
            extra_env=env, collections=coll.parents[2],
        )
        self.assertEqual(rc, 0, out)
        self.assertIn("changed=0", out)
        self.assertEqual(read_lines(order_log), [])
        self.assertFalse(service_log.exists())
        self.assertFalse(modprobe_log.exists())
        self.assertTrue(ipmi_conf.exists())
        self.assertEqual(ha_file.read_text(encoding="utf-8"), "WATCHDOG_MODULE=ipmi_watchdog")
        self.assertFalse(wd_restarted.exists())

    def test_watchdog_ha_guard_runtime(self):
        etc = self.workdir / "etc"
        for sub in ("default", "modprobe.d", "modules-load.d"):
            (etc / sub).mkdir(parents=True)
        grub_file = etc / "default" / "grub"
        (etc / "modules").write_text("# modules\n", encoding="utf-8")
        ha_file = etc / "default" / "pve-ha-manager"
        ipmi_conf = etc / "modprobe.d" / "ipmi_watchdog.conf"
        zfs_modprobe = etc / "modprobe.d" / "zfs.conf"
        zfs_load = etc / "modules-load.d" / "zfs.conf"
        modprobe_log = self.workdir / "modprobe.log"
        loaded_file = self.workdir / "loaded-modules"
        service_state = self.workdir / "service-state.json"
        service_log = self.workdir / "service.log"
        facts_file = self.workdir / "service-facts.json"
        order_log = self.workdir / "order.log"
        coll = self.make_skeleton([], mock_modprobe=True, mock_service=True)
        replacements = {
            "/etc/default/grub": str(grub_file),
            "/etc/default/pve-ha-manager": str(ha_file),
            "/etc/modprobe.d": str(etc / "modprobe.d"),
            "/etc/modules-load.d": str(etc / "modules-load.d"),
            "/etc/modules": str(etc / "modules"),
        }
        raw_tasks = yaml.safe_load(
            (ROLES / "kernel" / "tasks" / "kernel_module_cleanup.yml").read_text(encoding="utf-8")
        )
        cleanup_tasks = _use_fake_service(_rewrite_tmp(raw_tasks, replacements))
        defaults = yaml.safe_load((ROLES / "kernel" / "defaults" / "main.yml").read_text(encoding="utf-8"))
        env = {
            "FAKE_MODPROBE_LOG": str(modprobe_log),
            "FAKE_MODPROBE_LOADED": str(loaded_file),
            "FAKE_SERVICE_STATE": str(service_state),
            "FAKE_SERVICE_LOG": str(service_log),
            "FAKE_SERVICE_FACTS": str(facts_file),
            "FAKE_ORDER_LOG": str(order_log),
        }
        wd_restarted = self.workdir / "wd-restarted"
        grub_updated = self.workdir / "grub-updated"
        initramfs_updated = self.workdir / "initramfs-updated"
        handlers = [
            {"name": "Restart watchdog-mux", "ansible.builtin.file": {"path": str(wd_restarted), "state": "touch"}},
            {"name": "Update GRUB", "ansible.builtin.file": {"path": str(grub_updated), "state": "touch"}},
            {"name": "Update initramfs", "ansible.builtin.file": {"path": str(initramfs_updated), "state": "touch"}},
        ]
        grub_busy = 'GRUB_CMDLINE_LINUX="$GRUB_CMDLINE_LINUX nmi_watchdog=0"\n'

        def seed_active_watchdog(services):
            grub_file.write_text(grub_busy, encoding="utf-8")
            ha_file.write_text("WATCHDOG_MODULE=softdog\n", encoding="utf-8")
            ipmi_conf.write_text("options ipmi_watchdog\n", encoding="utf-8")
            zfs_modprobe.write_text("options zfs\n", encoding="utf-8")
            zfs_load.write_text("zfs\n", encoding="utf-8")
            loaded_file.write_text("softdog\n", encoding="utf-8")
            service_state.write_text(json.dumps({"active": True, "enabled": True}), encoding="utf-8")
            facts_file.write_text(json.dumps(services), encoding="utf-8")
            for path in (modprobe_log, service_log, order_log, wd_restarted, grub_updated, initramfs_updated):
                path.unlink(missing_ok=True)

        def read_lines(path):
            return path.read_text(encoding="utf-8").splitlines() if path.exists() else []

        running_ha = {
            "pve-ha-lrm.service": {"name": "pve-ha-lrm.service", "state": "running", "source": "systemd"},
            "pve-ha-crm.service": {"name": "pve-ha-crm.service", "state": "running", "source": "systemd"},
        }
        stopped_ha = {
            "pve-ha-lrm.service": {"name": "pve-ha-lrm.service", "state": "stopped", "source": "systemd"},
            "pve-ha-crm.service": {"name": "pve-ha-crm.service", "state": "stopped", "source": "systemd"},
        }

        # 1. Active HA (systemd .service and bare sysv keys) refuses none/unset/null before any write or stop.
        for services in (running_ha, {"pve-ha-lrm": {"state": "running"}}, {"pve-ha-crm": {"state": "running"}}):
            for value in ("__missing__", None, "none"):
                with self.subTest(services=services, pve_watchdog=value):
                    seed_active_watchdog(services)
                    variables = {} if value == "__missing__" else {"pve_watchdog": value}
                    rc, out = self.run_play(
                        cleanup_tasks, {**defaults, **variables},
                        handlers=handlers, extra_env=env, collections=coll.parents[2],
                    )
                    self.assertNotEqual(rc, 0, out)
                    self.assertIn("Drain and disable HA", out)
                    self.assertIn("pve_watchdog: none", out)
                    self.assertEqual(read_lines(order_log), ["service_facts"])
                    self.assertFalse(service_log.exists(), "active HA must fail before watchdog-mux stop")
                    self.assertFalse(modprobe_log.exists(), "active HA must fail before modprobe")
                    self.assertEqual(ha_file.read_text(encoding="utf-8"), "WATCHDOG_MODULE=softdog\n")
                    self.assertEqual(grub_file.read_text(encoding="utf-8"), grub_busy)
                    self.assertTrue(ipmi_conf.exists())
                    self.assertTrue(zfs_modprobe.exists())
                    self.assertTrue(zfs_load.exists())
                    self.assertEqual(loaded_file.read_text(encoding="utf-8"), "softdog\n")
                    self.assertEqual(
                        json.loads(service_state.read_text(encoding="utf-8")),
                        {"active": True, "enabled": True},
                    )
                    self.assertFalse(wd_restarted.exists())
                    self.assertFalse(grub_updated.exists())
                    self.assertFalse(initramfs_updated.exists())

        # 2. Check mode also refuses active HA before any change.
        seed_active_watchdog(running_ha)
        rc, out = self.run_play(
            cleanup_tasks, defaults, ("--check",),
            handlers=handlers, extra_env=env, collections=coll.parents[2],
        )
        self.assertNotEqual(rc, 0, out)
        self.assertIn("Drain and disable HA", out)
        self.assertEqual(read_lines(order_log), ["service_facts"])
        self.assertFalse(service_log.exists())
        self.assertFalse(modprobe_log.exists())
        self.assertEqual(ha_file.read_text(encoding="utf-8"), "WATCHDOG_MODULE=softdog\n")
        self.assertFalse(wd_restarted.exists())

        # 3. Stopped or absent HA keeps the existing stop path.
        for services in (stopped_ha, {}):
            with self.subTest(services=services):
                seed_active_watchdog(services)
                rc, out = self.run_play(
                    cleanup_tasks, defaults, handlers=handlers, extra_env=env, collections=coll.parents[2],
                )
                self.assertEqual(rc, 0, out)
                self.assertEqual(read_lines(order_log), [
                    "service_facts",
                    "service watchdog-mux stop",
                    "modprobe absent softdog",
                ])
                self.assertEqual(ha_file.read_text(encoding="utf-8"), "")
                self.assertFalse(wd_restarted.exists())

        # 4. Non-none drivers are unchanged even while HA is running.
        seed_active_watchdog(running_ha)
        rc, out = self.run_play(
            cleanup_tasks, {**defaults, "pve_watchdog": "softdog"},
            handlers=handlers, extra_env=env, collections=coll.parents[2],
        )
        self.assertEqual(rc, 0, out)
        self.assertEqual(read_lines(order_log), ["modprobe present softdog"])
        self.assertEqual(ha_file.read_text(encoding="utf-8"), "WATCHDOG_MODULE=softdog")
        self.assertTrue(wd_restarted.exists())

    def test_watchdog_cleanup_runtime(self):
        etc = self.workdir / "etc"
        for sub in ("default", "modprobe.d", "modules-load.d"):
            (etc / sub).mkdir(parents=True)
        (etc / "default" / "grub").write_text('GRUB_CMDLINE_LINUX="$GRUB_CMDLINE_LINUX nmi_watchdog=0"\n', encoding="utf-8")
        (etc / "modules").write_text("# modules\n", encoding="utf-8")
        modprobe_log = self.workdir / "modprobe.log"
        service_state = self.workdir / "service-state.json"
        service_state.write_text(json.dumps({"active": False, "enabled": False}), encoding="utf-8")
        service_facts_file = self.workdir / "service-facts.json"
        service_facts_file.write_text("{}", encoding="utf-8")
        coll = self.make_skeleton([], mock_modprobe=True, mock_service=True)
        env = {
            "FAKE_MODPROBE_LOG": str(modprobe_log),
            "FAKE_SERVICE_STATE": str(service_state),
            "FAKE_SERVICE_LOG": str(self.workdir / "service.log"),
            "FAKE_SERVICE_FACTS": str(service_facts_file),
        }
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
        cleanup_tasks = _use_fake_service(_rewrite_tmp(
            yaml.safe_load((ROLES / "kernel" / "tasks" / "kernel_module_cleanup.yml").read_text(encoding="utf-8")),
            replacements,
        ))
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
        self.assertEqual(modprobe_calls(), [], "pve_watchdog=none must not load softdog or none")
        self.assertFalse(ha_file.exists(), "pve_watchdog=none must not write WATCHDOG_MODULE=none")
        self.assertFalse((self.workdir / "wd-restarted").exists())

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
        self.assertFalse((self.workdir / "service.log").exists())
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
