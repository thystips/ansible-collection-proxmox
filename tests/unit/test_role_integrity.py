"""Static and localhost runtime checks for role integrity (R-F4/F5/F6/F8/F13)."""

import json
import os
import stat
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
ROLES = REPO_ROOT / "roles"
NO_LOG = "{{ pve_no_log }}"
ANSIBLE_PLAYBOOK = Path(sys.executable).with_name("ansible-playbook")
OPENSSL = "/usr/bin/openssl"

try:
    import yaml
except ImportError:
    yaml = None

FAKE_CEPH_FS = '''#!/usr/bin/env python3
import os
import sys

args = sys.argv[1:]
if args[:3] == ["fs", "ls", "-f"]:
    print("[]")
elif "crush_rule" in args:
    print('{"crush_rule": "replicated_rule"}')
elif args[:3] == ["osd", "crush", "rule"]:
    print("replicated_rule")
elif args[:2] == ["osd", "pool"]:
    print("[]")
else:
    print("")
'''

FAKE_PVECEPH_FS = '''#!/usr/bin/env python3
import os
import sys

if os.environ.get("FAKE_PVECEPH_FS_FAIL") == "1":
    print("Error: unable to create CephFS 'cephfs': metadata pool missing (simulated)")
    sys.exit(1)
print("created filesystem cephfs")
'''

# Mirrors pve-cluster src/pmxcfs/pmxcfs.c: priv/ only allows 0600 chmod and 0700 dirs,
# and /etc/pve is a separate FUSE mount so cross-device renames fail with EXDEV.
FAKE_PMXCFS_PYTHON = '''#!/usr/bin/env python3
import errno
import os
import sys

FAKE_PVE = os.environ["FAKE_PVE_ROOT"]
_real_chmod = os.chmod
_real_mkdir = os.mkdir
_real_rename = os.rename


def _in_pve(path):
    p = os.fsdecode(path)
    return p == FAKE_PVE or p.startswith(FAKE_PVE + "/")


def _is_private(path):
    if not _in_pve(path):
        return False
    rel = os.fsdecode(path)[len(FAKE_PVE):].lstrip("/")
    return rel == "priv" or rel.startswith("priv/")


def _pmxcfs_chmod(path, mode, *args, **kwargs):
    if _in_pve(path):
        allowed = 0o600 if _is_private(path) else 0o640
        if (mode & 0o7777) != allowed:
            raise PermissionError(
                errno.EPERM, "Operation not permitted (pmxcfs)", os.fsdecode(path)
            )
    return _real_chmod(path, mode, *args, **kwargs)


def _pmxcfs_mkdir(path, mode=0o777, *args, **kwargs):
    ret = _real_mkdir(path, mode, *args, **kwargs)
    if _is_private(path):
        _real_chmod(path, 0o700)
    return ret


def _pmxcfs_rename(src, dst, *args, **kwargs):
    if _in_pve(src) != _in_pve(dst):
        raise OSError(errno.EXDEV, "Invalid cross-device link (pmxcfs)", os.fsdecode(dst))
    return _real_rename(src, dst, *args, **kwargs)


os.chmod = _pmxcfs_chmod
if hasattr(os, "lchmod"):
    os.lchmod = _pmxcfs_chmod
os.mkdir = _pmxcfs_mkdir
os.rename = _pmxcfs_rename

with open(sys.argv[1], "rb") as _f:
    _code = compile(_f.read(), sys.argv[1], "exec")
sys.argv = sys.argv[1:]
exec(_code, {"__name__": "__main__"})
'''

FAKE_PVECM = '''#!/usr/bin/env python3
import os
import sys

with open(os.environ["FAKE_PVECM_LOG"], "a", encoding="utf-8") as fh:
    fh.write(" ".join(sys.argv[1:]) + "\\n")
if os.environ.get("FAKE_PVECM_FAIL") == "1":
    print("simulated pvecm join failure", file=sys.stderr)
    sys.exit(1)
print("joined")
'''

