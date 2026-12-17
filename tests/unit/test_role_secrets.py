"""Static and localhost runtime checks for role secret leaks (R-F1/F2/F3/F7/F9)."""

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
ROLES = REPO_ROOT / "roles"
NO_LOG = "{{ pve_no_log }}"
ANSIBLE_PLAYBOOK = Path(sys.executable).with_name("ansible-playbook")

try:
    import yaml
except ImportError:
    yaml = None

PVE_USER_SHIM = '''import importlib.util
import json
import os

from ansible_collections.thystips.proxmox.plugins.module_utils import pvesh


def fake_run_command(handler, resource, **params):
    with open(os.environ["FAKE_PVESH_LOG"], "a", encoding="utf-8") as fh:
        fh.write(json.dumps({"handler": handler, "resource": resource, "params": params}) + "\\n")
    if handler == "get" and resource.startswith("access/users/"):
        return {"status": 404, "message": "no such user"}
    if handler == "get" and resource == "access/groups":
        return {"status": 200, "data": [{"groupid": "Admins"}]}
    if os.environ.get("FAKE_PVESH_FAIL") == "1" and handler == "create":
        raise pvesh.ProxmoxShellError({"status": 500, "message": "simulated create failure"})
    return {"status": 200, "data": {}}


pvesh.run_command = fake_run_command
spec = importlib.util.spec_from_file_location(
    "real_proxmox_user",
    os.path.join(os.environ["THYSTIPS_REPO_ROOT"], "plugins", "modules", "proxmox_user.py"),
)
mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mod)

if __name__ == "__main__":
    mod.main()
'''

ZFS_SHIM = '''#!/usr/bin/python3
import json
import os
from ansible.module_utils.basic import AnsibleModule

if __name__ == "__main__":
    module = AnsibleModule(
        argument_spec={"name": {"type": "str"}, "state": {"type": "str", "default": "present"}},
        bypass_checks=True,
    )
    with open(os.environ["FAKE_ZFS_LOG"], "a", encoding="utf-8") as fh:
        fh.write(json.dumps(module.params) + "\\n")
    if module.params["name"] == "failpool":
        module.fail_json(msg="simulated zfs failure")
    module.exit_json(changed=True)
'''

NOOP_MODULE_SHIM = '''#!/usr/bin/python3
import json
import sys

if __name__ == "__main__":
    raw = sys.argv[1] if len(sys.argv) > 1 else "{}"
    if raw.startswith("@"):
        with open(raw[1:], encoding="utf-8") as fh:
            json.load(fh)
    print(json.dumps({"changed": False}))
'''

FAKE_PVEUM = '''#!/usr/bin/env python3
import json
import os
import sys

args = sys.argv[1:]
counter = os.environ["FAKE_PVEUM_COUNTER"]
if args[:2] == ["group", "list"]:
    print('[{"groupid": "Admins", "comment": "Administrators"}]')
elif args[:2] == ["user", "list"]:
    n = int(open(counter, encoding="utf-8").read()) if os.path.exists(counter) else 0
    with open(counter, "w", encoding="utf-8") as fh:
        fh.write(str(n + 1))
    if n == 0:
        print('[{"userid": "alice@pve", "email": "alice@example.invalid", "comment": "FAKE_SYNCED_USER_ALICE"}]')
    elif os.environ.get("FAKE_PVEUM_BAD_JSON") == "1":
        print("not-json")
    else:
        print('[{"userid": "alice@pve", "email": "alice@example.invalid", "comment": "FAKE_SYNCED_USER_ALICE"},'
              ' {"userid": "mallory@pve", "email": "mallory@example.invalid", "comment": "FAKE_SYNCED_USER_MALLORY"}]')
elif args[:2] == ["realm", "sync"]:
    print("synced")
else:
    print("[]")
'''

FAKE_CEPH = '''#!/usr/bin/env python3
import sys

args = sys.argv[1:]
if args[:3] == ["fs", "ls", "-f"]:
    print('[{"name": "cephfs", "metadata_pool": "cephfs_metadata", "data_pools": ["cephfs_data"]}]')
elif "crush_rule" in args:
    print('{"crush_rule": "replicated_rule"}')
elif args[:2] == ["auth", "get-or-create"]:
    print("added key for client.cephfs")
    print("[client.cephfs]")
    print("\\tkey = FAKE_CEPHFS_SECRET_KEY_S3CR3T")
elif args[:2] == ["auth", "print-key"]:
    print("FAKE_CEPHFS_SECRET_KEY_S3CR3T")
else:
    print("")
'''


