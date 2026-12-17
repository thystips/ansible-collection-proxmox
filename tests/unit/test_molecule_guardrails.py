"""Targeted static checks for the Molecule Incus scenario guardrails."""

import re
import unittest
from pathlib import Path

try:
    import yaml
except ImportError:
    yaml = None

REPO_ROOT = Path(__file__).resolve().parents[2]
SCENARIOS = REPO_ROOT / "extensions" / "molecule"
INSTANCES = {"default": "pve-node1", "vm": "pve-vm1"}


def _load_play(path):
    text = path.read_text(encoding="utf-8")
    if yaml is not None:
        return yaml.safe_load(text), text
    return None, text


def _task_named(play, name):
    for task in play["tasks"]:
        if task.get("name") == name:
            return task
    raise AssertionError("task not found: %s" % name)


class MoleculeGuardrailsTest(unittest.TestCase):
    def test_create_pins_local_remote_refuses_adoption_and_marks_instances(self):
        for scenario, instance in INSTANCES.items():
            with self.subTest(scenario=scenario):
                play, text = _load_play(SCENARIOS / scenario / "create.yml")
                self.assertIn("molecule_incus_scenario: %s" % scenario, text)
                self.assertIn("incus list local: -c n --format csv", text)
                self.assertIn(
                    "incus launch {{ item.image }} local:%s" % ("{{ item.name }}"),
                    text,
                )
                self.assertIn(
                    "-c user.molecule-scenario={{ molecule_incus_scenario }}", text
                )
                self.assertNotRegex(text, r"incus exec \{\{")
                self.assertNotRegex(text, r"incus config device (?:list|add) \{\{")
                self.assertNotRegex(text, r"incus list -c")
                if scenario == "vm":
                    self.assertNotRegex(text, r"security\.privileged\s*[:=]")

                if play is not None:
                    self.assertEqual(play[0]["hosts"], "localhost")
                    self.assertEqual(play[0]["connection"], "local")
                    refuse = _task_named(play[0], "Refuse to adopt pre-existing Incus instances")
                    self.assertEqual(
                        refuse["ansible.builtin.assert"]["that"],
                        ["item.name not in _incus_instances.stdout_lines"],
                    )
                    launch = _task_named(play[0], "Launch Incus instance")
                    self.assertNotIn("when", launch)
                    self.assertIn("local:{{ item.name }}", launch["ansible.builtin.command"])
                    for task in play[0]["tasks"]:
                        cmd = task.get("ansible.builtin.command", "")
                        if "incus " in cmd:
                            self.assertIn("local:", cmd, task["name"])

    def test_destroy_only_deletes_scenario_marked_instances_on_local(self):
        for scenario, _instance in INSTANCES.items():
            with self.subTest(scenario=scenario):
                play, text = _load_play(SCENARIOS / scenario / "destroy.yml")
                self.assertIn("molecule_incus_scenario: %s" % scenario, text)
                self.assertIn(
                    "incus list local: -c n,user.molecule-scenario --format csv", text
                )
                self.assertIn("incus delete --force local:{{ item.name }}", text)
                self.assertNotRegex(text, r"incus delete --force \{\{")
                if play is not None:
                    self.assertEqual(play[0]["hosts"], "localhost")
                    self.assertEqual(play[0]["connection"], "local")
                    delete = _task_named(play[0], "Delete scenario-owned Incus instance")
                    self.assertEqual(
                        delete["when"],
                        "(item.name ~ ',' ~ molecule_incus_scenario) "
                        "in _incus_instances.stdout_lines",
                    )

    def test_default_privileged_container_requires_explicit_opt_in(self):
        play, text = _load_play(SCENARIOS / "default" / "create.yml")
        condition = (
            "lookup('ansible.builtin.env', 'PVE_MOLECULE_ALLOW_PRIVILEGED') "
            "in ['1', 'true', 'yes']"
        )
        self.assertIn("security.privileged=true", text)
        self.assertIn(condition, text)
        if play is not None:
            names = [task["name"] for task in play[0]["tasks"]]
            opt_in = _task_named(play[0], "Require explicit opt-in for privileged container")
            self.assertEqual(opt_in["ansible.builtin.assert"]["that"], [condition])
            self.assertLess(
                names.index("Require explicit opt-in for privileged container"),
                names.index("Launch Incus instance"),
            )

    def test_prepare_localhost_delegation_never_sudos_on_host(self):
        for scenario in INSTANCES:
            with self.subTest(scenario=scenario):
                play, _text = _load_play(SCENARIOS / scenario / "prepare.yml")
                if play is not None:
                    self.assertEqual(play[0]["connection"], "local")
                    self.assertTrue(play[1]["become"])
                    tls = _task_named(play[1], "Generate per-host TLS material signed by the test CA")
                    self.assertEqual(tls["delegate_to"], "localhost")
                    self.assertIs(tls["become"], False)
                else:
                    block = re.search(
                        r"(?ms)^    - name: Generate per-host TLS material.*?(?=^    - name:|\Z)",
                        (SCENARIOS / scenario / "prepare.yml").read_text(encoding="utf-8"),
                    ).group(0)
                    self.assertIn("become: false", block)
                    self.assertIn("delegate_to: localhost", block)

    def test_molecule_inventory_and_gitignore_pin_local_and_ignore_certs(self):
        molecule_yml = yaml is not None
        for scenario in INSTANCES:
            with self.subTest(scenario=scenario):
                text = (SCENARIOS / scenario / "molecule.yml").read_text(encoding="utf-8")
                if molecule_yml:
                    data = yaml.safe_load(text)
                    host_vars = data["provisioner"]["inventory"]["host_vars"][INSTANCES[scenario]]
                    self.assertEqual(host_vars["ansible_incus_remote"], "local")
                    self.assertEqual(
                        host_vars["ansible_connection"], "community.general.incus"
                    )
                else:
                    self.assertIn("ansible_incus_remote: local", text)
                verify, verify_text = _load_play(SCENARIOS / scenario / "verify.yml")
                if verify is not None:
                    self.assertEqual(verify[0]["hosts"], "pve")
                    self.assertIs(verify[0].get("become"), True)
                else:
                    self.assertIn(
                        "- name: Verify\n  hosts: pve\n  become: true\n", verify_text
                    )
        gitignore = (REPO_ROOT / ".gitignore").read_text(encoding="utf-8").splitlines()
        self.assertIn("extensions/molecule/**/files/", gitignore)


if __name__ == "__main__":
    unittest.main()