FAKE_CRUSH_CEPH = '''#!/usr/bin/env python3
import os
import sys

args = sys.argv[1:]
with open(os.environ["FAKE_CRUSH_LOG"], "a", encoding="utf-8") as fh:
    fh.write("ceph " + " ".join(args) + "\\n")
if args[:3] == ["osd", "crush", "rule"]:
    if args[3] == "ls":
        print("other_rule")
    else:
        print("created rule")
elif args[:2] == ["osd", "getcrushmap"]:
    with open(args[args.index("-o") + 1], "w", encoding="utf-8") as fh:
        fh.write("fake compressed crushmap")
elif args[:2] == ["osd", "setcrushmap"]:
    print("set crushmap")
elif args[:2] == ["osd", "pool"]:
    print("existing_pool")
'''

FAKE_CRUSHTOOL = '''#!/usr/bin/env python3
import os
import sys

args = sys.argv[1:]
with open(os.environ["FAKE_CRUSH_LOG"], "a", encoding="utf-8") as fh:
    fh.write("crushtool " + " ".join(args) + "\\n")
out = args[args.index("-o") + 1]
if args[0] == "-d":
    with open(out, "w", encoding="utf-8") as fh:
        fh.write(
            "rule replicated {\\n"
            "    id 0\\n"
            "    type replicated\\n"
            "    min_size 1\\n"
            "    max_size 10\\n"
            "    step take default\\n"
            "    step chooseleaf firstn 0 type host\\n"
            "    step emit\\n"
            "}\\n"
        )
elif args[0] == "-c":
    if os.environ.get("FAKE_CRUSHTOOL_FAIL") == "1":
        print("simulated crushtool compile failure", file=sys.stderr)
        sys.exit(1)
    with open(out, "w", encoding="utf-8") as fh:
        fh.write("new compressed crushmap")
'''