def _walk_tasks(tasks):
    for task in tasks:
        yield task
        for section in ("block", "always", "rescue"):
            if section in task:
                yield from _walk_tasks(task[section])


def _load_tasks(path):
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    return {task["name"]: task for task in _walk_tasks(data)}


def _assert_no_secrets(testcase, output, secrets):
    for secret in secrets:
        testcase.assertNotIn(secret, output)


@unittest.skipIf(yaml is None, "PyYAML is required")
class RoleSecretsRuntimeTest(unittest.TestCase):
    def setUp(self):
        if not ANSIBLE_PLAYBOOK.is_file():
            self.skipTest("ansible-playbook binary not available in the active Python environment")
        self._tmp = tempfile.TemporaryDirectory(prefix="rst-", dir="/tmp")
        self.addCleanup(self._tmp.cleanup)
        self.workdir = Path(self._tmp.name)
        self.collections = self.workdir / "collections"
        pve_plugins = self.collections / "ansible_collections" / "thystips" / "proxmox" / "plugins"
        (pve_plugins / "modules").mkdir(parents=True)
        for module_path in (REPO_ROOT / "plugins" / "modules").glob("*.py"):
            (pve_plugins / "modules" / module_path.name).symlink_to(module_path)
        (pve_plugins / "module_utils").mkdir(parents=True)
        (pve_plugins / "module_utils" / "pvesh.py").symlink_to(REPO_ROOT / "plugins" / "module_utils" / "pvesh.py")
        self.cg_modules = self.collections / "ansible_collections" / "community" / "general" / "plugins" / "modules"
        self.cg_modules.mkdir(parents=True)
        self.pve_modules = pve_plugins / "modules"
        self.bin_dir = self.workdir / "bin"
        self.bin_dir.mkdir()
        self.remote_tmp = self.workdir / "remote_tmp"
        self.remote_tmp.mkdir()
        self.tmp_dir = self.workdir / "tmp"
        self.tmp_dir.mkdir()

    def write_shim(self, name, content):
        target_dir = self.cg_modules if name == "zfs.py" else self.pve_modules
        path = target_dir / name
        path.unlink(missing_ok=True)
        path.write_text(content, encoding="utf-8")

    def write_bin(self, name, content):
        path = self.bin_dir / name
        path.write_text(content, encoding="utf-8")
        path.chmod(0o755)
        return path

    def run_play(self, tasks, variables=None, extra_args=(), extra_env=None):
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
        playbook = self.workdir / "play.yml"
        playbook.write_text(yaml.safe_dump(play, sort_keys=False), encoding="utf-8")
        env = {
            **os.environ,
            "PATH": str(self.bin_dir) + os.pathsep + os.environ.get("PATH", "/usr/bin:/bin"),
            "ANSIBLE_COLLECTIONS_PATH": str(self.collections),
            "ANSIBLE_LOCAL_TEMP": str(self.workdir / "local_tmp"),
            "ANSIBLE_REMOTE_TMP": str(self.remote_tmp),
            "TMPDIR": str(self.tmp_dir),
            "ANSIBLE_NOCOLOR": "1",
            "ANSIBLE_RETRY_FILES_ENABLED": "0",
            "ANSIBLE_LOCALHOST_WARNING": "false",
            "ANSIBLE_INVENTORY_UNPARSED_WARNING": "false",
            "THYSTIPS_REPO_ROOT": str(REPO_ROOT),
            **(extra_env or {}),
        }
        proc = subprocess.run(
            [str(ANSIBLE_PLAYBOOK), "-i", "localhost,", *extra_args, str(playbook)],
            cwd=self.workdir,
            env=env,
            capture_output=True,
            text=True,
            check=False,
        )
        return proc.returncode, proc.stdout + proc.stderr

    def leftover_sync_files(self):
        return list(self.tmp_dir.rglob("*pve_realm_sync_pre"))

    def test_static_role_secret_guards(self):
        access = _load_tasks(ROLES / "pve" / "tasks" / "access.yml")
        user_task = access["Configure Proxmox user accounts"]
        self.assertEqual(user_task.get("no_log"), NO_LOG)
        self.assertEqual(user_task.get("loop_control", {}).get("label"), "{{ item.name }}")

        zfs_task = _load_tasks(ROLES / "pve" / "tasks" / "storage.yml")["Create ZFS Pools"]
        self.assertIn("selectattr('type', 'equalto', 'zfspool')", zfs_task["with_items"])
        self.assertNotIn("item.type", json.dumps(zfs_task.get("when", [])))
        self.assertEqual(zfs_task.get("loop_control", {}).get("label"), "{{ item.name }}")
        self.assertEqual(zfs_task.get("no_log"), NO_LOG)

        defaults = yaml.safe_load((ROLES / "ceph" / "defaults" / "main.yml").read_text(encoding="utf-8"))
        self.assertIs(defaults.get("pve_no_log"), True)
        ceph_tasks = _load_tasks(ROLES / "ceph" / "tasks" / "main.yml")
        for name in ("Create Ceph filesystem key", "Fetch Ceph filesystem key", "Save Ceph filesystem key"):
            self.assertEqual(ceph_tasks[name].get("no_log"), NO_LOG, name)
        self.assertEqual(
            ceph_tasks["Save Ceph filesystem key"].get("loop_control", {}).get("label"),
            "{{ item.item.name }}",
        )

        sync_text = (ROLES / "pve" / "tasks" / "realms_sync.yml").read_text(encoding="utf-8")
        self.assertNotIn("diff: true", sync_text)
        raw_sync = yaml.safe_load(sync_text)
        self.assertIn("always", raw_sync[-1])
        self.assertEqual(
            raw_sync[-1]["always"][-1]["name"],
            "Remove the temporary file for pre-post-sync comparation",
        )

        for rel in ("pve/tasks/realms_config.yml", "pve/tasks/realms.yml"):
            text = (ROLES / rel).read_text(encoding="utf-8")
            self.assertNotIn("pve_ldap_realms_with_bind_pw", text)
            self.assertNotIn("pve_ldap_realms_with_sync", text)

    def test_f1_user_password_masked_on_success_failure_and_verbose(self):
        user_secret = "FAKE_PVE_USER_PASSWORD_S3CR3T"
        self.write_shim("proxmox_user.py", PVE_USER_SHIM)
        pvesh_log = self.workdir / "pvesh-calls.jsonl"
        variables = {
            "pve_no_log": True,
            "pve_cluster_enabled": False,
            "_init_node": "localhost",
            "pve_pools": [],
            "pve_roles": [],
            "pve_groups": [],
            "pve_acls": [],
            "pve_user_tokens": [],
            "pve_users": [{"name": "admin@pve", "password": user_secret, "groups": ["Admins"]}],
        }
        include = [{"name": "Run access.yml", "ansible.builtin.include_tasks": str(ROLES / "pve" / "tasks" / "access.yml")}]
        env = {"FAKE_PVESH_LOG": str(pvesh_log)}

        for args in ((), ("-v",)):
            with self.subTest(mode="success", args=args):
                rc, out = self.run_play(include, variables, args, env)
                self.assertEqual(rc, 0, out)
                _assert_no_secrets(self, out, [user_secret])
                self.assertIn("item=(censored due to no_log)", out)

        calls = [json.loads(line) for line in pvesh_log.read_text(encoding="utf-8").splitlines()]
        creates = [c for c in calls if c["handler"] == "create" and c["resource"] == "access/users"]
        self.assertEqual(creates[-1]["params"]["password"], user_secret)

        rc, out = self.run_play(include, variables, ("-v",), {**env, "FAKE_PVESH_FAIL": "1"})
        self.assertNotEqual(rc, 0, out)
        _assert_no_secrets(self, out, [user_secret])

    def test_f2_zfs_pools_prefiltered_and_arbitrary_keys_masked(self):
        secrets = [
            "FAKE_PBS_PASSWORD_S3CR3T",
            "FAKE_PBS_ENCRYPTION_KEY_S3CR3T",
            "FAKE_CIFS_PASSWORD_S3CR3T",
            "FAKE_ZFS_SKIPPED_SECRET_S3CR3T",
            "FAKE_ZFS_FAIL_SECRET_S3CR3T",
        ]
        self.write_shim("zfs.py", ZFS_SHIM)
        self.write_shim("proxmox_storage.py", NOOP_MODULE_SHIM)
        zfs_log = self.workdir / "zfs-calls.jsonl"
        env = {"FAKE_ZFS_LOG": str(zfs_log)}
        variables = {
            "pve_no_log": True,
            "pve_cluster_enabled": False,
            "_init_node": "localhost",
            "pve_zfs_create_volumes": [],
            "pve_storages": [
                {
                    "name": "pbs-backup",
                    "type": "pbs",
                    "server": "pbs.invalid",
                    "datastore": "store1",
                    "username": "backup@pbs!token",
                    "password": secrets[0],
                    "encryption_key": secrets[1],
                    "content": ["backup"],
                },
                {
                    "name": "smb-share",
                    "type": "cifs",
                    "server": "smb.invalid",
                    "share": "backups",
                    "username": "smbuser",
                    "password": secrets[2],
                    "content": ["backup"],
                },
                {
                    "name": "active-zfs",
                    "type": "zfspool",
                    "pool": "tank",
                    "state": "present",
                },
                {
                    "name": "local-zfs",
                    "type": "zfspool",
                    "pool": "tank",
                    "state": "absent",
                    "password": secrets[3],
                },
            ],
        }
        include = [{"name": "Run storage.yml", "ansible.builtin.include_tasks": str(ROLES / "pve" / "tasks" / "storage.yml")}]

        for args in ((), ("-v",)):
            with self.subTest(mode="success", args=args):
                rc, out = self.run_play(include, variables, args, env)
                self.assertEqual(rc, 0, out)
                _assert_no_secrets(self, out, secrets)
                self.assertNotIn("pbs-backup", out)
                self.assertNotIn("smb-share", out)
        pools = [json.loads(line)["name"] for line in zfs_log.read_text(encoding="utf-8").splitlines()]
        self.assertEqual(pools, ["tank", "tank"])

        variables["pve_storages"].append({
            "name": "fail-zfs",
            "type": "zfspool",
            "pool": "failpool",
            "encryption_key": secrets[4],
        })
        rc, out = self.run_play(include, variables, ("-v",), env)
        self.assertNotEqual(rc, 0, out)
        _assert_no_secrets(self, out, secrets)

    def test_f3_ceph_fs_keys_masked_and_written(self):
        ceph_secret = "FAKE_CEPHFS_SECRET_KEY_S3CR3T"
        defaults = yaml.safe_load((ROLES / "ceph" / "defaults" / "main.yml").read_text(encoding="utf-8"))
        ceph_tasks = _load_tasks(ROLES / "ceph" / "tasks" / "main.yml")

        self.write_bin("ceph", FAKE_CEPH)
        block = dict(ceph_tasks["Create Ceph filesystems and client keys"])
        fetch = dict(ceph_tasks["Fetch Ceph filesystem key"])
        save = yaml.safe_load(yaml.safe_dump(ceph_tasks["Save Ceph filesystem key"]))
        save["ansible.builtin.copy"].pop("owner", None)
        save["ansible.builtin.copy"].pop("group", None)

        variables = {
            **defaults,
            "pve_ceph_network": "127.0.0.0/8",
            "_ceph_init_mon": "localhost",
            "groups": {"proxmox": ["localhost"]},
            "pve_ceph_fs": [{
                "name": "cephfs",
                "storage": "cephfs",
                "pgs": 16,
                "rule": "replicated_rule",
                "mountpoint": "/mnt/cephfs",
            }],
        }

        out_dir = self.workdir / "out"
        out_dir.mkdir()
        ok_save = yaml.safe_load(yaml.safe_dump(save))
        ok_save["ansible.builtin.copy"]["dest"] = str(out_dir / "{{ item.item.name }}.secret")
        rc, out = self.run_play([block, fetch, ok_save], variables, ("-v", "--diff"))
        self.assertEqual(rc, 0, out)
        _assert_no_secrets(self, out, [ceph_secret])
        self.assertIn("item=(censored due to no_log)", out)
        self.assertEqual((out_dir / "cephfs.secret").read_text(encoding="utf-8"), ceph_secret)

        bad_save = yaml.safe_load(yaml.safe_dump(save))
        bad_save["ansible.builtin.copy"]["dest"] = str(self.workdir / "absent_dir" / "{{ item.item.name }}.secret")
        rc, out = self.run_play([block, fetch, bad_save], variables, ("-v", "--diff"))
        self.assertNotEqual(rc, 0, out)
        _assert_no_secrets(self, out, [ceph_secret])
        self.assertIn("censored", out)

    def test_f7_realms_sync_no_log_and_tempfile_always_cleanup(self):
        secrets = [
            "FAKE_SYNCED_USER_ALICE",
            "FAKE_SYNCED_USER_MALLORY",
            "alice@example.invalid",
            "mallory@example.invalid",
            "FAKE_LDAP_BIND_PASSWORD_S3CR3T",
        ]
        self.write_bin("pveum", FAKE_PVEUM)
        counter = self.workdir / "pveum.count"
        variables = {
            "pve_no_log": True,
            "pve_cluster_enabled": False,
            "_init_node": "localhost",
            "pve_domains_cfg": [{
                "name": "ldap-test",
                "type": "ldap",
                "sync": True,
                "attributes": {"server": "ldap.invalid", "bind_password": secrets[4]},
            }],
        }
        include = [{"name": "Run realms.yml", "ansible.builtin.include_tasks": str(ROLES / "pve" / "tasks" / "realms.yml")}]

        for args, extra_env in (
            ((), {}),
            (("-v",), {}),
            (("--check",), {}),
            (("-v",), {"FAKE_PVEUM_BAD_JSON": "1"}),
        ):
            with self.subTest(args=args, extra_env=extra_env):
                if counter.exists():
                    counter.unlink()
                rc, out = self.run_play(include, variables, args, {"FAKE_PVEUM_COUNTER": str(counter), **extra_env})
                if "FAKE_PVEUM_BAD_JSON" in extra_env:
                    self.assertNotEqual(rc, 0, out)
                else:
                    self.assertEqual(rc, 0, out)
                _assert_no_secrets(self, out, secrets)
                self.assertEqual(self.leftover_sync_files(), [])

    def test_f9_realm_bind_password_inline_filter_and_no_hostvars_facts(self):
        ad_secret = "FAKE_AD_BIND_SECRET_S3CR3T"
        ldap_secret = "FAKE_LDAP_BIND_SECRET_S3CR3T"
        pve_secret = "FAKE_PVE_BIND_SECRET_S3CR3T"
        self.write_bin("pveum", FAKE_PVEUM)
        counter = self.workdir / "pveum.count"
        variables = {
            "pve_no_log": True,
            "pve_cluster_enabled": False,
            "_init_node": "localhost",
            "pve_domains_cfg": [
                {"name": "ad-corp", "type": "ad", "sync": True,
                 "attributes": {"server": "ad.invalid", "bind_password": ad_secret}},
                {"name": "ldap-test", "type": "ldap", "sync": True,
                 "attributes": {"server": "ldap.invalid", "bind_password": ldap_secret}},
                {"name": "ldap-nopw", "type": "ldap",
                 "attributes": {"server": "ldap.invalid"}},
                {"name": "local-pve", "type": "pve",
                 "attributes": {"bind_password": pve_secret}},
            ],
        }
        check_tasks = [
            {"name": "Run realms_config.yml", "ansible.builtin.include_tasks": str(ROLES / "pve" / "tasks" / "realms_config.yml")},
            {"name": "Run realms.yml", "ansible.builtin.include_tasks": str(ROLES / "pve" / "tasks" / "realms.yml")},
            {
                "name": "Assert no realm secret facts remain in hostvars",
                "ansible.builtin.assert": {
                    "that": [
                        "'pve_ldap_realms_with_bind_pw' not in hostvars[inventory_hostname]",
                        "'pve_ldap_realms_with_sync' not in hostvars[inventory_hostname]",
                    ],
                },
            },
        ]
        rc, out = self.run_play(
            check_tasks, variables, ("--check", "-v", "--diff"),
            {"FAKE_PVEUM_COUNTER": str(counter)},
        )
        self.assertEqual(rc, 0, out)
        _assert_no_secrets(self, out, [ad_secret, ldap_secret, pve_secret])

        update_pw = yaml.safe_load(yaml.safe_dump(
            _load_tasks(ROLES / "pve" / "tasks" / "realms_config.yml")["Update ldap-based realm secret files"]
        ))
        realm_dir = self.workdir / "realm"
        realm_dir.mkdir()
        update_pw["ansible.builtin.copy"]["dest"] = str(realm_dir / "{{ item.name }}.pw")
        update_pw["ansible.builtin.copy"].pop("owner", None)
        update_pw["ansible.builtin.copy"].pop("group", None)
        rc, out = self.run_play([update_pw], variables, ("-v", "--diff"))
        self.assertEqual(rc, 0, out)
        _assert_no_secrets(self, out, [ad_secret, ldap_secret, pve_secret])
        self.assertEqual((realm_dir / "ad-corp.pw").read_text(encoding="utf-8"), ad_secret)
        self.assertEqual((realm_dir / "ldap-test.pw").read_text(encoding="utf-8"), ldap_secret)
        self.assertFalse((realm_dir / "ldap-nopw.pw").exists())
        self.assertFalse((realm_dir / "local-pve.pw").exists())


if __name__ == "__main__":
    unittest.main()
