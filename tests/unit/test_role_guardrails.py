"""Structural and Ansible/Jinja evaluation checks for role guardrails."""

import contextlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
ROLES = REPO_ROOT / "roles"

try:
    import yaml
except ImportError:
    yaml = None

try:
    from ansible import constants as ansible_constants
    from ansible.parsing.dataloader import DataLoader
    from ansible.template import Templar, trust_as_template
    from ansible.utils.collection_loader._collection_finder import _AnsibleCollectionFinder
except ImportError:
    DataLoader = Templar = trust_as_template = None


def _has_json_query():
    try:
        import jmespath  # noqa: F401
    except ImportError:
        return False
    return any(
        (Path(base) / "ansible_collections" / "community" / "general" / "plugins" / "filter" / "json_query.py").is_file()
        for base in ansible_constants.COLLECTIONS_PATHS
    )


@contextlib.contextmanager
def _collection_finder():
    """Expose installed collections to Templar despite ansible_collections stubs from other test modules."""
    saved = {
        name: sys.modules.pop(name)
        for name in list(sys.modules)
        if name == "ansible_collections" or name.startswith("ansible_collections.")
    }
    _AnsibleCollectionFinder(paths=ansible_constants.COLLECTIONS_PATHS)._install()
    try:
        yield
    finally:
        _AnsibleCollectionFinder._remove()
        for name in list(sys.modules):
            if name == "ansible_collections" or name.startswith("ansible_collections."):
                del sys.modules[name]
        sys.modules.update(saved)


def _load_tasks(path):
    if yaml is None:
        raise unittest.SkipTest("PyYAML is required to parse role task files")
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    return {task["name"]: task for task in data}


def _eval_when(templar, when, variables):
    """Evaluate an Ansible task's `when` (string or list) like Ansible does."""
    conditions = when if isinstance(when, list) else [when]
    scoped = templar.copy_with_new_env(available_variables=variables)
    return all(scoped.evaluate_conditional(trust_as_template(cond)) for cond in conditions)