FAKE_PVECEPH_POOL = '''#!/usr/bin/env python3
import os
import sys

with open(os.environ["FAKE_CRUSH_LOG"], "a", encoding="utf-8") as fh:
    fh.write("pveceph " + " ".join(sys.argv[1:]) + "\\n")
print("created pool")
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


def _posix_allows(mode, uid, gid, check_uid, check_gids, mask):
    """Linux inode_permission() DAC check (owner > group > other)."""
    if check_uid == uid:
        bits = (mode >> 6) & 7
    elif gid in check_gids:
        bits = (mode >> 3) & 7
    else:
        bits = mode & 7
    return (bits & mask) == mask


@unittest.skipIf(yaml is None, "PyYAML is required")
class RoleIntegrityRuntimeTest(unittest.TestCase):
    def setUp(self):
        if not ANSIBLE_PLAYBOOK.is_file():
            self.skipTest("ansible-playbook binary not available in the active Python environment")
        self._tmp = tempfile.TemporaryDirectory(prefix="rit-", dir="/tmp")
        self.addCleanup(self._tmp.cleanup)
        self.workdir = Path(self._tmp.name)
        self.bin_dir = self.workdir / "bin"
        self.bin_dir.mkdir()
        self.remote_tmp = self.workdir / "remote_tmp"
        self.remote_tmp.mkdir()
        self.tmp_dir = self.workdir / "tmp"
        self.tmp_dir.mkdir()

    def write_bin(self, name, content):
        path = self.bin_dir / name
        path.write_text(content, encoding="utf-8")
        path.chmod(0o755)
        return path

    def run_play(self, tasks, variables=None, extra_args=(), extra_env=None, handlers=None):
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
            "ANSIBLE_REMOTE_TMP": str(self.remote_tmp),
            "TMPDIR": str(self.tmp_dir),
            "ANSIBLE_NOCOLOR": "1",
            "ANSIBLE_RETRY_FILES_ENABLED": "0",
            "ANSIBLE_LOCALHOST_WARNING": "false",
            "ANSIBLE_INVENTORY_UNPARSED_WARNING": "false",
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

    def test_static_role_integrity_guards(self):
        ceph_tasks = _load_tasks(ROLES / "ceph" / "tasks" / "main.yml")
        self.assertNotIn("failed_when", ceph_tasks["Create Ceph Filesystems"])

        realm_tasks = _load_tasks(ROLES / "pve" / "tasks" / "realms_config.yml")
        realm_dir = realm_tasks["Ensure /etc/pve/priv/realm/ exists"]["ansible.builtin.file"]
        self.assertNotIn("mode", realm_dir)
        self.assertEqual(realm_dir["owner"], "root")
        self.assertEqual(realm_dir["group"], "www-data")
        realm_loop = (
            "{{ pve_domains_cfg | selectattr('type', 'in', ['ad', 'ldap']) | "
            "selectattr('attributes.bind_password', 'defined') | list }}"
        )
        precreate_task = realm_tasks["Pre-create ldap-based realm secret files"]
        precreate = precreate_task["ansible.builtin.file"]
        self.assertEqual(precreate["path"], "/etc/pve/priv/realm/{{ item.name }}.pw")
        self.assertEqual(precreate["state"], "touch")
        self.assertEqual(precreate["mode"], "0600")
        self.assertEqual(precreate["modification_time"], "preserve")
        self.assertEqual(precreate["access_time"], "preserve")
        self.assertEqual(precreate_task["with_items"], realm_loop)
        self.assertEqual(precreate_task["no_log"], NO_LOG)
        realm_pw_task = realm_tasks["Update ldap-based realm secret files"]
        realm_pw = realm_pw_task["ansible.builtin.copy"]
        self.assertEqual(realm_pw["mode"], "0600")
        self.assertEqual(realm_pw["owner"], "root")
        self.assertEqual(realm_pw["group"], "www-data")
        self.assertEqual(realm_pw_task["with_items"], realm_loop)
        self.assertEqual(realm_pw_task["no_log"], NO_LOG)
        realm_names = [t["name"] for t in yaml.safe_load((ROLES / "pve" / "tasks" / "realms_config.yml").read_text(encoding="utf-8"))]
        self.assertLess(
            realm_names.index("Pre-create ldap-based realm secret files"),
            realm_names.index("Update ldap-based realm secret files"),
        )

        ssl_list = yaml.safe_load((ROLES / "ssl" / "tasks" / "main.yml").read_text(encoding="utf-8"))
        ssl_tasks = {task["name"]: task for task in _walk_tasks(ssl_list)}
        ssl_names = [task["name"] for task in ssl_list]
        for task in ssl_tasks.values():
            self.assertNotIn("ansible.builtin.shell", task)
        stage_copy_task = ssl_tasks["Copy PVE SSL certificate chain and key to /etc/ssl"]
        stage_copy = stage_copy_task["ansible.builtin.copy"]
        self.assertEqual(stage_copy["owner"], "root")
        self.assertEqual(stage_copy["group"], "www-data")
        self.assertEqual(stage_copy["mode"], "0640")
        self.assertNotIn("unsafe_writes", stage_copy)
        self.assertEqual(stage_copy_task["no_log"], NO_LOG)

        cert_cmd = next(t for t in ssl_list if "openssl x509 -in /etc/ssl/pveproxy-ssl.pem -noout -pubkey" in t.get("ansible.builtin.command", ""))
        key_cmd = next(t for t in ssl_list if "openssl pkey -in /etc/ssl/pveproxy-ssl.key -pubout" in t.get("ansible.builtin.command", ""))
        pair_assert = next(t for t in ssl_list if "ansible.builtin.assert" in t)
        precreate_name = "Pre-create PVE SSL certificate chain and key in /etc/pve/local"
        precreate_task = ssl_tasks[precreate_name]
        precreate = precreate_task["ansible.builtin.file"]
        self.assertEqual(precreate["path"], "{{ item }}")
        self.assertEqual(precreate["state"], "touch")
        self.assertEqual(precreate["mode"], "0640")
        self.assertEqual(precreate["modification_time"], "preserve")
        self.assertEqual(precreate["access_time"], "preserve")
        for attr in ("owner", "group"):
            self.assertNotIn(attr, precreate)
        self.assertEqual(precreate_task["no_log"], NO_LOG)
        self.assertEqual(precreate_task["when"], "not ansible_check_mode")
        self.assertEqual(
            precreate_task["with_items"],
            ["/etc/pve/local/pveproxy-ssl.key", "/etc/pve/local/pveproxy-ssl.pem"],
        )

        for validation_task in (cert_cmd, key_cmd, pair_assert):
            self.assertEqual(validation_task.get("no_log"), NO_LOG, validation_task["name"])
            self.assertLess(ssl_names.index(validation_task["name"]), ssl_names.index(precreate_name))
        self.assertLess(ssl_names.index(precreate_name), ssl_names.index("Install PVE SSL certificate chain and key"))
        self.assertIs(cert_cmd["changed_when"], False)
        self.assertIs(key_cmd["changed_when"], False)

        final_copy_task = ssl_tasks["Install PVE SSL certificate chain and key"]
        final_copy = final_copy_task["ansible.builtin.copy"]
        self.assertIs(final_copy["remote_src"], True)
        self.assertIs(final_copy["unsafe_writes"], True)
        for attr in ("owner", "group", "mode"):
            self.assertNotIn(attr, final_copy)
        self.assertEqual(final_copy_task["no_log"], NO_LOG)
        self.assertEqual(final_copy_task["when"], "not ansible_check_mode")
        self.assertEqual(final_copy_task["notify"], ["Restart pveproxy"])

        add_node = yaml.safe_load((ROLES / "cluster" / "tasks" / "pve_add_node.yml").read_text(encoding="utf-8"))
        self.assertEqual(len(add_node), 1)
        self.assertIn("block", add_node[0])
        self.assertIn("always", add_node[0])
        block_cmds = [t for t in _walk_tasks(add_node[0]["block"]) if "ansible.builtin.command" in t]
        self.assertEqual(len(block_cmds), 1)
        self.assertIn("pvecm add", block_cmds[0]["ansible.builtin.command"])
        self.assertEqual(block_cmds[0]["throttle"], 1)
        self.assertEqual(block_cmds[0]["args"]["creates"], "{{ pve_cluster_conf }}")
        cleanup = [t for t in add_node[0]["always"] if t.get("ansible.builtin.blockinfile", {}).get("state") == "absent"]
        self.assertEqual(len(cleanup), 1)
        self.assertEqual(cleanup[0]["when"], "pve_manage_ssh | bool")

        raw_ceph = yaml.safe_load((ROLES / "ceph" / "tasks" / "main.yml").read_text(encoding="utf-8"))
        crush_block = next(t for t in _walk_tasks(raw_ceph) if "always" in t and any(
            c.get("name") == "Cleanup temp files from generating new crushmap" for c in t["always"]
        ))
        self.assertIn("pve_ceph_crush_rules", json.dumps(crush_block["when"]))
        block_names = [t["name"] for t in _walk_tasks(crush_block["block"])]
        self.assertIn("Regenerate Ceph CRUSH map", block_names)

    def test_f4_ceph_fs_create_uses_real_return_code(self):
        self.write_bin("ceph", FAKE_CEPH_FS)
        self.write_bin("pveceph", FAKE_PVECEPH_FS)
        block = _load_tasks(ROLES / "ceph" / "tasks" / "main.yml")["Create Ceph filesystems and client keys"]
        variables = {
            "pve_ceph_network": "127.0.0.0/8",
            "_ceph_init_mon": "localhost",
            "groups": {"proxmox": ["localhost"]},
            "pve_ceph_fs": [{"name": "cephfs", "storage": "cephfs", "pgs": 16, "rule": "replicated_rule"}],
        }
        rc, out = self.run_play([block], variables, extra_env={"FAKE_PVECEPH_FS_FAIL": "0"})
        self.assertEqual(rc, 0, out)

        rc, out = self.run_play([block], variables, extra_env={"FAKE_PVECEPH_FS_FAIL": "1"})
        self.assertNotEqual(rc, 0, out)
        self.assertNotIn("Conditional result", out)
        self.assertIn("metadata pool missing (simulated)", out)

    def test_f13_realm_modes_enforce_pmxcfs_0700_and_0600(self):
        tasks = _load_tasks(ROLES / "pve" / "tasks" / "realms_config.yml")
        fake_pve = self.workdir / "pve"
        realm_root = fake_pve / "priv" / "realm"
        selected = _rewrite_tmp(
            [
                tasks["Ensure /etc/pve/priv/realm/ exists"],
                tasks["Pre-create ldap-based realm secret files"],
                tasks["Update ldap-based realm secret files"],
            ],
            {"/etc/pve/priv/realm": str(realm_root)},
        )
        interpreter = self.write_bin("python-pmxcfs", FAKE_PMXCFS_PYTHON)
        secret = "FAKE_LDAP_BIND_SECRET_S3CR3T"
        variables = {
            "ansible_python_interpreter": str(interpreter),
            "pve_no_log": True,
            "pve_domains_cfg": [{
                "name": "ldap-test",
                "type": "ldap",
                "attributes": {"server": "ldap.invalid", "bind_password": secret},
            }],
        }
        extra_env = {"FAKE_PVE_ROOT": str(fake_pve)}
        # /etc/pve and /etc/pve/priv (0700) already exist on a PVE node; priv/realm is absent.
        (fake_pve / "priv").mkdir(parents=True)
        (fake_pve / "priv").chmod(0o700)

        # Absent destination in check mode: previews changes without writing or leaking.
        rc, out = self.run_play(selected, variables, ("--check", "-v", "--diff"), extra_env=extra_env)
        self.assertEqual(rc, 0, out)
        self.assertIn("changed=3", out)
        self.assertNotIn(secret, out)
        self.assertFalse(realm_root.exists())

        # Fresh apply creates priv/realm as 0700 and the secret as 0600 under the shim.
        rc, out = self.run_play(selected, variables, ("-v", "--diff"), extra_env=extra_env)
        self.assertEqual(rc, 0, out)
        self.assertIn("changed=3", out)
        self.assertNotIn(secret, out)
        pw_file = realm_root / "ldap-test.pw"
        dir_stat = realm_root.stat()
        pw_stat = pw_file.stat()
        self.assertEqual(stat.S_IMODE(dir_stat.st_mode), 0o700)
        self.assertEqual(stat.S_IMODE(pw_stat.st_mode), 0o600)
        self.assertEqual(pw_file.read_text(encoding="utf-8"), secret)

        # Only root can traverse priv/realm or read the bind password.
        self.assertTrue(_posix_allows(dir_stat.st_mode, 0, 33, 0, [0], 0o7))
        self.assertTrue(_posix_allows(pw_stat.st_mode, 0, 33, 0, [0], 0o6))
        self.assertFalse(_posix_allows(dir_stat.st_mode, 0, 33, 33, [33], 0o1))
        self.assertFalse(_posix_allows(pw_stat.st_mode, 0, 33, 33, [33], 0o4))
        self.assertFalse(_posix_allows(dir_stat.st_mode, 0, 33, 99999, [99999], 0o7))
        self.assertFalse(_posix_allows(pw_stat.st_mode, 0, 33, 99999, [99999], 0o7))

        # Existing destination: second run is idempotent.
        rc, out = self.run_play(selected, variables, ("-v", "--diff"), extra_env=extra_env)
        self.assertEqual(rc, 0, out)
        self.assertIn("changed=0", out)
        self.assertNotIn(secret, out)

        # Changed secret in check mode leaves the existing 0600 file untouched.
        new_secret = "FAKE_LDAP_BIND_SECRET_ROTATED_S3CR3T"
        rotated = {
            **variables,
            "pve_domains_cfg": [{
                "name": "ldap-test",
                "type": "ldap",
                "attributes": {"server": "ldap.invalid", "bind_password": new_secret},
            }],
        }
        rc, out = self.run_play(selected, rotated, ("--check", "-v", "--diff"), extra_env=extra_env)
        self.assertEqual(rc, 0, out)
        self.assertIn("changed=1", out)
        self.assertNotIn(secret, out)
        self.assertNotIn(new_secret, out)
        self.assertEqual(pw_file.read_text(encoding="utf-8"), secret)

        rc, out = self.run_play(selected, rotated, ("-v", "--diff"), extra_env=extra_env)
        self.assertEqual(rc, 0, out)
        self.assertIn("changed=1", out)
        self.assertNotIn(new_secret, out)
        self.assertEqual(pw_file.read_text(encoding="utf-8"), new_secret)
        self.assertEqual(stat.S_IMODE(pw_file.stat().st_mode), 0o600)

        rc, out = self.run_play(selected, rotated, ("-v", "--diff"), extra_env=extra_env)
        self.assertEqual(rc, 0, out)
        self.assertIn("changed=0", out)
        self.assertNotIn(new_secret, out)

        # Existing priv/realm directory with an absent .pw file only changes the two file tasks.
        pw_file.unlink()
        rc, out = self.run_play(selected, rotated, ("-v", "--diff"), extra_env=extra_env)
        self.assertEqual(rc, 0, out)
        self.assertIn("changed=2", out)
        self.assertNotIn(new_secret, out)
        self.assertEqual(pw_file.read_text(encoding="utf-8"), new_secret)
        self.assertEqual(stat.S_IMODE(pw_file.stat().st_mode), 0o600)

        rc, out = self.run_play(selected, rotated, ("-v", "--diff"), extra_env=extra_env)
        self.assertEqual(rc, 0, out)
        self.assertIn("changed=0", out)
        self.assertNotIn(new_secret, out)

    def _make_ssl_pair(self, name):
        key = self.workdir / ("%s.key" % name)
        cert = self.workdir / ("%s.pem" % name)
        subprocess.run(
            [
                OPENSSL, "req", "-x509", "-newkey", "ec",
                "-pkeyopt", "ec_paramgen_curve:prime256v1", "-nodes",
                "-days", "1", "-subj", "/CN=%s.invalid" % name,
                "-keyout", str(key), "-out", str(cert),
            ],
            check=True,
            capture_output=True,
        )
        return key.read_text(encoding="utf-8"), cert.read_text(encoding="utf-8")

    def test_f5_f6_ssl_validates_pair_and_copies_idempotently(self):
        key_a, cert_a = self._make_ssl_pair("a")
        key_b, _cert_b = self._make_ssl_pair("b")
        key_body = "".join(key_a.splitlines()[1:-1])[:32]

        stage = self.workdir / "etc-ssl"
        local = self.workdir / "pve-local"
        stage.mkdir()
        local.mkdir()
        # Destinations start absent, as on a fresh PVE node without SSL overrides.
        self.assertEqual(list(local.iterdir()), [])
        handler_marker = self.workdir / "pveproxy-restarted"
        raw_tasks = yaml.safe_load((ROLES / "ssl" / "tasks" / "main.yml").read_text(encoding="utf-8"))
        # Raw task lists run outside a role; the leading meta: end_role guard is covered in test_role_guards.py.
        raw_tasks = [t for t in raw_tasks if t.get("ansible.builtin.meta") != "end_role"]
        tasks = _rewrite_tmp(raw_tasks, {"/etc/ssl": str(stage), "/etc/pve/local": str(local)})
        handlers = [{
            "name": "Restart pveproxy",
            "ansible.builtin.file": {"path": str(handler_marker), "state": "touch"},
        }]
        variables = {
            "pve_no_log": True,
            "pve_ssl_private_key": key_a,
            "pve_ssl_certificate": cert_a,
        }

        rc, out = self.run_play(tasks, variables, ("-v", "--diff"), handlers=handlers)
        self.assertEqual(rc, 0, out)
        self.assertNotIn(key_body, out)
        self.assertTrue(handler_marker.exists())
        for folder, key_content, cert_content in ((stage, key_a, cert_a), (local, key_a, cert_a)):
            self.assertEqual((folder / "pveproxy-ssl.key").read_text(encoding="utf-8"), key_content)
            self.assertEqual((folder / "pveproxy-ssl.pem").read_text(encoding="utf-8"), cert_content)
            self.assertEqual(stat.S_IMODE((folder / "pveproxy-ssl.key").stat().st_mode), 0o640)
            self.assertEqual(stat.S_IMODE((folder / "pveproxy-ssl.pem").stat().st_mode), 0o640)

        handler_marker.unlink()
        rc, out = self.run_play(tasks, variables, ("-v", "--diff"), handlers=handlers)
        self.assertEqual(rc, 0, out)
        self.assertIn("changed=0", out)
        self.assertFalse(handler_marker.exists())

        # Mismatching key must fail before /etc/pve/local is touched or restart notified.
        rc, out = self.run_play(
            tasks, {**variables, "pve_ssl_private_key": key_b}, ("-v", "--diff"), handlers=handlers
        )
        self.assertNotEqual(rc, 0, out)
        self.assertNotIn(key_body, out)
        self.assertEqual((local / "pveproxy-ssl.key").read_text(encoding="utf-8"), key_a)
        self.assertFalse(handler_marker.exists())

        # Missing destination directory must fail before /etc/pve/local is populated.
        for path in local.iterdir():
            path.unlink()
        local.rmdir()
        rc, out = self.run_play(tasks, variables, ("-v", "--diff"), handlers=handlers)
        self.assertNotEqual(rc, 0, out)
        self.assertIn("could not touch target", out)
        self.assertFalse(handler_marker.exists())

        # Without the pre-create task, copy's atomic_move chmods absent targets to 0666 & ~umask (0644).
        local.mkdir()
        no_precreate = [t for t in tasks if t.get("ansible.builtin.file", {}).get("state") != "touch"]
        rc, out = self.run_play(no_precreate, variables, ("-v", "--diff"), handlers=handlers)
        self.assertEqual(rc, 0, out)
        self.assertEqual(stat.S_IMODE((local / "pveproxy-ssl.key").stat().st_mode), 0o644)
        self.assertEqual(stat.S_IMODE((local / "pveproxy-ssl.pem").stat().st_mode), 0o644)

    def test_f5_f6_ssl_check_mode_does_not_write_or_restart(self):
        key_a, cert_a = self._make_ssl_pair("check")
        stage = self.workdir / "check-ssl"
        local = self.workdir / "check-local"
        stage.mkdir()
        local.mkdir()
        handler_marker = self.workdir / "check-restarted"
        raw_tasks = yaml.safe_load((ROLES / "ssl" / "tasks" / "main.yml").read_text(encoding="utf-8"))
        raw_tasks = [t for t in raw_tasks if t.get("ansible.builtin.meta") != "end_role"]
        tasks = _rewrite_tmp(raw_tasks, {"/etc/ssl": str(stage), "/etc/pve/local": str(local)})
        handlers = [{
            "name": "Restart pveproxy",
            "ansible.builtin.file": {"path": str(handler_marker), "state": "touch"},
        }]
        rc, out = self.run_play(
            tasks,
            {"pve_no_log": True, "pve_ssl_private_key": key_a, "pve_ssl_certificate": cert_a},
            ("--check",),
            handlers=handlers,
        )
        self.assertEqual(rc, 0, out)
        self.assertEqual(list(stage.iterdir()), [])
        self.assertEqual(list(local.iterdir()), [])
        self.assertFalse(handler_marker.exists())

    def test_f8_cluster_add_node_cleans_known_hosts_on_failure(self):
        pvecm_log = self.workdir / "pvecm.log"
        self.write_bin("pvecm", FAKE_PVECM)
        known_hosts = self.workdir / "known_hosts"
        tasks = _rewrite_tmp(
            yaml.safe_load((ROLES / "cluster" / "tasks" / "pve_add_node.yml").read_text(encoding="utf-8")),
            {"/root/.ssh/known_hosts": str(known_hosts)},
        )
        seed = [{
            "name": "Seed fake hostvars for localhost",
            "ansible.builtin.set_fact": {
                "_pve_ssh_public_key": {
                    "content": "c3NoLWVkMjU1MTkgQUFBQUMzTnphQzFsWkRJMU5URTVBQUFBSUZBS0VGQUtFRkFLRUZBS0VGQUtFRkFLRUZBS0VGQUtFRkFLRUZBS0VGQUtFcm9vdEBub2RlMQ==",
                },
                "pve_cluster_ssh_addrs": ["node1", "127.0.0.1"],
                "pve_cluster_addr0": "127.0.0.2",
            },
        }]
        variables = {
            "_init_node": "localhost",
            "pve_ssh_port": 22,
            "pve_cluster_conf": str(self.workdir / "corosync.conf"),
            "pve_manage_ssh": True,
        }
        env = {"FAKE_PVECM_LOG": str(pvecm_log), "FAKE_PVECM_FAIL": "1"}
        rc, out = self.run_play([*seed, *tasks], variables, extra_env=env)
        self.assertNotEqual(rc, 0, out)
        self.assertTrue(known_hosts.exists(), out)
        self.assertNotIn("cluster host key for joining", known_hosts.read_text(encoding="utf-8"))

        env["FAKE_PVECM_FAIL"] = "0"
        rc, out = self.run_play([*seed, *tasks], variables, extra_env=env)
        self.assertEqual(rc, 0, out)
        self.assertNotIn("cluster host key for joining", known_hosts.read_text(encoding="utf-8"))

        # creates= still skips pvecm when cluster config already exists.
        pvecm_log.unlink()
        Path(variables["pve_cluster_conf"]).write_text("existing", encoding="utf-8")
        rc, out = self.run_play([*seed, *tasks], variables, extra_env=env)
        self.assertEqual(rc, 0, out)
        self.assertFalse(pvecm_log.exists())

        # pve_manage_ssh=false skips the cleanup task and leaves known_hosts untouched.
        known_hosts.write_text("existing-entry\n", encoding="utf-8")
        env["FAKE_PVECM_FAIL"] = "1"
        Path(variables["pve_cluster_conf"]).unlink()
        rc, out = self.run_play([*seed, *tasks], {**variables, "pve_manage_ssh": False}, extra_env=env)
        self.assertNotEqual(rc, 0, out)
        self.assertEqual(known_hosts.read_text(encoding="utf-8"), "existing-entry\n")
        self.assertRegex(
            out,
            r"TASK \[Remove the cluster host's public key from root user's known_hosts\] \*+\nskipping: \[localhost\]",
        )

    def test_f8_ceph_crush_rules_empty_guard_and_always_cleanup(self):
        crush_log = self.workdir / "crush.log"
        self.write_bin("ceph", FAKE_CRUSH_CEPH)
        self.write_bin("crushtool", FAKE_CRUSHTOOL)
        self.write_bin("pveceph", FAKE_PVECEPH_POOL)
        block = _load_tasks(ROLES / "ceph" / "tasks" / "main.yml")["Configure Ceph CRUSH rules"]
        env = {"FAKE_CRUSH_LOG": str(crush_log)}
        variables = {
            "_ceph_init_mon": "localhost",
            "pve_ceph_crush_rules": [],
            "pve_ceph_pools": [{"name": "newpool"}],
        }

        rc, out = self.run_play([block], variables, extra_env=env)
        self.assertEqual(rc, 0, out)
        calls = crush_log.read_text(encoding="utf-8").splitlines()
        self.assertIn("ceph osd pool ls", calls)
        self.assertIn("pveceph pool create newpool", calls)
        self.assertFalse(any("crush" in line and "pool" not in line for line in calls), calls)
        self.assertFalse(any("crushtool" in line for line in calls), calls)
        self.assertEqual(list(self.workdir.glob("crush_map_*")), [])
        self.assertEqual(list(self.workdir.glob("new_crush_map_*")), [])

        crush_log.unlink()
        variables["pve_ceph_crush_rules"] = [{"name": "replicated", "min_size": 2}]
        rc, out = self.run_play([block], variables, extra_env={**env, "FAKE_CRUSHTOOL_FAIL": "1"})
        self.assertNotEqual(rc, 0, out)
        self.assertEqual(list(self.workdir.glob("crush_map_*")), [])
        self.assertEqual(list(self.workdir.glob("new_crush_map_*")), [])

        rc, out = self.run_play([block], variables, extra_env=env)
        self.assertEqual(rc, 0, out)
        calls = crush_log.read_text(encoding="utf-8").splitlines()
        self.assertIn("ceph osd setcrushmap -i new_crush_map_compressed", calls)
        self.assertEqual(list(self.workdir.glob("crush_map_*")), [])
        self.assertEqual(list(self.workdir.glob("new_crush_map_*")), [])


if __name__ == "__main__":
    unittest.main()
