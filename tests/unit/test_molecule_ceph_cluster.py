"""Targeted static checks for the multi-node Ceph Molecule scenario."""

import re
import shutil
import tempfile
import unittest
from pathlib import Path

try:
    import yaml
except ImportError:
    yaml = None

REPO_ROOT = Path(__file__).resolve().parents[2]
SCENARIO = REPO_ROOT / "extensions" / "molecule" / "ceph-cluster"
NODES = ["pve-ceph1", "pve-ceph2", "pve-ceph3"]
VOLUMES = ["pve-ceph1-osd", "pve-ceph2-osd", "pve-ceph3-osd"]
OSD_DEVICE = "/dev/disk/by-id/scsi-0QEMU_QEMU_HARDDISK_incus_osd"
TEST_SEQUENCE = [
    "dependency",
    "destroy",
    "syntax",
    "create",
    "prepare",
    "converge",
    "idempotence",
    "verify",
    "destroy",
]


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


class MoleculeCephClusterTest(unittest.TestCase):
    def _assert_create_guardrails(self, play, text):
        self.assertIn("molecule_incus_scenario: ceph-cluster", text)
        self.assertIn("incus list local: -c n --format csv", text)
        self.assertIn(
            "incus storage volume list local:default -c n --format csv", text
        )
        self.assertIn(
            "incus launch {{ item.image }} local:{{ item.name }}", text
        )
        self.assertIn("incus config device add local:{{ item.name }}", text)
        self.assertIn("pool=default source={{ item.osd_volume }}", text)
        self.assertNotRegex(text, r"incus exec \{\{")
        self.assertNotRegex(text, r"incus config device (?:list|add) \{\{")
        self.assertNotRegex(text, r"incus list -c")
        self.assertNotRegex(
            text, r"incus storage volume (?:list|create|show|delete) (?!local:)"
        )
        for task_name in ("Create dedicated OSD block volumes", "Launch Incus instances"):
            self.assertIn("- name: %s" % task_name, text)
        vol_block = text.split("- name: Create dedicated OSD block volumes", 1)[1]
        vol_block = vol_block.split("- name: Launch Incus instances", 1)[0]
        self.assertIn("--type=block", vol_block)
        self.assertIn("size={{ item.osd_disk }}", vol_block)
        self.assertIn("user.molecule-scenario={{ molecule_incus_scenario }}", vol_block)
        self.assertLess(
            text.index("- name: Refuse to adopt pre-existing Incus instances"),
            text.index("- name: Create dedicated OSD block volumes"),
        )
        self.assertLess(
            text.index("- name: Refuse to adopt pre-existing Incus OSD volumes"),
            text.index("- name: Create dedicated OSD block volumes"),
        )
        self.assertLess(
            text.index("- name: Create dedicated OSD block volumes"),
            text.index("- name: Launch Incus instances"),
        )
        self.assertLess(
            text.index("- name: Launch Incus instances"),
            text.index("- name: Attach OSD volume to instance"),
        )

        if play is None:
            return

        self.assertEqual(play[0]["hosts"], "localhost")
        self.assertEqual(play[0]["connection"], "local")
        instances = play[0]["vars"]["molecule_incus_instances"]
        self.assertEqual([vm["name"] for vm in instances], NODES)
        self.assertEqual([vm["osd_volume"] for vm in instances], VOLUMES)
        for vm in instances:
            self.assertEqual(vm["image"], "images:debian/12/cloud")
            self.assertIn("PVE_CEPH_CPU', default='4'", vm["cpu"])
            self.assertIn("PVE_CEPH_MEMORY', default='8GiB'", vm["memory"])
            self.assertIn("PVE_CEPH_DISK', default='20GiB'", vm["disk"])
            self.assertIn("PVE_CEPH_OSD_DISK', default='20GiB'", vm["osd_disk"])

        names = [task["name"] for task in play[0]["tasks"]]
        refuse_vm_idx = names.index("Refuse to adopt pre-existing Incus instances")
        refuse_vol_idx = names.index("Refuse to adopt pre-existing Incus OSD volumes")
        mutating_prefixes = (
            "Create dedicated OSD block volumes",
            "Launch Incus instances",
            "Attach OSD volume to instance",
        )
        for prefix in mutating_prefixes:
            self.assertLess(refuse_vm_idx, names.index(prefix))
            self.assertLess(refuse_vol_idx, names.index(prefix))

        refuse_vms = _task_named(play[0], "Refuse to adopt pre-existing Incus instances")
        self.assertEqual(
            refuse_vms["ansible.builtin.assert"]["that"],
            ["item.name not in _incus_instances.stdout_lines"],
        )
        refuse_vols = _task_named(play[0], "Refuse to adopt pre-existing Incus OSD volumes")
        self.assertEqual(
            refuse_vols["ansible.builtin.assert"]["that"],
            ["item.osd_volume not in _incus_volumes.stdout_lines"],
        )
        create_vols = _task_named(play[0], "Create dedicated OSD block volumes")
        self.assertNotIn("when", create_vols)
        launch = _task_named(play[0], "Launch Incus instances")
        self.assertNotIn("when", launch)
        self.assertIn("--vm", launch["ansible.builtin.command"])
        self.assertIn(
            "-c user.molecule-scenario={{ molecule_incus_scenario }}",
            launch["ansible.builtin.command"],
        )
        attach = _task_named(play[0], "Attach OSD volume to instance")
        self.assertEqual(
            attach["ansible.builtin.command"],
            "incus config device add local:{{ item.name }} "
            "osd disk pool=default source={{ item.osd_volume }}",
        )
        for task in play[0]["tasks"]:
            cmd = task.get("ansible.builtin.command", "")
            if "incus " in cmd:
                self.assertIn("local:", cmd, task["name"])

    def _assert_destroy_guardrails(self, play, text):
        self.assertIn("molecule_incus_scenario: ceph-cluster", text)
        self.assertIn(
            "incus list local: -c n,user.molecule-scenario --format csv", text
        )
        self.assertIn("incus delete --force local:{{ item.name }}", text)
        self.assertIn(
            "incus storage volume show local:default {{ item.osd_volume }}", text
        )
        self.assertIn(
            "incus storage volume delete local:default {{ item.item.osd_volume }}",
            text,
        )
        self.assertNotRegex(text, r"incus delete --force \{\{")
        self.assertNotRegex(
            text, r"incus storage volume (?:list|create|show|delete) (?!local:)"
        )
        self.assertIn(
            "when: (item.name ~ ',' ~ molecule_incus_scenario) "
            "in _incus_instances.stdout_lines",
            text,
        )
        vol_delete_block = text.split("- name: Delete scenario-owned OSD volumes", 1)[1]
        self.assertIn("item.rc == 0", vol_delete_block)
        self.assertIn(
            "(_volume_config.get('config') or {}).get('user.molecule-scenario') "
            "== molecule_incus_scenario",
            vol_delete_block,
        )
        show_block = text.split("- name: Show named OSD volumes", 1)[1]
        show_block = show_block.split("- name: Delete scenario-owned OSD volumes", 1)[0]
        self.assertIn("failed_when: false", show_block)

        if play is None:
            return

        self.assertEqual(play[0]["hosts"], "localhost")
        self.assertEqual(play[0]["connection"], "local")
        instances = play[0]["vars"]["molecule_incus_instances"]
        self.assertEqual([vm["name"] for vm in instances], NODES)
        self.assertEqual([vm["osd_volume"] for vm in instances], VOLUMES)
        delete_vm = _task_named(play[0], "Delete scenario-owned Incus instance")
        self.assertEqual(
            delete_vm["when"],
            "(item.name ~ ',' ~ molecule_incus_scenario) "
            "in _incus_instances.stdout_lines",
        )
        show_vol = _task_named(play[0], "Show named OSD volumes")
        self.assertIs(show_vol["failed_when"], False)
        delete_vol = _task_named(play[0], "Delete scenario-owned OSD volumes")
        self.assertEqual(delete_vol["loop"], "{{ _incus_volumes.results }}")
        self.assertEqual(
            delete_vol["when"],
            [
                "item.rc == 0",
                "(_volume_config.get('config') or {}).get('user.molecule-scenario') "
                "== molecule_incus_scenario",
            ],
        )
        for task in play[0]["tasks"]:
            cmd = task.get("ansible.builtin.command", "")
            if "incus " in cmd:
                self.assertIn("local:", cmd, task["name"])

    def test_molecule_inventory_pins_three_pve_vms_and_full_sequence(self):
        text = (SCENARIO / "molecule.yml").read_text(encoding="utf-8")
        if yaml is not None:
            data = yaml.safe_load(text)
            self.assertEqual(data["driver"]["name"], "default")
            platforms = data["platforms"]
            self.assertEqual([p["name"] for p in platforms], NODES)
            for platform in platforms:
                self.assertEqual(platform["groups"], ["pve"])
            host_vars = data["provisioner"]["inventory"]["host_vars"]
            self.assertEqual(sorted(host_vars), sorted(NODES))
            for node in NODES:
                self.assertEqual(host_vars[node]["ansible_incus_remote"], "local")
                self.assertEqual(
                    host_vars[node]["ansible_connection"], "community.general.incus"
                )
            self.assertEqual(data["scenario"]["test_sequence"], TEST_SEQUENCE)
            playbooks = data["provisioner"]["playbooks"]
            self.assertEqual(
                playbooks,
                {"prepare": "prepare.yml", "converge": "converge.yml", "verify": "verify.yml"},
            )
        else:
            self.assertEqual(
                re.findall(r"(?m)^  - name: (pve-ceph\d)\n    groups:\n      - pve$", text),
                NODES,
            )
            self.assertEqual(text.count("ansible_incus_remote: local"), 3)
            self.assertEqual(text.count("ansible_connection: community.general.incus"), 3)
            match = re.search(r"(?ms)^  test_sequence:\n((?:    - \w+\n)+)", text)
            self.assertIsNotNone(match)
            sequence = re.findall(r"(?m)^    - (\w+)$", match.group(1))
            self.assertEqual(sequence, TEST_SEQUENCE)

    def test_create_refuses_existing_vms_and_volumes_before_mutations(self):
        self._assert_create_guardrails(*_load_play(SCENARIO / "create.yml"))

    def test_destroy_only_deletes_marked_vms_and_volumes_and_ignores_missing(self):
        self._assert_destroy_guardrails(*_load_play(SCENARIO / "destroy.yml"))

    def test_group_vars_enable_cluster_ceph_osd_pool_and_softdog(self):
        gv_text = (SCENARIO / "group_vars" / "all.yml").read_text(encoding="utf-8")
        converge, _ = _load_play(SCENARIO / "converge.yml")
        if yaml is not None:
            gv = yaml.safe_load(gv_text)
            self.assertEqual(gv["pve_group"], "pve")
            self.assertIs(gv["pve_cluster_enabled"], True)
            self.assertIs(gv["pve_ceph_enabled"], True)
            self.assertEqual(gv["pve_ceph_mon_group"], "pve")
            self.assertEqual(gv["pve_ceph_mgr_group"], "pve")
            self.assertEqual(gv["pve_ceph_osds"], [{"device": OSD_DEVICE}])
            self.assertNotIn("/dev/sd", str(gv["pve_ceph_osds"]))
            pools = gv["pve_ceph_pools"]
            self.assertEqual(len(pools), 1)
            pool = pools[0]
            self.assertEqual(pool["autoscale_mode"], "off")
            self.assertIs(type(pool["autoscale_mode"]), str)
            self.assertIn('    autoscale_mode: "off"', gv_text.splitlines())
            self.assertEqual(
                {k: v for k, v in pool.items() if k != "autoscale_mode"},
                {
                    "name": "e2e-rbd",
                    "application": "rbd",
                    "size": 3,
                    "min_size": 2,
                    "pgs": 32,
                },
            )
            self.assertEqual(gv["pve_watchdog"], "softdog")
            self.assertEqual(converge[0]["hosts"], "pve")
            self.assertEqual(
                converge[0]["roles"], [{"role": "thystips.proxmox.proxmox"}]
            )
        else:
            for line in (
                "pve_group: pve",
                "pve_cluster_enabled: true",
                "pve_ceph_enabled: true",
                "pve_ceph_mon_group: pve",
                "pve_ceph_mgr_group: pve",
                "pve_watchdog: softdog",
                "  - device: %s" % OSD_DEVICE,
                "  - name: e2e-rbd",
                "    application: rbd",
                "    size: 3",
                "    min_size: 2",
                "    pgs: 32",
                '    autoscale_mode: "off"',
            ):
                self.assertIn(line, gv_text.splitlines())
            self.assertNotIn("device: /dev/sd", gv_text)

    def test_prepare_installs_openssh_server_before_fuse(self):
        play, text = _load_play(SCENARIO / "prepare.yml")
        if yaml is not None:
            self.assertEqual(play[0]["hosts"], "pve")
            self.assertIs(play[0]["become"], True)
            apt_tasks = [
                (idx, task["ansible.builtin.apt"])
                for idx, task in enumerate(play[0]["tasks"])
                if "ansible.builtin.apt" in task
                and task["ansible.builtin.apt"].get(
                    "name", task["ansible.builtin.apt"].get("package")
                ) == "openssh-server"
            ]
            self.assertEqual(len(apt_tasks), 1)
            apt_idx, apt_args = apt_tasks[0]
            self.assertEqual(apt_args["state"], "present")
            self.assertIs(apt_args["update_cache"], True)
            fuse_idx = next(
                idx
                for idx, task in enumerate(play[0]["tasks"])
                if task.get("name") == "Create FUSE device within containers"
            )
            self.assertLess(apt_idx, fuse_idx)
        else:
            match = re.search(
                r"(?msi)^    - name: [^\n]*openssh[^\n]*\n(.*?)(?=^    - name:|\Z)",
                text,
            )
            self.assertIsNotNone(match)
            block = match.group(1)
            self.assertIn("ansible.builtin.apt:", block)
            self.assertRegex(block, r"(?m)^\s+(?:name|package): openssh-server$")
            self.assertRegex(block, r"(?m)^\s+state: present$")
            self.assertRegex(block, r"(?m)^\s+update_cache: true$")
            self.assertLess(
                match.start(),
                text.index("- name: Create FUSE device within containers"),
            )

    def test_verify_requires_quorum_ceph_health_mon_mgr_osds_and_pool(self):
        play, text = _load_play(SCENARIO / "verify.yml")
        for expr in (
            "_ceph.health.status == 'HEALTH_OK'",
            "_ceph.monmap.num_mons == 3",
            "_ceph.quorum | length == 3",
            "_ceph.mgrmap.available | bool",
            "_ceph.mgrmap.num_standbys == 2",
            "_ceph.osdmap.num_osds == 3",
            "_ceph.osdmap.num_up_osds == 3",
            "_ceph.osdmap.num_in_osds == 3",
            "_ceph.pgmap.inactive_pgs_ratio | default(0) == 0",
            "_pool.pool_name == 'e2e-rbd'",
            "_pool.size | int == 3",
            "_pool.min_size | int == 2",
            "_pool.pg_num | int == 32",
            "_pool.pg_autoscale_mode == 'off'",
            "_osd_device.stat.exists",
            "_osd_device.stat.isblk | default(false)",
        ):
            self.assertIn(expr, text)
        for obsolete in (
            "monmap.mons",
            "mgrmap.standbys",
            "mgrmap.active_name",
            "osdmap.osdmap",
            "inactive_pgs_ratio | default(1)",
            "inactive_pgs_ratio') | default(1)",
        ):
            self.assertNotIn(obsolete, text)

        stripped = [line.strip() for line in text.splitlines()]
        self.assertIn("path: %s" % OSD_DEVICE, stripped)
        self.assertIn("follow: true", stripped)
        self.assertNotIn("path: /dev/sdb", stripped)
        if play is None:
            return

        node_play = next(p for p in play if p["hosts"] == "pve")
        osd_stat = _task_named(node_play, "Check OSD block device is visible")
        self.assertEqual(
            osd_stat["ansible.builtin.stat"], {"path": OSD_DEVICE, "follow": True}
        )
        osd_assert = _task_named(node_play, "Assert OSD block device exists")
        self.assertEqual(
            osd_assert["ansible.builtin.assert"]["that"],
            ["_osd_device.stat.exists", "_osd_device.stat.isblk | default(false)"],
        )
        ceph_play = next(p for p in play if p["hosts"] == "pve-ceph1")
        quorum = _task_named(ceph_play, "Assert cluster has quorum and three nodes")
        self.assertEqual(
            quorum["ansible.builtin.assert"]["that"],
            [
                '_pvecm_status.stdout is regex("(?m)^Quorate:[ \\t]+Yes[ \\t]*$")',
                '_pvecm_status.stdout is regex("(?m)^Nodes:[ \\t]+3[ \\t]*$")',
            ],
        )
        health = _task_named(ceph_play, "Assert Ceph health, monitors, managers and OSDs")
        expected = [
            "_ceph.health.status == 'HEALTH_OK'",
            "_ceph.monmap.num_mons == 3",
            "_ceph.quorum | length == 3",
            "_ceph.mgrmap.available | bool",
            "_ceph.mgrmap.num_standbys == 2",
            "_ceph.osdmap.num_osds == 3",
            "_ceph.osdmap.num_up_osds == 3",
            "_ceph.osdmap.num_in_osds == 3",
            "_ceph.pgmap.inactive_pgs_ratio | default(0) == 0",
        ]
        self.assertEqual(health["ansible.builtin.assert"]["that"], expected)
        until = _task_named(ceph_play, "Collect Ceph status until cluster converges")
        for fragment in (
            "HEALTH_OK",
            "monmap.num_mons",
            "quorum",
            "mgrmap.num_standbys",
            "osdmap.num_osds",
            "osdmap.num_up_osds",
            "osdmap.num_in_osds",
            "pgmap.inactive_pgs_ratio",
        ):
            self.assertIn(fragment, until["until"])
        self.assertRegex(
            until["until"], r"pgmap\.inactive_pgs_ratio'\) \| default\(0, true\)\) == 0"
        )
        pool = _task_named(ceph_play, "Assert e2e-rbd pool configuration")
        self.assertEqual(
            pool["ansible.builtin.assert"]["that"],
            [
                "_pool.pool_name == 'e2e-rbd'",
                "_pool.size | int == 3",
                "_pool.min_size | int == 2",
                "_pool.pg_num | int == 32",
                "_pool.pg_autoscale_mode == 'off'",
                "_pool.application_metadata.rbd is defined",
            ],
        )

    def test_mutation_on_temp_copy_detects_removed_volume_marker_and_guard(self):
        with tempfile.TemporaryDirectory() as tmp:
            scenario = Path(tmp) / "ceph-cluster"
            shutil.copytree(SCENARIO, scenario)

            with self.subTest(mutation="create-volume-marker"):
                create_path = scenario / "create.yml"
                original = create_path.read_text(encoding="utf-8")
                marker_line = "        user.molecule-scenario={{ molecule_incus_scenario }}\n"
                self.assertEqual(original.count(marker_line), 1)
                create_path.write_text(
                    original.replace(marker_line, ""), encoding="utf-8"
                )
                with self.assertRaises(AssertionError):
                    self._assert_create_guardrails(*_load_play(create_path))

            with self.subTest(mutation="destroy-volume-marker-guard"):
                destroy_path = scenario / "destroy.yml"
                original = destroy_path.read_text(encoding="utf-8")
                guard_line = (
                    "        - (_volume_config.get('config') or {})"
                    ".get('user.molecule-scenario') == molecule_incus_scenario\n"
                )
                self.assertEqual(original.count(guard_line), 1)
                destroy_path.write_text(
                    original.replace(guard_line, ""), encoding="utf-8"
                )
                with self.assertRaises(AssertionError):
                    self._assert_destroy_guardrails(*_load_play(destroy_path))


if __name__ == "__main__":
    unittest.main()