@unittest.skipIf(yaml is None or Templar is None, "PyYAML and ansible-core are required")
class RoleGuardrailsTest(unittest.TestCase):
    def setUp(self):
        self.templar = Templar(loader=DataLoader())

    def eval_expr(self, expression, **variables):
        expression = expression.strip()
        if expression.startswith("{{") and expression.endswith("}}"):
            expression = expression[2:-2].strip()
        scoped = self.templar.copy_with_new_env(available_variables=variables)
        return scoped.evaluate_expression(trust_as_template(expression))

    def eval_cond(self, condition, **variables):
        scoped = self.templar.copy_with_new_env(available_variables=variables)
        return scoped.evaluate_conditional(trust_as_template(condition))

    def eval_when(self, task, **variables):
        return _eval_when(self.templar, task.get("when", True), variables)

    def test_cluster_found_clusters_union_covers_three_cases(self):
        tasks = _load_tasks(ROLES / "cluster" / "tasks" / "pve_cluster_config.yml")
        collect = tasks["Identify all clusters that the hosts in the specified group may be in"]
        expr = collect["ansible.builtin.set_fact"]["_pve_found_clusters"]
        self.assertIn("union", expr)

        def simulate(hostvars, target="pve"):
            found = None
            variables = {
                "groups": {"proxmox": ["node1", "node2"]},
                "hostvars": hostvars,
                "pve_group": "proxmox",
                "pve_cluster_clustername": target,
                "inventory_hostname": "node1",
                "_init_node": "node1",
                "ansible_check_mode": False,
            }
            for host in ("node1", "node2"):
                variables["item"] = host
                if self.eval_when(collect, **variables):
                    ctx = dict(variables)
                    if found is not None:
                        ctx["_pve_found_clusters"] = found
                    found = self.eval_expr(expr, **ctx)
            if found is not None:
                variables["_pve_found_clusters"] = found
            if "_pve_active_cluster" in hostvars.get("node1", {}):
                variables["_pve_active_cluster"] = hostvars["node1"]["_pve_active_cluster"]
            return found, variables

        # Case 1: greenfield -> stays undefined, creation allowed on _init_node.
        found, ctx = simulate({"node1": {}, "node2": {}})
        self.assertIsNone(found)
        for assertion in ("(_pve_found_clusters | default([]) | length) <= 1",):
            self.assertTrue(self.eval_cond(assertion, **ctx))
        self.assertTrue(self.eval_when(tasks["Initialize a Proxmox cluster"], **ctx))
        self.assertFalse(self.eval_when(tasks["Add remaining nodes to the cluster"], **ctx))
        self.assertTrue(self.eval_when(tasks["Add remaining nodes to the cluster"], **dict(ctx, inventory_hostname="node2")))

        # Case 2: single existing cluster -> detected once, name checked, join allowed.
        found, ctx = simulate({
            "node1": {"_pve_active_cluster": "pve"},
            "node2": {},
        })
        self.assertEqual(found, ["pve"])
        self.assertFalse(self.eval_when(tasks["Initialize a Proxmox cluster"], **ctx))
        ctx["inventory_hostname"] = "node2"
        ctx.pop("_pve_active_cluster")
        self.assertTrue(self.eval_when(tasks["Add remaining nodes to the cluster"], **ctx))
        self.assertFalse(self.eval_cond("_pve_found_clusters[0] == pve_cluster_clustername", **dict(ctx, pve_cluster_clustername="other")))

        # Case 3: two distinct clusters -> rejected by the <= 1 assertion.
        found, ctx = simulate({
            "node1": {"_pve_active_cluster": "c1"},
            "node2": {"_pve_active_cluster": "c2"},
        })
        self.assertEqual(len(found), 2)
        self.assertFalse(self.eval_cond("(_pve_found_clusters | default([]) | length) <= 1", **ctx))

    def test_cluster_quorum_wait_skipped_only_for_greenfield_check_mode(self):
        wait = _load_tasks(ROLES / "cluster" / "tasks" / "pve_cluster_config.yml")[
            "Wait for quorum on initialization node"
        ]
        self.assertTrue(self.eval_when(wait, inventory_hostname="node1", _init_node="node1", ansible_check_mode=False))
        self.assertFalse(self.eval_when(wait, inventory_hostname="node1", _init_node="node1", ansible_check_mode=True))
        self.assertTrue(self.eval_when(
            wait,
            inventory_hostname="node1",
            _init_node="node1",
            ansible_check_mode=True,
            _pve_found_clusters=["pve"],
        ))
        self.assertFalse(self.eval_when(
            wait,
            inventory_hostname="node2",
            _init_node="node1",
            ansible_check_mode=False,
            _pve_found_clusters=["pve"],
        ))

    def test_metrics_cluster_guard_and_non_empty_list(self):
        metric = _load_tasks(ROLES / "pve" / "tasks" / "metrics.yml")["Add metric servers"]
        servers = [{"id": "graphite", "server": "127.0.0.1"}]
        self.assertTrue(self.eval_when(
            metric, pve_cluster_enabled="no", inventory_hostname="node2", _init_node="node1", pve_metric_servers=servers
        ))
        self.assertTrue(self.eval_when(
            metric, pve_cluster_enabled="yes", inventory_hostname="node1", _init_node="node1", pve_metric_servers=servers
        ))
        self.assertFalse(self.eval_when(
            metric, pve_cluster_enabled=True, inventory_hostname="node2", _init_node="node1", pve_metric_servers=servers
        ))
        self.assertFalse(self.eval_when(
            metric, pve_cluster_enabled=False, inventory_hostname="node1", _init_node="node1", pve_metric_servers=[]
        ))
        self.assertFalse(self.eval_when(
            metric, pve_cluster_enabled=False, inventory_hostname="node1", _init_node="node1"
        ))

    def test_pve_elected_init_node_outside_play_fails_locally(self):
        tasks = list(_load_tasks(ROLES / "pve" / "tasks" / "main.yml").values())
        names = [task["name"] for task in tasks]
        guard = tasks[names.index("Ensure the elected cluster configuration node is part of this play")]
        self.assertGreater(names.index(guard["name"]), names.index("Fall back to the first host of pve_group (greenfield or single node)"))
        self.assertLess(names.index(guard["name"]), names.index("Manage PVE access (pools, roles, groups, users, ACLs)"))
        self.assertFalse(self.eval_when(guard, pve_cluster_enabled=False, _init_node="node1", ansible_play_hosts=["node2"]))
        self.assertTrue(self.eval_when(guard, pve_cluster_enabled=True, _init_node="node1", ansible_play_hosts=["node1"]))
        self.assertFalse(self.eval_cond("_init_node in ansible_play_hosts", _init_node="node1", ansible_play_hosts=["node2"]))

        ansible_playbook = shutil.which("ansible-playbook") or str(Path(sys.executable).with_name("ansible-playbook"))
        if not Path(ansible_playbook).is_file():
            self.skipTest("ansible-playbook binary not available")
        play = [{
            "hosts": "localhost",
            "gather_facts": False,
            "tasks": [guard],
        }]
        with tempfile.TemporaryDirectory() as tmp:
            playbook = Path(tmp) / "guard.yml"
            playbook.write_text(yaml.safe_dump(play), encoding="utf-8")
            missing = subprocess.run(
                [ansible_playbook, "-i", "localhost,", "-c", "local", str(playbook), "-e",
                 '{"pve_cluster_enabled": true, "_init_node": "absent-node"}'],
                capture_output=True, text=True, check=False,
            )
            self.assertNotEqual(missing.returncode, 0, missing.stdout + missing.stderr)
            self.assertIn("absent-node", missing.stdout + missing.stderr)
            present = subprocess.run(
                [ansible_playbook, "-i", "localhost,", "-c", "local", str(playbook), "-e",
                 '{"pve_cluster_enabled": true, "_init_node": "localhost"}'],
                capture_output=True, text=True, check=False,
            )
            self.assertEqual(present.returncode, 0, present.stdout + present.stderr)

    def test_ssh_dropin_ends_with_match_all_and_keeps_validate(self):
        dropin = _load_tasks(ROLES / "cluster" / "tasks" / "ssh_cluster_config.yml")[
            "Allow root logins from PVE cluster hosts"
        ]
        self.assertEqual(dropin["ansible.builtin.blockinfile"]["validate"], "/usr/sbin/sshd -t -f %s")
        rendered = self.templar.copy_with_new_env(available_variables={
            "groups": {"proxmox": ["node1", "node2"]},
            "pve_group": "proxmox",
            "hostvars": {
                "node1": {"pve_cluster_ssh_addrs": ["10.0.0.1", "node1"]},
                "node2": {"pve_cluster_ssh_addrs": ["10.0.0.2", "node2"]},
            },
        }).template(trust_as_template(dropin["ansible.builtin.blockinfile"]["content"]))
        lines = [line for line in rendered.splitlines() if line.strip()]
        self.assertEqual(lines, [
            "Match Address 10.0.0.1,node1",
            "  PermitRootLogin prohibit-password",
            "Match Address 10.0.0.2,node2",
            "  PermitRootLogin prohibit-password",
            "Match all",
        ])

    def test_ceph_initial_monitor_intersection_and_empty_assertion(self):
        tasks = _load_tasks(ROLES / "ceph" / "tasks" / "main.yml")
        select = tasks["Select initial Ceph monitor from pve_ceph_nodes"]
        expr = select["ansible.builtin.set_fact"]["_ceph_init_mon"]
        check = tasks["Ensure at least one Ceph monitor host is in pve_ceph_nodes"]["ansible.builtin.assert"]["that"][0]

        mon2 = self.eval_expr(expr, groups={"mons": ["mon1", "mon2"], "nodes": ["mon2", "mon3"]}, pve_ceph_mon_group="mons", pve_ceph_nodes="nodes")
        self.assertEqual(mon2, "mon2")
        self.assertTrue(self.eval_cond(check, _ceph_init_mon=mon2))

        ordered = self.eval_expr(expr, groups={"mons": ["mon1", "mon2"], "nodes": ["mon2", "mon1"]}, pve_ceph_mon_group="mons", pve_ceph_nodes="nodes")
        self.assertEqual(ordered, "mon1")

        empty = self.eval_expr(expr, groups={"mons": ["mon1"], "nodes": ["mon3"]}, pve_ceph_mon_group="mons", pve_ceph_nodes="nodes")
        self.assertEqual(empty, "")
        self.assertFalse(self.eval_cond(check, _ceph_init_mon=empty))

        self.assertEqual(tasks["Initialize Ceph configuration and first monitor"]["when"], "inventory_hostname == _ceph_init_mon")
        self.assertEqual(tasks["Create additional Ceph monitors"]["when"], [
            "inventory_hostname != _ceph_init_mon",
            "inventory_hostname in groups[pve_ceph_mon_group]",
        ])
        self.assertNotIn("groups[pve_ceph_mon_group][0]", (ROLES / "ceph" / "tasks" / "main.yml").read_text(encoding="utf-8"))

    def test_ceph_review_guards_and_readme_example(self):
        ceph_dir = ROLES / "ceph"
        raw = (ceph_dir / "tasks" / "main.yml").read_text(encoding="utf-8")
        parsed = yaml.safe_load(raw)
        top_names = [t["name"] for t in parsed]
        self.assertLess(
            top_names.index("Ensure Ceph monitors are in the current play batch with network facts for CephFS mounts"),
            top_names.index("Initialize Ceph configuration and first monitor"),
        )
        flat = {}
        stack = list(parsed)
        while stack:
            task = stack.pop()
            flat[task["name"]] = task
            for section in ("block", "always", "rescue"):
                stack.extend(task.get(section, []))
        self.assertNotIn("realpath", raw)
        osd_resolve = flat["Resolve configured OSD devices on the target host"]
        self.assertEqual(osd_resolve["ansible.builtin.stat"], {"path": "{{ item.device }}"})
        self.assertEqual(osd_resolve["loop"], "{{ pve_ceph_osds }}")
        self.assertEqual(osd_resolve["register"], "_ceph_osd_stats")
        osd_diff = flat["Generate list of unprovisioned OSDs"]
        self.assertEqual(osd_diff["loop"], "{{ _ceph_osd_stats.results }}")
        self.assertIn("+ [item.item]", osd_diff["ansible.builtin.set_fact"]["_ceph_osds_diff"])
        osd_when = osd_diff["when"]
        self.assertIn("item.item.device not in _existing_ceph_osds", osd_when)
        self.assertIn("(item.stat.lnk_source | default(item.item.device)) not in _existing_ceph_osds", osd_when)
        for existing, device, stat_result, expected in (
            (["/dev/sdb"], "/dev/disk/by-id/scsi-remote-disk", {"exists": True, "islnk": True, "lnk_source": "/dev/sdb"}, False),
            (["/dev/sdb"], "/dev/sdb", {"exists": True, "islnk": False}, False),
            (["/dev/sdb"], "/dev/disk/by-id/scsi-new-disk", {"exists": True, "islnk": True, "lnk_source": "/dev/sdc"}, True),
            (["/dev/sdb"], "/dev/sdc", {"exists": True, "isblk": True}, True),
            (["/dev/sdb"], "/dev/disk/by-id/scsi-missing-disk", {"exists": False}, True),
        ):
            self.assertEqual(
                self.eval_when(
                    osd_diff,
                    item={"item": {"device": device, "encrypted": True}, "stat": stat_result},
                    _existing_ceph_osds=existing,
                ),
                expected,
                (device, stat_result),
            )
        crush_regexp = flat["Modify local crushmap for rules that should be updated"]["ansible.builtin.replace"]["regexp"]
        self.assertIn(r"(?P<class>\s+class\s+[^\n]*)", crush_regexp)
        self.assertIn("--add-storage {{ item.storage | default(false) | bool | int }}", raw)

        guard = flat["Ensure Ceph monitors are in the current play batch with network facts for CephFS mounts"]
        self.assertEqual(guard["when"], "pve_ceph_fs | selectattr('mountpoint', 'defined') | list | length > 0")
        self.assertIn("groups[pve_ceph_mon_group] | difference(ansible_play_batch) | length == 0", guard["ansible.builtin.assert"]["that"])

        readme = (ceph_dir / "README.md").read_text(encoding="utf-8")
        self.assertIn("            storage: true\n", readme)
        self.assertNotIn("storage: cephfs", readme)
        self.assertIn("`storage` (bool)", readme)

    def test_ceph_wait_mds_accepts_active_or_standby_state_or_standbys(self):
        tasks = _load_tasks(ROLES / "ceph" / "tasks" / "main.yml")
        self.assertNotIn("Wait for standby MDS", tasks)
        until = tasks["Wait for active or standby MDS"]["until"]
        self.assertNotIn("by_rank", until)
        if not _has_json_query():
            self.skipTest("community.general and jmespath are required for json_query")

        def mds_stat(states=(), standbys=()):
            info = {
                str(4120 + idx): {"gid": 4120 + idx, "name": "mon%d" % idx, "state": state, "rank": idx}
                for idx, state in enumerate(states)
            }
            return {"stdout": json.dumps({
                "fsmap": {
                    "epoch": 5,
                    "filesystems": [{"mdsmap": {"epoch": 5, "info": info, "up": {"0": 4120}}}],
                    "standbys": list(standbys),
                }
            })}

        with _collection_finder():
            def ready(stat):
                return self.eval_cond(until, _ceph_mds_stat=stat)

            self.assertTrue(ready(mds_stat(states=["up:active"])))
            self.assertTrue(ready(mds_stat(states=["up:standby"])))
            self.assertTrue(ready(mds_stat(states=["up:standby_replay"])))
            self.assertTrue(ready(mds_stat(states=["up:starting", "up:active"])))
            self.assertTrue(ready(mds_stat(standbys=[{"gid": 4125, "name": "mon2", "state": "up:standby"}])))
            self.assertFalse(ready(mds_stat(states=["up:starting"])))
            self.assertFalse(ready(mds_stat()))

            for payload in (
                {},
                {"fsmap": None},
                {"fsmap": {}},
                {"fsmap": {"filesystems": None, "standbys": None}},
                {"fsmap": {"filesystems": [{}], "standbys": []}},
                {"fsmap": {"filesystems": [{"mdsmap": None}], "standbys": []}},
                {"fsmap": {"filesystems": [{"mdsmap": {"info": None}}], "standbys": []}},
                {"fsmap": {"filesystems": [{"mdsmap": {"info": {"1": None, "2": {"state": None}}}}], "standbys": []}},
            ):
                with self.subTest(payload=payload):
                    self.assertFalse(ready({"stdout": json.dumps(payload)}))

    def test_repository_components_normalization_preserves_enterprise(self):
        tasks = _load_tasks(ROLES / "repository" / "tasks" / "main.yml")
        norm_expr = tasks["Normalize PVE repository components to a list"]["ansible.builtin.set_fact"]["_pve_repo_components"]
        deb822 = tasks["Ensure PVE enterprise repository is absent (deb822)"]
        legacy_file = tasks["Ensure PVE enterprise repository is absent (legacy)"]

        for components, remove in (
            ("pve-no-subscription", True),
            ("pve-enterprise", False),
            ("pve-no-subscription pve-enterprise", False),
            (["pve-no-subscription"], True),
            (["pve-no-subscription", "pve-enterprise"], False),
            (["pve-enterprise"], False),
        ):
            with self.subTest(components=components):
                normalized = self.eval_expr(norm_expr, pve_repository={"components": components})
                self.assertIsInstance(normalized, list)
                ctx = {"_pve_repo_components": normalized}
                self.assertEqual(self.eval_when(deb822, **ctx), remove)
                self.assertEqual(self.eval_when(legacy_file, **ctx), remove)

        split_expr = tasks["Split pve_repository_line into parts"]["ansible.builtin.set_fact"]["_pve_repo_parts"]
        convert_expr = tasks["Convert pve_repository_line to pve_repository format"]["ansible.builtin.set_fact"]["pve_repository"]
        for line, remove in (
            ("deb http://download.proxmox.com/debian/pve bookworm pve-no-subscription", True),
            ("deb http://download.proxmox.com/debian/pve bookworm pve-enterprise", False),
            ("deb http://download.proxmox.com/debian/pve bookworm pve-no-subscription pve-enterprise", False),
        ):
            with self.subTest(line=line):
                parts = self.eval_expr(split_expr, pve_repository_line=line)
                repo = self.eval_expr(convert_expr, _pve_repo_parts=parts)
                normalized = self.eval_expr(norm_expr, pve_repository=repo)
                self.assertEqual(self.eval_when(deb822, _pve_repo_components=normalized), remove)

    def test_repository_replaces_apt_key_with_copy_of_existing_keys(self):
        tasks = list(_load_tasks(ROLES / "repository" / "tasks" / "main.yml").values())
        repo_defaults = yaml.safe_load((ROLES / "repository" / "defaults" / "main.yml").read_text(encoding="utf-8"))
        for task in tasks:
            self.assertNotIn("ansible.builtin.apt_key", task, task["name"])
        by_name = {task["name"]: task for task in tasks}
        pve_key = by_name["Trust Proxmox' packaging key on Debian < 12"]
        copy_args = pve_key["ansible.builtin.copy"]
        self.assertEqual(copy_args["src"], "{{ pve_release_key }}")
        self.assertEqual(copy_args["dest"], "{{ pve_repository.signed_by }}")
        self.assertEqual(copy_args["mode"], "0644")
        self.assertTrue(self.eval_when(pve_key, ansible_facts={"distribution_major_version": "11"}))
        self.assertFalse(self.eval_when(pve_key, ansible_facts={"distribution_major_version": "12"}))
        ceph_key = by_name["Trust Ceph packaging key on Debian < 12"]
        ceph_copy_args = ceph_key["ansible.builtin.copy"]
        self.assertEqual(ceph_copy_args["src"], "{{ pve_release_key }}")
        self.assertEqual(ceph_copy_args["dest"], "{{ pve_ceph_repository.signed_by }}")
        self.assertEqual(ceph_copy_args["mode"], "0644")
        self.assertEqual(ceph_key["when"], [
            "ansible_facts['distribution_major_version'] | int < 12",
            "pve_ceph_enabled | bool",
        ])
        ceph_key_12 = by_name["Trust Ceph packaging key on Debian >= 12"]
        self.assertEqual(ceph_key_12["ansible.builtin.copy"]["src"], "{{ pve_ceph_repository.key }}")
        ceph_repo = {"key": "proxmox-release-bullseye.gpg"}
        self.assertTrue(self.eval_when(
            ceph_key, ansible_facts={"distribution_major_version": "11"}, pve_ceph_enabled=True
        ))
        self.assertFalse(self.eval_when(
            ceph_key, ansible_facts={"distribution_major_version": "12"}, pve_ceph_enabled=True,
            pve_ceph_repository=ceph_repo
        ))
        self.assertTrue(self.eval_when(
            ceph_key_12, ansible_facts={"distribution_major_version": "12"}, pve_ceph_enabled=True,
            pve_ceph_repository=ceph_repo
        ))
        for major in ("11", "12"):
            for enabled, repo in (
                (False, ceph_repo),
                (True, {}),
                (True, {"key": ""}),
                (True, None),
            ):
                with self.subTest(major=major, enabled=enabled, repo=repo):
                    ctx = {"ansible_facts": {"distribution_major_version": major}, "pve_ceph_enabled": enabled}
                    if repo is not None:
                        ctx["pve_ceph_repository"] = repo
                    self.assertEqual(self.eval_when(ceph_key, **ctx), major == "11" and enabled)
                    self.assertFalse(self.eval_when(ceph_key_12, **ctx))
        for release in ("bullseye", "buster"):
            repo_vars = yaml.safe_load((ROLES / "repository" / "vars" / ("debian-%s.yml" % release)).read_text(encoding="utf-8"))
            self.assertTrue((ROLES / "repository" / "files" / repo_vars["pve_release_key"]).is_file())
            scoped = self.templar.copy_with_new_env(available_variables={"ansible_facts": {"distribution_release": release}})
            pve_signed_by = scoped.template(trust_as_template(repo_defaults["pve_repository"]["signed_by"]))
            ceph_signed_by = scoped.template(trust_as_template(repo_defaults["pve_ceph_repository"]["signed_by"]))
            self.assertEqual(pve_signed_by, ceph_signed_by)

    def test_pve_release_key_id_removed_from_role_vars(self):
        for vars_file in ROLES.glob("*/vars/*.yml"):
            with self.subTest(vars_file=vars_file):
                data = yaml.safe_load(vars_file.read_text(encoding="utf-8")) or {}
                self.assertNotIn("pve_release_key_id", data)

    def test_grub_handlers_do_not_mask_arbitrary_nonzero_rc(self):
        benign = "/usr/sbin/grub-probe: error: unknown filesystem."
        for role in ("kernel", "pcie"):
            handler = _load_tasks(ROLES / role / "handlers" / "main.yml")["Update GRUB"]
            failed_when = handler["failed_when"]
            for rc, stderr, expected in (
                (1, [], True),
                (1, [benign], True),
                (2, ["update-grub failed"], True),
                (0, [benign], False),
                (0, ["grub-mkconfig: error: broken"], True),
                (0, [], False),
            ):
                with self.subTest(role=role, rc=rc, stderr=stderr):
                    self.assertEqual(
                        self.eval_cond(failed_when, _pve_grub_update={"rc": rc, "stderr_lines": stderr}),
                        expected,
                    )

    def test_kernel_update_flush_handlers_immediately_precedes_reboot(self):
        tasks = list(_load_tasks(ROLES / "kernel" / "tasks" / "kernel_updates.yml").values())
        names = [task["name"] for task in tasks]
        reboot_idx = names.index("Reboot for kernel update")
        self.assertGreater(reboot_idx, 0)
        flush = tasks[reboot_idx - 1]
        self.assertEqual(flush["ansible.builtin.meta"], "flush_handlers")
        self.assertEqual(flush["when"], [
            "pve_reboot_on_kernel_update | bool",
            "_pve_kernel_update.new_kernel_exists",
        ])
        self.assertEqual(flush["when"], tasks[reboot_idx]["when"])

    def test_install_removes_os_prober_after_pve_install(self):
        tasks = list(_load_tasks(ROLES / "install" / "tasks" / "packages.yml").values())
        names = [task["name"] for task in tasks]
        self.assertEqual(names.count("Remove os-prober package"), 1)
        self.assertLess(
            names.index("Install Proxmox VE and related packages"),
            names.index("Remove os-prober package"),
        )
        self.assertLess(
            names.index("Remove os-prober package"),
            names.index("Ensure Proxmox repositories configuration"),
        )
        self.assertEqual(
            tasks[names.index("Remove os-prober package")]["ansible.builtin.apt"],
            {"name": "os-prober", "state": "absent"},
        )

    def test_zfs_pool_creation_only_present_and_on_allowed_nodes(self):
        task = _load_tasks(ROLES / "pve" / "tasks" / "storage.yml")["Create ZFS Pools"]
        self.assertEqual(task["community.general.zfs"]["state"], "present")
        name_expr = task["community.general.zfs"]["name"]
        loop_expr = task["with_items"]
        self.assertNotIn("item.type", json.dumps(task.get("when", [])))
        storages = [
            {"name": "zfs1", "pool": "rpool", "type": "zfspool"},
            {"name": "pbs1", "type": "pbs", "password": "secret"},
            {"name": "smb1", "type": "cifs", "password": "secret"},
            {"name": "dir1", "type": "dir"},
        ]
        selected = self.eval_expr(loop_expr, pve_storages=storages)
        self.assertEqual(selected, [storages[0]])

        for item, host, allowed in (
            ({"pool": "rpool", "type": "zfspool"}, "node1", True),
            ({"pool": "rpool", "type": "zfspool", "state": "present", "nodes": ["node1"]}, "node1", True),
            ({"pool": "rpool", "type": "zfspool", "state": "present", "nodes": ["node1"]}, "node2", False),
            ({"pool": "rpool", "type": "zfspool", "nodes": []}, "node2", True),
            ({"pool": "rpool", "type": "zfspool", "state": "present", "nodes": []}, "node1", True),
            ({"pool": "rpool", "type": "zfspool", "state": "present", "nodes": None}, "node1", True),
            ({"pool": "rpool", "type": "zfspool", "state": "present", "nodes": None}, "node2", True),
            ({"pool": "rpool", "type": "zfspool", "state": "present", "nodes": "node1"}, "node1", True),
            ({"pool": "rpool", "type": "zfspool", "state": "present", "nodes": "node1"}, "node2", False),
            ({"pool": "rpool", "type": "zfspool", "state": "present", "nodes": {"node1": True}}, "node1", True),
            ({"pool": "rpool", "type": "zfspool", "state": "present", "nodes": {"node1": True}}, "node2", False),
            ({"pool": "rpool", "type": "zfspool", "state": "absent"}, "node1", False),
            ({"pool": "rpool", "type": "zfspool", "state": "absent", "nodes": []}, "node1", False),
            ({"pool": "rpool", "type": "zfspool", "state": "absent", "nodes": ["node1"]}, "node1", False),
        ):
            with self.subTest(item=item, host=host):
                self.assertEqual(self.eval_when(task, item=item, inventory_hostname=host), allowed)
                if "pool" in item:
                    self.assertEqual(self.eval_expr(name_expr, item=item), item["pool"])

    def test_zfs_volume_creation_only_present_and_on_allowed_nodes(self):
        task = _load_tasks(ROLES / "pve" / "tasks" / "storage.yml")["Create ZFS Volumes specified by user"]
        self.assertEqual(task["community.general.zfs"]["state"], "present")
        name_expr = task["community.general.zfs"]["name"]
        for item, host, allowed, name in (
            ("rpool/iso", "node2", True, "rpool/iso"),
            ({"name": "rpool/iso"}, "node2", True, "rpool/iso"),
            ({"name": "rpool/iso", "nodes": []}, "node2", True, "rpool/iso"),
            ({"name": "rpool/iso", "state": "present", "nodes": []}, "node1", True, "rpool/iso"),
            ({"name": "rpool/iso", "state": "present", "nodes": None}, "node1", True, "rpool/iso"),
            ({"name": "rpool/iso", "state": "present", "nodes": None}, "node2", True, "rpool/iso"),
            ({"name": "rpool/iso", "state": "present", "nodes": "node1"}, "node1", True, "rpool/iso"),
            ({"name": "rpool/iso", "state": "present", "nodes": "node1"}, "node2", False, "rpool/iso"),
            ({"name": "rpool/iso", "state": "present", "nodes": {"node1": True}}, "node1", True, "rpool/iso"),
            ({"name": "rpool/iso", "state": "present", "nodes": {"node1": True}}, "node2", False, "rpool/iso"),
            ({"name": "rpool/iso", "state": "present", "nodes": ["node1"]}, "node1", True, "rpool/iso"),
            ({"name": "rpool/iso", "state": "present", "nodes": ["node1"]}, "node2", False, "rpool/iso"),
            ({"name": "rpool/iso", "state": "absent"}, "node1", False, "rpool/iso"),
            ({"name": "rpool/iso", "state": "absent", "nodes": []}, "node1", False, "rpool/iso"),
            ({"name": "rpool/iso", "state": "absent", "nodes": ["node1"]}, "node1", False, "rpool/iso"),
        ):
            with self.subTest(item=item, host=host):
                self.assertEqual(self.eval_when(task, item=item, inventory_hostname=host), allowed)
                self.assertEqual(self.eval_expr(name_expr, item=item), name)

    def test_umbrella_ssl_requires_defined_and_non_empty_keys(self):
        ssl = _load_tasks(ROLES / "proxmox" / "tasks" / "main.yml")["Manage PVE TLS certificate"]
        self.assertTrue(self.eval_when(ssl, pve_ssl_private_key="key", pve_ssl_certificate="cert"))
        self.assertFalse(self.eval_when(ssl, pve_ssl_private_key="", pve_ssl_certificate="cert"))
        self.assertFalse(self.eval_when(ssl, pve_ssl_private_key="key", pve_ssl_certificate=""))
        self.assertFalse(self.eval_when(ssl, pve_ssl_private_key="", pve_ssl_certificate=""))
        self.assertFalse(self.eval_when(ssl, pve_ssl_private_key="key"))
        self.assertFalse(self.eval_when(ssl, pve_ssl_certificate="cert"))
        self.assertFalse(self.eval_when(ssl))

    def test_cluster_ssh_key_exchange_requires_full_batch(self):
        ansible_playbook = shutil.which("ansible-playbook") or str(Path(sys.executable).with_name("ansible-playbook"))
        if not Path(ansible_playbook).is_file():
            self.skipTest("ansible-playbook binary not available")

        fake_authorized_key = '''"""Hermetic stand-in for ansible.posix.authorized_key (never touches ~/.ssh)."""
import os
from ansible.module_utils.basic import AnsibleModule

module = AnsibleModule(
    argument_spec={
        "user": {"type": "str", "required": True},
        "key": {"type": "str", "required": True},
    },
    supports_check_mode=True,
)
with open(os.environ["FAKE_AUTH_KEYS_LOG"], "a", encoding="utf-8") as fh:
    fh.write("%s %s\\n" % (module.params["user"], module.params["key"].strip()))
module.exit_json(changed=False)
'''
        with tempfile.TemporaryDirectory() as tmp:
            workdir = Path(tmp)
            (workdir / "tmp").mkdir()
            (workdir / "etc_hosts").write_text("127.0.0.1 localhost\n", encoding="utf-8")
            colls = workdir / "colls" / "ansible_collections"
            coll = colls / "thystips" / "proxmox"
            coll.mkdir(parents=True)
            shutil.copy2(REPO_ROOT / "galaxy.yml", coll / "galaxy.yml")
            shutil.copytree(ROLES / "cluster", coll / "roles" / "cluster")
            modules = coll / "plugins" / "modules"
            modules.mkdir(parents=True)
            (modules / "fake_authorized_key.py").write_text(fake_authorized_key, encoding="utf-8")

            # Keep the real pre_install flow through authorized_key, redirecting host paths
            # to per-host /tmp dirs and stopping before sshd/systemd tasks.
            ssh_tasks_path = coll / "roles" / "cluster" / "tasks" / "ssh_cluster_config.yml"
            ssh_tasks = yaml.safe_load(ssh_tasks_path.read_text(encoding="utf-8"))
            cutoff = next(i for i, task in enumerate(ssh_tasks) if task["name"] == "Authorize all hosts' root SSH public keys")
            ssh_tasks = ssh_tasks[:cutoff + 1]
            for task in ssh_tasks:
                if task["name"] == "Create root SSH key pair for PVE":
                    task.pop("ansible.builtin.user")
                    task["ansible.builtin.command"] = {
                        "argv": [
                            "ssh-keygen", "-q", "-t", "ed25519", "-N", "",
                            "-C", "root@{{ inventory_hostname_short }}", "-f", "/root/.ssh/id_ed25519",
                        ]
                    }
                    task["args"] = {"creates": "/root/.ssh/id_ed25519"}
                if "ansible.posix.authorized_key" in task:
                    task["thystips.proxmox.fake_authorized_key"] = task.pop("ansible.posix.authorized_key")
            ssh_tasks_path.write_text(
                yaml.safe_dump(ssh_tasks, sort_keys=False).replace(
                    "/root/.ssh", str(workdir / "root_ssh") + "/{{ inventory_hostname }}"
                ),
                encoding="utf-8",
            )
            hosts_path = coll / "roles" / "cluster" / "tasks" / "hosts.yml"
            hosts_path.write_text(
                hosts_path.read_text(encoding="utf-8").replace("/etc/hosts", str(workdir / "etc_hosts")),
                encoding="utf-8",
            )

            inventory = workdir / "inventory"
            inventory.write_text("[proxmox]\nnode1 ansible_connection=local\nnode2 ansible_connection=local\n", encoding="utf-8")
            auth_log = workdir / "authorized_keys.log"
            env = {
                **os.environ,
                "ANSIBLE_COLLECTIONS_PATH": os.pathsep.join([
                    str(workdir / "colls"), *(str(p) for p in ansible_constants.COLLECTIONS_PATHS)
                ]),
                "ANSIBLE_LOCAL_TEMP": str(workdir / "local_tmp"),
                "ANSIBLE_REMOTE_TMP": str(workdir / "remote_tmp"),
                "TMPDIR": str(workdir / "tmp"),
                "ANSIBLE_NOCOLOR": "1",
                "ANSIBLE_RETRY_FILES_ENABLED": "0",
                "ANSIBLE_LOCALHOST_WARNING": "false",
                "ANSIBLE_INVENTORY_UNPARSED_WARNING": "false",
                "FAKE_AUTH_KEYS_LOG": str(auth_log),
            }
            play = [{
                "hosts": "proxmox",
                "gather_facts": False,
                "vars": {
                    "ansible_python_interpreter": sys.executable,
                    "pve_cluster_enabled": True,
                },
                "tasks": [
                    {
                        "name": "Seed minimal Debian facts without gathering host OS",
                        "ansible.builtin.set_fact": {
                            "ansible_facts": {
                                "distribution_release": "bookworm",
                                "fqdn": "{{ inventory_hostname }}.example.test",
                                "hostname": "{{ inventory_hostname }}",
                                "default_ipv4": {"address": "127.0.0.1"},
                            }
                        },
                    },
                    {
                        "name": "Run cluster pre-install",
                        "ansible.builtin.include_role": {
                            "name": "thystips.proxmox.cluster",
                            "tasks_from": "pre_install.yml",
                        },
                    },
                ],
            }]
            playbook = workdir / "play.yml"

            # serial: 1 must fail in asserts.yml before any key is generated or authorized.
            playbook.write_text(yaml.safe_dump([{**play[0], "serial": 1}], sort_keys=False), encoding="utf-8")
            limited = subprocess.run(
                [ansible_playbook, "-i", str(inventory), str(playbook)],
                cwd=workdir, env=env, capture_output=True, text=True, check=False,
            )
            limited_out = limited.stdout + limited.stderr
            self.assertNotEqual(limited.returncode, 0, limited_out)
            self.assertIn("Initial SSH key exchange requires all hosts in proxmox in a single batch", limited_out)
            self.assertIn("ansible_play_batch is missing: node2", limited_out)
            self.assertIn("pve_manage_ssh", limited_out)
            self.assertNotIn("Authorize all hosts' root SSH public keys", limited_out)
            self.assertFalse(auth_log.exists())
            self.assertFalse((workdir / "root_ssh" / "node1" / "id_ed25519").exists())

            # Without serial, both hosts slurp their own keys before authorized_key reads hostvars.
            playbook.write_text(yaml.safe_dump(play, sort_keys=False), encoding="utf-8")
            full = subprocess.run(
                [ansible_playbook, "-i", str(inventory), str(playbook)],
                cwd=workdir, env=env, capture_output=True, text=True, check=False,
            )
            self.assertEqual(full.returncode, 0, full.stdout + full.stderr)
            pub1 = (workdir / "root_ssh" / "node1" / "id_ed25519.pub").read_text(encoding="utf-8").strip()
            pub2 = (workdir / "root_ssh" / "node2" / "id_ed25519.pub").read_text(encoding="utf-8").strip()
            self.assertNotEqual(pub1.split()[1], pub2.split()[1])
            authorized = auth_log.read_text(encoding="utf-8").splitlines()
            self.assertEqual(len(authorized), 4)
            self.assertEqual(sum(pub1 in line for line in authorized), 2)
            self.assertEqual(sum(pub2 in line for line in authorized), 2)


if __name__ == "__main__":
    unittest.main()
