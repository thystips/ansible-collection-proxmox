"""Targeted static checks for the Molecule Incus scenario guardrails."""

import os
import re
import subprocess
import tempfile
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
        self.assertIn(
            "incus exec local:{{ item.name }} -- mkdir -p /usr/lib/modules", text
        )
        self.assertIn("path=/usr/lib/modules/{{ ansible_facts['kernel'] }}", text)
        self.assertIn("readonly=true", text)
        self.assertLess(
            text.index("Create mount parent for kernel modules"),
            text.index("Bind host kernel modules directory read-only"),
        )
        if play is not None:
            names = [task["name"] for task in play[0]["tasks"]]
            opt_in = _task_named(play[0], "Require explicit opt-in for privileged container")
            self.assertEqual(opt_in["ansible.builtin.assert"]["that"], [condition])
            self.assertLess(
                names.index("Require explicit opt-in for privileged container"),
                names.index("Launch Incus instance"),
            )
            parent = _task_named(play[0], "Create mount parent for kernel modules")
            self.assertIn(
                "mkdir -p /usr/lib/modules", parent["ansible.builtin.command"]
            )
            bind = _task_named(
                play[0], "Bind host kernel modules directory read-only"
            )
            self.assertIn(
                "path=/usr/lib/modules/{{ ansible_facts['kernel'] }}",
                bind["ansible.builtin.command"],
            )
            self.assertIn("readonly=true", bind["ansible.builtin.command"])
            self.assertLess(
                names.index("Create mount parent for kernel modules"),
                names.index("Bind host kernel modules directory read-only"),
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

    def test_prepare_keeps_ha_stopped_for_none_watchdog(self):
        task_name = "Prevent PVE HA services from starting during package installation"
        ha_units = ("pve-ha-lrm", "pve-ha-lrm.service", "pve-ha-crm", "pve-ha-crm.service")
        expected_script = (
            "#!/bin/sh\n"
            'case "$1" in\n'
            "    pve-ha-lrm|pve-ha-lrm.service|pve-ha-crm|pve-ha-crm.service) exit 101 ;;\n"
            "esac\n"
            "exit 0\n"
        )

        for scenario in INSTANCES:
            with self.subTest(scenario=scenario):
                group_vars_path = SCENARIOS / scenario / "group_vars" / "all.yml"
                prepare_path = SCENARIOS / scenario / "prepare.yml"
                if yaml is not None:
                    group_vars = yaml.safe_load(group_vars_path.read_text(encoding="utf-8"))
                    self.assertEqual(group_vars["pve_watchdog"], "none")
                    play, _text = _load_play(prepare_path)
                    self.assertEqual(play[0]["hosts"], "localhost")
                    self.assertNotIn("policy-rc.d", str(play[0]["tasks"]))
                    self.assertEqual(play[1]["hosts"], "pve")
                    self.assertIs(play[1]["become"], True)
                    stat = _task_named(play[1], "Check for an existing invoke-rc.d policy")
                    self.assertEqual(
                        stat["ansible.builtin.stat"], {"path": "/usr/sbin/policy-rc.d"}
                    )
                    self.assertEqual(stat["register"], "_policy_rc_d")
                    refuse = _task_named(
                        play[1], "Refuse to overwrite an existing invoke-rc.d policy"
                    )
                    self.assertEqual(
                        refuse["ansible.builtin.assert"]["that"],
                        ["not _policy_rc_d.stat.exists"],
                    )
                    copy_args = _task_named(play[1], task_name)["ansible.builtin.copy"]
                    self.assertEqual(copy_args["dest"], "/usr/sbin/policy-rc.d")
                    self.assertEqual(copy_args["mode"], "0755")
                    script = copy_args["content"]
                else:
                    self.assertIn("pve_watchdog: none", group_vars_path.read_text(encoding="utf-8"))
                    match = re.search(
                        r"(?m)^    - name: " + re.escape(task_name) + r"\n"
                        r"      ansible\.builtin\.copy:\n"
                        r"        dest: /usr/sbin/policy-rc\.d\n"
                        r'        mode: "0755"\n'
                        r"        content: \|\n"
                        r"((?:^          .*\n)+)",
                        prepare_path.read_text(encoding="utf-8"),
                    )
                    self.assertIsNotNone(match)
                    script = "".join(line[10:] + "\n" for line in match.group(1).splitlines())

                self.assertEqual(script, expected_script)
                self.assertTrue(script.startswith("#!/bin/sh\n"), script)
                with tempfile.TemporaryDirectory() as tmp:
                    policy = Path(tmp) / "policy-rc.d"
                    policy.write_text(script, encoding="utf-8")
                    policy.chmod(0o755)

                    syntax = subprocess.run(["sh", "-n", str(policy)], capture_output=True, text=True)
                    self.assertEqual(syntax.returncode, 0, syntax.stderr)

                    for unit in ha_units:
                        for action in ("start", "restart", "stop"):
                            rc = subprocess.run([str(policy), unit, action], check=False).returncode
                            self.assertEqual(rc, 101, (unit, action))
                    for unit in ("watchdog-mux", "pveproxy", "ssh"):
                        rc = subprocess.run([str(policy), unit, "start"], check=False).returncode
                        self.assertEqual(rc, 0, unit)

                    # Exercise the real Debian maintainer-script helper against the
                    # generated policy via DPKG_ROOT (no systemd or PVE required).
                    invoke = Path("/usr/bin/deb-systemd-invoke")
                    if invoke.is_file():
                        root = Path(tmp) / "root"
                        root_policy = root / "usr" / "sbin" / "policy-rc.d"
                        root_policy.parent.mkdir(parents=True)
                        root_policy.write_text(script, encoding="utf-8")
                        root_policy.chmod(0o755)
                        env = {**os.environ, "DPKG_ROOT": str(root)}
                        for unit in ("pve-ha-lrm.service", "pve-ha-crm.service"):
                            res = subprocess.run(
                                [str(invoke), "start", unit],
                                env=env,
                                capture_output=True,
                                text=True,
                                check=False,
                            )
                            self.assertEqual(res.returncode, 0, res.stderr)
                            self.assertIn("returned 101, not running", res.stderr)

    def test_no_content_dir_storage_is_disabled(self):
        for scenario in INSTANCES:
            with self.subTest(scenario=scenario):
                text = (SCENARIOS / scenario / "group_vars" / "all.yml").read_text(encoding="utf-8")
                if yaml is not None:
                    storages = yaml.safe_load(text)["pve_storages"]
                    storage = next(s for s in storages if s["name"] == "no-content-dir")
                    self.assertIs(storage.get("disable"), True)
                    self.assertFalse(storage.get("content"))
                else:
                    match = re.search(
                        r"(?ms)^  - name: no-content-dir\n(.*?)(?=^  - name:|\Z)",
                        text,
                    )
                    self.assertIsNotNone(match)
                    self.assertRegex(match.group(1), r"(?m)^    disable: true$")
                    self.assertNotRegex(match.group(1), r"(?m)^    content:")

    def test_dir_storage_uses_prune_backups_not_maxfiles(self):
        expected_prune = [{"option": "keep-last", "value": 4}]
        for scenario in INSTANCES:
            with self.subTest(scenario=scenario):
                path = SCENARIOS / scenario / "group_vars" / "all.yml"
                text = path.read_text(encoding="utf-8")
                self.assertNotRegex(text, r"(?m)^\s+maxfiles:")
                if yaml is not None:
                    storages = yaml.safe_load(text)["pve_storages"]
                    for storage in storages:
                        self.assertNotIn("maxfiles", storage)
                    dir1 = next(s for s in storages if s["name"] == "dir1")
                    self.assertEqual(dir1.get("prune_backups"), expected_prune)
                    self.assertIs(type(dir1["prune_backups"][0]["value"]), int)
                else:
                    match = re.search(
                        r"(?ms)^  - name: dir1\n(.*?)(?=^  - name:|\Z)",
                        text,
                    )
                    self.assertIsNotNone(match)
                    self.assertRegex(
                        match.group(1),
                        r"(?m)^    prune_backups:\n"
                        r"      - option: keep-last\n"
                        r"        value: 4$",
                    )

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
