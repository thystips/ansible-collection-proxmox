"""Contract checks for role argument specs."""

import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

try:
    import yaml
except ImportError:
    yaml = None

REPO_ROOT = Path(__file__).resolve().parents[2]
ROLES = (
    "ceph",
    "cluster",
    "install",
    "kernel",
    "pcie",
    "proxmox",
    "pve",
    "repository",
    "ssl",
)
# Internal facts and variables intentionally kept out of public role options.
NON_PUBLIC_OPTIONS = {
    "pve_user_token_secrets",
    "pve_add_node",
    "pve_cluster_conf",
    "pve_cluster_config",
    "pve_cluster_ssh_addrs",
    "pve_ssh_ciphers",
    "pve_ceph_volume",
}


def _load_yaml(path):
    if yaml is None:
        raise unittest.SkipTest("PyYAML is required")
    return yaml.safe_load(path.read_text(encoding="utf-8"))


STARTUP_TEMPLATE_SCRIPT = r"""
import json
import sys

from ansible import constants as ansible_constants
from ansible.parsing.dataloader import DataLoader
from ansible.template import Templar, trust_as_template
from ansible.utils.collection_loader._collection_finder import _AnsibleCollectionFinder

import yaml

root = sys.argv[1]
import os
from pathlib import Path

_AnsibleCollectionFinder(paths=ansible_constants.COLLECTIONS_PATHS)._install()
templar = Templar(loader=DataLoader())


def value(source, key):
    data = yaml.safe_load(Path(source).read_text(encoding="utf-8"))
    if source.endswith("argument_specs.yml"):
        data = data["argument_specs"]["main"]["options"]
    return data[key]


def render(raw, variables):
    scoped = templar.copy_with_new_env(available_variables=variables)
    return scoped.template(trust_as_template(raw))


def condition(raw, variables):
    scoped = templar.copy_with_new_env(available_variables=variables)
    return scoped.evaluate_conditional(trust_as_template(raw))


network = value(os.path.join(root, "roles/ceph/defaults/main.yml"), "pve_ceph_network")
network_spec = value(os.path.join(root, "roles/ceph/meta/argument_specs.yml"), "pve_ceph_network")["default"]
proxmox_network = value(os.path.join(root, "roles/proxmox/defaults/main.yml"), "pve_ceph_network")
proxmox_network_spec = value(os.path.join(root, "roles/proxmox/meta/argument_specs.yml"), "pve_ceph_network")["default"]

results = {}
for name, raw in (
    ("ceph_default", network),
    ("ceph_spec", network_spec),
    ("proxmox_default", proxmox_network),
    ("proxmox_spec", proxmox_network_spec),
):
    results[name] = [
        render(raw, {"ansible_facts": {"default_ipv4": {"network": "10.0.0.0", "netmask": "255.255.255.0"}}}),
        render(raw, {"ansible_facts": {}}),
        render(raw, {"ansible_facts": {"default_ipv4": {"address": "10.0.0.5"}}}),
    ]

for role in ("proxmox", "repository"):
    for suffix, source in (
        ("default", "roles/%s/defaults/main.yml" % role),
        ("spec", "roles/%s/meta/argument_specs.yml" % role),
    ):
        for var, label in (
            ({"pve_ceph_default_version": "reef", "pve_ceph_debian_component": "no-subscription",
              "ansible_facts": {"distribution_release": "bookworm"}}, "present"),
            ({"ansible_facts": {}}, "absent"),
        ):
            rendered = {}
            for name in ("pve_repository", "pve_ceph_repository"):
                repo = value(os.path.join(root, source), name)
                if "default" in repo:
                    repo = repo["default"]
                rendered[name] = {key: render(raw, var) for key, raw in sorted(repo.items())}
            results["%s_%s_%s" % (role, suffix, label)] = rendered

tasks = yaml.safe_load((Path(root) / "roles/ceph/tasks/main.yml").read_text(encoding="utf-8"))
guard = next(task for task in tasks if task["name"] == "Ensure pve_ceph_network is defined for Ceph initialization")
condition_raw = guard["ansible.builtin.assert"]["that"][0]
results["guard"] = [
    condition(condition_raw, {"pve_ceph_network": "10.0.0.0/24"}),
    condition(condition_raw, {"pve_ceph_network": ""}),
]


def first_task_details(task, variables):
    module = next(key for key in task if key != "name")
    args = task[module]
    return {
        "name": task["name"],
        "module": module,
        "that": args.get("that"),
        "fail_msg": args.get("fail_msg"),
        "conditions": [condition(raw, var) for raw in args.get("that", []) for var in variables],
        "controls": sorted(key for key in task if key not in ("name", module)),
    }


ceph_vars = ({"pve_ceph_network": "10.0.0.0/24"}, {"pve_ceph_network": ""})
release_vars = (
    {"ansible_facts": {"distribution_release": "bookworm"}},
    {"ansible_facts": {}},
)
results["first_tasks"] = {
    "ceph": first_task_details(tasks[0], ceph_vars),
    "repository": first_task_details(
        yaml.safe_load((Path(root) / "roles/repository/tasks/main.yml").read_text(encoding="utf-8"))[0],
        release_vars,
    ),
    "proxmox": first_task_details(
        yaml.safe_load((Path(root) / "roles/proxmox/tasks/main.yml").read_text(encoding="utf-8"))[0],
        release_vars,
    ),
}
print(json.dumps(results))
"""


