"""Static contract checks for CI workflows, Vagrant packaging, and metadata."""

import fnmatch
import re
import unittest
from pathlib import Path

try:
    import yaml
except ImportError:
    yaml = None

REPO_ROOT = Path(__file__).resolve().parents[2]
WORKFLOWS = REPO_ROOT / ".forgejo" / "workflows"


def _load_yaml(path):
    if yaml is None:
        raise unittest.SkipTest("PyYAML is required")
    return yaml.safe_load(path.read_text(encoding="utf-8"))


def _steps(workflow_name, job_name):
    workflow = _load_yaml(WORKFLOWS / workflow_name)
    return workflow["jobs"][job_name]["steps"]


def _step_run(steps, name):
    for step in steps:
        if step.get("name") == name:
            return step["run"]
    raise AssertionError("step not found: %s" % name)


class CiPackagingContractsTest(unittest.TestCase):
    def test_ci_build_merges_stderr_before_tee_with_pipefail(self):
        run = _step_run(
            _steps("ci.yml", "build-and-syntax-check"),
            "Build the collection (fail on Ansible collection warnings)",
        )
        self.assertIn("set -o pipefail", run)
        self.assertRegex(
            run,
            r"(?m)^\s*ansible-galaxy collection build --force 2>&1 \| tee build\.log$",
        )
        for line in run.splitlines():
            if "ansible-galaxy collection build" in line and "| tee" in line:
                self.assertIn("2>&1 | tee", line)
        self.assertIn("if grep -E '^\\[WARNING\\]:' build.log; then", run)
        self.assertNotIn('grep -i "warning"', run)

    def test_workflows_pin_ansible_versions_and_keep_sanity_aligned(self):
        for workflow_path in sorted(WORKFLOWS.glob("*.yml")):
            workflow = _load_yaml(workflow_path)
            for job in workflow["jobs"].values():
                for step in job["steps"]:
                    run = step.get("run", "")
                    if "pip install" not in run:
                        continue
                    if "ansible-core" in run:
                        self.assertIn('"ansible-core~=2.21.0"', run, workflow_path.name)
                    if "ansible-lint" in run:
                        self.assertIn('"ansible-lint~=26.6.0"', run, workflow_path.name)

        ci_text = (WORKFLOWS / "ci.yml").read_text(encoding="utf-8")
        self.assertIn("tests/sanity/ignore-X.Y.txt", ci_text)
        self.assertTrue((REPO_ROOT / "tests" / "sanity" / "ignore-2.21.txt").is_file())
        sanity_run = _step_run(
            _steps("ci.yml", "sanity-and-unit-tests"),
            "Run ansible-test sanity on modules and module_utils",
        )
        self.assertIn(
            "ansible-test sanity plugins/modules/ plugins/module_utils/", sanity_run
        )

    def test_vagrant_package_role_expands_tarball_with_fileglob(self):
        play = _load_yaml(REPO_ROOT / "tests" / "vagrant" / "package_role.yml")[0]
        self.assertEqual(play["hosts"], "localhost")
        self.assertEqual(play["connection"], "local")
        self.assertIs(play["gather_facts"], False)
        install = next(
            task
            for task in play["tasks"]
            if task["name"]
            == "Install the built collection into the playbook-local collections path"
        )
        self.assertEqual(
            install["with_fileglob"],
            "{{ playbook_dir }}/thystips-proxmox-*.tar.gz",
        )
        command = install["ansible.builtin.command"]
        self.assertIn("{{ item }}", command)
        self.assertNotIn("*.tar.gz", command)
        self.assertIn("--force", command)
        self.assertIn('-p "{{ playbook_dir }}/collections"', command)
        self.assertIs(install["changed_when"], True)
        gitignore = (REPO_ROOT / ".gitignore").read_text(encoding="utf-8").splitlines()
        self.assertIn("tests/vagrant/collections/", gitignore)

    def test_galaxy_declares_licenses_and_ships_license_files(self):
        galaxy = _load_yaml(REPO_ROOT / "galaxy.yml")
        self.assertEqual(set(galaxy["license"]), {"MIT", "Apache-2.0"})
        self.assertEqual(galaxy["license_file"], "LICENSE")
        imports = (REPO_ROOT / "LICENSE_IMPORTS").read_text(encoding="utf-8")
        self.assertIn("plugins/modules/pve_ceph_volume.py", imports)
        self.assertIn("Apache License, Version 2.0", imports)
        for name in ("LICENSE", "LICENSE_IMPORTS"):
            self.assertTrue((REPO_ROOT / name).is_file(), name)
            for pattern in galaxy.get("build_ignore", []):
                self.assertFalse(
                    fnmatch.fnmatch(name, pattern)
                    or fnmatch.fnmatch("/" + name, pattern),
                    "%s is excluded by build_ignore pattern %s" % (name, pattern),
                )

    def test_docs_and_lint_ignore_match_collection_layout(self):
        ceph_readme = (REPO_ROOT / "roles" / "ceph" / "README.md").read_text(
            encoding="utf-8"
        )
        self.assertIn("`repository` and `install` sub-roles", ceph_readme)
        self.assertNotIn("`repository` and `pve` sub-roles", ceph_readme)

        pve_readme = (REPO_ROOT / "roles" / "pve" / "README.md").read_text(
            encoding="utf-8"
        )
        for phrase in ("root dataset", "existing ZFS pool", "zpool on disk must already exist"):
            self.assertIn(phrase, pve_readme)

        proxmox_readme = (REPO_ROOT / "roles" / "proxmox" / "README.md").read_text(
            encoding="utf-8"
        )
        for phrase in ("molecule test -s default", "molecule test -s vm", "tests/vagrant"):
            self.assertIn(phrase, proxmox_readme)

        review_fixes = (
            REPO_ROOT / "changelogs" / "fragments" / "review-fixes.yml"
        ).read_text(encoding="utf-8")
        self.assertIn("``feat/collection``", review_fixes)
        self.assertNotIn("``main``", review_fixes)

        lint_ignore = (REPO_ROOT / ".ansible-lint-ignore").read_text(encoding="utf-8")
        self.assertNotIn("roles/proxmox/handlers/main.yml", lint_ignore)


if __name__ == "__main__":
    unittest.main()
