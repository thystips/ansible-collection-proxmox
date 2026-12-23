"""Contract checks for role argument specs."""

import json
import os
import shutil
import subprocess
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


if __name__ == "__main__":
    unittest.main()