class RoleArgumentSpecsTest(unittest.TestCase):
    def _main(self, role):
        path = REPO_ROOT / "roles" / role / "meta" / "argument_specs.yml"
        self.assertTrue(path.is_file(), path)
        data = _load_yaml(path)
        self.assertIn("argument_specs", data, role)
        main = data["argument_specs"]["main"]
        self.assertTrue(main.get("short_description"), role)
        self.assertTrue(main.get("description"), role)
        self.assertTrue(main.get("options"), role)
        return main["options"]

    def test_spec_structure_and_defaults(self):
        for role in ROLES:
            with self.subTest(role=role):
                options = self._main(role)
                defaults = _load_yaml(REPO_ROOT / "roles" / role / "defaults" / "main.yml")
                for name, value in defaults.items():
                    self.assertIn(name, options)
                    self.assertIn("default", options[name], name)
                    self.assertEqual(options[name]["default"], value, name)

    def test_non_public_entries_stay_out_of_options(self):
        for role in ROLES:
            with self.subTest(role=role):
                options = set(self._main(role))
                self.assertFalse(NON_PUBLIC_OPTIONS & options)

    def test_ceph_defaults_survive_startup_template_with_missing_facts(self):
        """Render the startup defaults with and without facts, and check the role guards.

        Scope: raw default templating plus the shape of the first task of ceph, repository and proxmox.
        A stdlib-backed netaddr shim is put on PYTHONPATH ahead of the installed package, so this test
        does not exercise the netaddr package declared in pyproject.toml and does not prove that real
        ceph or proxmox startup passes argument validation. Only repository has an automated
        real-playbook startup test
        (test_repository_startup_guard_runs_with_real_argument_validation); ceph and proxmox have no
        automated startup run, only the manual molecule scenarios.
        """
        if yaml is None:
            self.skipTest("PyYAML is required")
        from test_role_integrity import FAKE_NETADDR
        with tempfile.TemporaryDirectory() as tmp:
            shim_dir = Path(tmp) / "netaddr-shim"
            shim_dir.mkdir()
            (shim_dir / "netaddr.py").write_text(FAKE_NETADDR, encoding="utf-8")
            env = dict(os.environ, PYTHONPATH=str(shim_dir))
            result = subprocess.run(
                [sys.executable, "-c", STARTUP_TEMPLATE_SCRIPT, str(REPO_ROOT)],
                env=env,
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            results = json.loads(result.stdout)
        for name in ("ceph_default", "ceph_spec", "proxmox_default", "proxmox_spec"):
            with self.subTest(name=name):
                self.assertEqual(results[name], ["10.0.0.0/24", "", ""])
        present = {
            "pve_repository": {
                "components": "pve-no-subscription",
                "key": "proxmox-release-bookworm.gpg",
                "signed_by": "/etc/apt/trusted.gpg.d/proxmox-release-bookworm.gpg",
                "suites": "bookworm",
                "uris": "http://download.proxmox.com/debian/pve",
            },
            "pve_ceph_repository": {
                "components": "no-subscription",
                "key": "proxmox-release-bookworm.gpg",
                "signed_by": "/etc/apt/trusted.gpg.d/proxmox-release-bookworm.gpg",
                "suites": "bookworm",
                "uris": "http://download.proxmox.com/debian/ceph-reef",
            },
        }
        absent = {
            "pve_repository": {
                "components": "pve-no-subscription",
                "key": "proxmox-release-.gpg",
                "signed_by": "/etc/apt/trusted.gpg.d/proxmox-release-.gpg",
                "suites": "",
                "uris": "http://download.proxmox.com/debian/pve",
            },
            "pve_ceph_repository": {
                "components": "",
                "key": "proxmox-release-.gpg",
                "signed_by": "/etc/apt/trusted.gpg.d/proxmox-release-.gpg",
                "suites": "",
                "uris": "http://download.proxmox.com/debian/ceph-",
            },
        }
        for role in ("proxmox", "repository"):
            for suffix in ("default", "spec"):
                with self.subTest(role=role, source=suffix):
                    self.assertEqual(results["%s_%s_present" % (role, suffix)], present)
                    self.assertEqual(results["%s_%s_absent" % (role, suffix)], absent)
        self.assertEqual(results["guard"], [True, False])
        self.assertEqual(results["first_tasks"]["ceph"], {
            "name": "Ensure pve_ceph_network is defined for Ceph initialization",
            "module": "ansible.builtin.assert",
            "that": ["pve_ceph_network | length > 0"],
            "fail_msg": results["first_tasks"]["ceph"]["fail_msg"],
            "conditions": [True, False],
            "controls": [],
        })
        self.assertIn("pve_ceph_network", results["first_tasks"]["ceph"]["fail_msg"])
        self.assertIn("CIDR", results["first_tasks"]["ceph"]["fail_msg"])
        for role, name in (
            ("repository", "Ensure distribution_release is defined for repository setup"),
            ("proxmox", "Ensure distribution_release is defined for Proxmox setup"),
        ):
            with self.subTest(role=role):
                self.assertEqual(results["first_tasks"][role], {
                    "name": name,
                    "module": "ansible.builtin.assert",
                    "that": ["ansible_facts['distribution_release'] | default('') | length > 0"],
                    "fail_msg": results["first_tasks"][role]["fail_msg"],
                    "conditions": [True, False],
                    "controls": [],
                })
                self.assertIn("distribution_release", results["first_tasks"][role]["fail_msg"])
                self.assertIn("gather_facts", results["first_tasks"][role]["fail_msg"])

    def test_ansible_doc_matches_spec_options(self):
        ansible_doc = shutil.which("ansible-doc")
        if ansible_doc is None:
            self.skipTest("ansible-doc is required")
        with tempfile.TemporaryDirectory() as tmp:
            collection_root = Path(tmp) / "ansible_collections" / "thystips"
            collection_root.mkdir(parents=True)
            (collection_root / "proxmox").symlink_to(REPO_ROOT)
            env = dict(os.environ, ANSIBLE_COLLECTIONS_PATH=tmp)
            for role in ROLES:
                with self.subTest(role=role):
                    fqcn = "thystips.proxmox.%s" % role
                    result = subprocess.run(
                        [ansible_doc, "--type", "role", fqcn, "--json"],
                        cwd=tmp,
                        env=env,
                        capture_output=True,
                        text=True,
                        check=False,
                    )
                    self.assertEqual(result.returncode, 0, result.stderr)
                    doc = json.loads(result.stdout)[fqcn]
                    self.assertEqual(doc["collection"], "thystips.proxmox")
                    options = doc["entry_points"]["main"]["options"]
                    self.assertTrue(options, role)
                    self.assertEqual(set(options), set(self._main(role)))

    def test_repository_startup_guard_runs_with_real_argument_validation(self):
        ansible_playbook = shutil.which("ansible-playbook")
        if ansible_playbook is None:
            self.skipTest("ansible-playbook is required")
        if yaml is None:
            self.skipTest("PyYAML is required")
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            collection_root = tmp_path / "ansible_collections" / "thystips"
            collection_root.mkdir(parents=True)
            (collection_root / "proxmox").symlink_to(REPO_ROOT)
            playbook = tmp_path / "playbook.yml"
            playbook.write_text(yaml.safe_dump([{
                "hosts": "localhost",
                "connection": "local",
                "gather_facts": False,
                "vars": {"ansible_python_interpreter": sys.executable},
                "tasks": [{
                    "name": "Run repository role",
                    "ansible.builtin.include_role": {"name": "thystips.proxmox.repository"},
                }],
            }]), encoding="utf-8")
            env = dict(
                os.environ,
                ANSIBLE_COLLECTIONS_PATH=tmp,
                ANSIBLE_NOCOLOR="1",
                ANSIBLE_LOCAL_TEMP=str(tmp_path / "local"),
                ANSIBLE_REMOTE_TMP=str(tmp_path / "remote"),
                TMPDIR=str(tmp_path),
            )
            result = subprocess.run(
                [ansible_playbook, str(playbook)],
                cwd=tmp,
                env=env,
                capture_output=True,
                text=True,
                check=False,
            )
        output = result.stdout + result.stderr
        self.assertNotEqual(result.returncode, 0, output)
        self.assertIn("Ensure distribution_release is defined for repository setup", output)
        self.assertIn("distribution_release", output)
        self.assertIn("is missing", output)
        self.assertIn("gather_facts", output)
        self.assertNotIn("object of type 'dict' has no attribute", output)
        self.assertNotIn("Error while resolving value for 'argument_spec'", output)
        self.assertIn("changed=0", output)
        self.assertIn("failed=1", output)


if __name__ == "__main__":
    unittest.main()
