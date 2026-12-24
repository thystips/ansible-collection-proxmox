"""Static contract checks for CI workflows, packaging, and metadata."""

import fnmatch
import os
import shlex
import shutil
import stat
import subprocess
import sys
import tarfile
import tempfile
import unittest
from pathlib import Path
from unittest import mock

try:
    import yaml
except ImportError:
    yaml = None

try:
    import tomllib
except ImportError:  # Python < 3.11
    tomllib = None

REPO_ROOT = Path(__file__).resolve().parents[2]
WORKFLOW_ROOTS = {
    "github": REPO_ROOT / ".github" / "workflows",
}
WORKFLOW_COUNTS = {"github": 5}
CHECKOUT_COUNTS = {"github": 5}
WORKFLOWS = WORKFLOW_ROOTS["github"]
CHECKOUT_SHA = "3d3c42e5aac5ba805825da76410c181273ba90b1"  # v7.0.1
ACT_IMAGE = (
    "ghcr.io/catthehacker/ubuntu:act-24.04@"
    "sha256:7154a5197902e106c298da92907693aa61ca21b632dc4f824098782a64df0741"
)
GALAXY_DEPENDENCIES = {
    "ansible.posix": ">=2.2.2,<3",
    "community.general": ">=14.0.1,<15",
    "ansible.utils": ">=6.1.1,<7",
}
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


def _load_yaml(path):
    if yaml is None:
        raise unittest.SkipTest("PyYAML is required")
    return yaml.safe_load(path.read_text(encoding="utf-8"))


def _load_toml(path):
    if tomllib is None:
        raise unittest.SkipTest("tomllib is required")
    return tomllib.loads(path.read_text(encoding="utf-8"))


def _steps(workflow_name, job_name, root=WORKFLOWS):
    workflow = _load_yaml(root / workflow_name)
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
        self.assertIn(
            "if grep -E $'^(\\033\\[[0-9;]*m)*\\[WARNING\\]:' build.log; then", run
        )
        self.assertNotIn('grep -i "warning"', run)

    def test_ci_build_warning_gate_handles_ansi_and_python_warnings(self):
        run = _step_run(
            _steps("ci.yml", "build-and-syntax-check"),
            "Build the collection (fail on Ansible collection warnings)",
        )
        gate = run[run.index("if grep") :]
        cases = {
            "plain-warning": ("[WARNING]: fake packaging issue\n", 1),
            "ansi-warning": ("\x1b[1;35m[WARNING]: fake packaging issue\x1b[0m\n", 1),
            "multi-ansi-warning": (
                "\x1b[0m\x1b[1m\x1b[35m[WARNING]: fake packaging issue\x1b[0m\n",
                1,
            ),
            "python-deprecation": (
                "site-packages/ansible/_internal/_ssh/_ssh_agent.py:18: "
                "CryptographyDeprecationWarning: DSA is deprecated\n"
                "  from cryptography.hazmat.primitives.asymmetric.dsa import (\n",
                0,
            ),
            "clean": ("Created collection artifact\n", 0),
        }
        for label, (content, expected_rc) in cases.items():
            with self.subTest(case=label):
                with tempfile.TemporaryDirectory() as tmp:
                    Path(tmp, "build.log").write_text(content, encoding="utf-8")
                    result = subprocess.run(
                        ["bash", "-c", gate],
                        cwd=tmp,
                        capture_output=True,
                        text=True,
                        check=False,
                    )
                    self.assertEqual(result.returncode, expected_rc, result.stdout)

    def test_workflows_pin_ansible_versions_and_keep_sanity_aligned(self):
        pyproject = _load_toml(REPO_ROOT / "pyproject.toml")
        locked = {
            package["name"]: package["version"]
            for package in _load_toml(REPO_ROOT / "uv.lock")["package"]
        }
        specs = list(pyproject["project"]["dependencies"])
        specs.extend(pyproject["dependency-groups"]["dev"])
        for spec in (
            "ansible-core~=2.21.0",
            "ansible-lint~=26.6.0",
            "jmespath==1.1.0",
            "pyyaml==6.0.5",
            "antsibull-changelog==0.38.0",
        ):
            self.assertIn(spec, specs)
        self.assertTrue(
            locked["ansible-core"].startswith("2.21."), locked["ansible-core"]
        )
        self.assertTrue(
            locked["ansible-lint"].startswith("26.6."), locked["ansible-lint"]
        )
        self.assertEqual(locked["jmespath"], "1.1.0")
        self.assertEqual(locked["pyyaml"], "6.0.5")
        self.assertEqual(locked["antsibull-changelog"], "0.38.0")

        for root in WORKFLOW_ROOTS.values():
            for workflow_path in sorted(root.glob("*.yml")):
                workflow = _load_yaml(workflow_path)
                for job in workflow["jobs"].values():
                    for step in job.get("steps", []):
                        run = step.get("run", "")
                        if "pip install" in run:
                            # This one step deliberately installs unpinned latest
                            # stable Ansible tooling with `uv pip install` into an
                            # ephemeral Python 3.13 venv: ansible-core 2.22 requires
                            # Python >= 3.13, which the locked Python 3.12
                            # environment cannot provide. Only this step may bypass
                            # uv.lock, and plain pip there still only bootstraps uv.
                            if (
                                workflow_path.name == "latest.yml"
                                and step.get("name")
                                == "Install latest stable tooling in an ephemeral Python 3.13 venv"
                            ):
                                for line in run.splitlines():
                                    if (
                                        "pip install" in line
                                        and "uv pip install" not in line
                                    ):
                                        self.assertEqual(
                                            [
                                                token.lower()
                                                for token in shlex.split(line)
                                                if not token.startswith("-")
                                            ],
                                            ["pip", "install", "uv==0.13.1"],
                                            workflow_path.name,
                                        )
                                continue
                            # pip only bootstraps uv; Ansible tooling comes from uv.lock.
                            tokens = [token.lower() for token in shlex.split(run)]
                            self.assertIn("uv==0.13.1", tokens, workflow_path.name)
                            for name in (
                                "ansible-core",
                                "ansible-lint",
                                "jmespath",
                                "pyyaml",
                                "antsibull-changelog",
                            ):
                                self.assertNotIn(name, tokens, workflow_path.name)
                        if "uv sync" in run:
                            self.assertIn(
                                "--locked", shlex.split(run), workflow_path.name
                            )

        for workflow_name, job_name in (
            ("ci.yml", "build-and-syntax-check"),
            ("ci.yml", "sanity-and-unit-tests"),
            ("lint.yml", "ansible-lint"),
            ("galaxy.yml", "publish"),
        ):
            runs = [step.get("run", "") for step in _steps(workflow_name, job_name)]
            self.assertTrue(
                any("uv sync --locked" in run for run in runs),
                (workflow_name, job_name),
            )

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

    def test_lint_workflow_lints_the_changelog(self):
        run = _step_run(
            _steps("lint.yml", "ansible-lint"),
            "Lint the changelog",
        )
        self.assertIn("set -euo pipefail", run)
        self.assertNotIn("pip install", run)
        self.assertIn("antsibull-changelog lint\n", run)
        self.assertIn(
            "antsibull-changelog lint-changelog-yaml changelogs/changelog.yaml\n",
            run,
        )
        self.assertNotIn("${{", run)
        locked = {
            package["name"]: package["version"]
            for package in _load_toml(REPO_ROOT / "uv.lock")["package"]
        }
        self.assertEqual(locked["antsibull-changelog"], "0.38.0")

    def test_galaxy_declares_licenses_and_ships_license_files(self):
        galaxy = _load_yaml(REPO_ROOT / "galaxy.yml")
        self.assertEqual(set(galaxy["license"]), {"GPL-3.0-or-later"})
        self.assertNotIn("license_file", galaxy)
        imports = (REPO_ROOT / "LICENSE_IMPORTS").read_text(encoding="utf-8")
        self.assertIn("plugins/modules/pve_ceph_volume.py", imports)
        self.assertIn("Apache License, Version 2.0", imports)
        for role in ROLES:
            meta = _load_yaml(REPO_ROOT / "roles" / role / "meta" / "main.yml")
            self.assertEqual(
                meta["galaxy_info"]["license"], "GPL-3.0-or-later", role
            )
        for name in ("LICENSE", "LICENSE-MIT", "LICENSE-APACHE", "LICENSE_IMPORTS"):
            self.assertTrue((REPO_ROOT / name).is_file(), name)
            for pattern in galaxy.get("build_ignore", []):
                self.assertFalse(
                    fnmatch.fnmatch(name, pattern)
                    or fnmatch.fnmatch("/" + name, pattern),
                    "%s is excluded by build_ignore pattern %s" % (name, pattern),
                )
        self.assertIn("LICENSE-APACHE", imports)
        gpl = (REPO_ROOT / "LICENSE").read_text(encoding="utf-8")
        self.assertIn("GNU GENERAL PUBLIC LICENSE", gpl)
        self.assertIn("Version 3, 29 June 2007", gpl)
        self.assertIn("TERMS AND CONDITIONS", gpl)
        mit = (REPO_ROOT / "LICENSE-MIT").read_text(encoding="utf-8")
        self.assertIn("Copyright (c) 2016 Musee Ullah", mit)
        self.assertIn("Copyright (c) 2026 ThysTips", mit)
        self.assertIn("Permission is hereby granted, free of charge", mit)
        self.assertIn("THE SOFTWARE IS PROVIDED \"AS IS\"", mit)
        apache = (REPO_ROOT / "LICENSE-APACHE").read_text(encoding="utf-8")
        self.assertTrue(
            apache.startswith(
                "\n                                 Apache License\n"
                "                           Version 2.0, January 2004\n"
                "                        http://www.apache.org/licenses/\n"
            )
        )
        for section in (
            "1. Definitions.",
            "2. Grant of Copyright License.",
            "3. Grant of Patent License.",
            "4. Redistribution.",
            "5. Submission of Contributions.",
            "6. Trademarks.",
            "7. Disclaimer of Warranty.",
            "8. Limitation of Liability.",
            "9. Accepting Warranty or Additional Liability.",
            "APPENDIX: How to apply the Apache License to your work.",
        ):
            self.assertIn(section, apache)
        self.assertGreater(len(apache), 11000)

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
        for phrase in ("molecule test -s default", "molecule test -s vm"):
            self.assertIn(phrase, proxmox_readme)
        self.assertIn("## Credits", proxmox_readme)
        self.assertNotIn("## Contributors", proxmox_readme)
        self.assertIn("Musee Ullah", proxmox_readme)
        self.assertIn("lae.proxmox", proxmox_readme)
        self.assertIn(
            "https://github.com/lae/ansible-role-proxmox/graphs/contributors",
            proxmox_readme,
        )
        self.assertNotIn("Fabien Brachere", proxmox_readme)

        lint_ignore = (REPO_ROOT / ".ansible-lint-ignore").read_text(encoding="utf-8")
        self.assertNotIn("roles/proxmox/handlers/main.yml", lint_ignore)

    def test_docs_match_supported_platforms_harnesses_and_pip_deps(self):
        root_readme = (REPO_ROOT / "README.md").read_text(encoding="utf-8")
        proxmox_readme = (REPO_ROOT / "roles" / "proxmox" / "README.md").read_text(
            encoding="utf-8"
        )
        for readme in (root_readme, proxmox_readme):
            self.assertIn("Python 3.9+", readme)
            for release in ("bullseye", "bookworm", "trixie"):
                self.assertIn(release, readme.lower())
            self.assertNotIn("buster", readme.lower())
            self.assertNotIn("6.x/7.x", readme)
            self.assertNotIn("remplace désormais", readme)
        self.assertIn("Proxmox Virtual Environment 7.x/8.x/9.x", proxmox_readme)
        self.assertIn("Debian Bullseye (11), Bookworm (12) and Trixie (13)", proxmox_readme)

        meta_paths = sorted((REPO_ROOT / "roles").glob("*/meta/main.yml"))
        self.assertEqual({p.parent.parent.name for p in meta_paths}, set(ROLES))
        for meta_path in meta_paths:
            role = meta_path.parent.parent.name
            with self.subTest(role=role):
                info = _load_yaml(meta_path)["galaxy_info"]
                description = info["description"]
                self.assertNotIn("buster", description.lower())
                self.assertNotIn("6.x", description)
                self.assertNotRegex(description, r"\bPVE 6\b")
                if role == "proxmox":
                    self.assertIn(
                        "Proxmox Virtual Environment 7.x/8.x/9.x", description
                    )
                platforms = {p["name"]: p["versions"] for p in info["platforms"]}
                self.assertEqual(
                    platforms.get("Debian"), ["bullseye", "bookworm", "trixie"]
                )
                for versions in platforms.values():
                    self.assertNotIn("buster", [v.lower() for v in versions])

        proxmox_flat = " ".join(proxmox_readme.split())
        root_flat = " ".join(root_readme.split())
        self.assertIn("recommended path for kernel validation", proxmox_flat)
        self.assertIn("recommended path", root_flat)
        for phrase in ("flexibility", "composable", "standalone", "use cases"):
            self.assertIn(phrase, root_flat)
        self.assertIn("flexibility", proxmox_flat)
        self.assertIn("## Credits", root_readme)
        self.assertIn("Musee Ullah", root_readme)
        self.assertIn("pip install jmespath\n", proxmox_readme)
        self.assertNotIn("pip install jmespath dnspython", proxmox_readme)
        self.assertIn("lookup('dig', ...)", proxmox_readme)
        self.assertIn("pip install dnspython", proxmox_readme)

    def test_vagrant_harness_removed_from_tree_and_active_docs(self):
        self.assertFalse((REPO_ROOT / "Vagrantfile").exists())
        self.assertFalse((REPO_ROOT / "tests" / "vagrant").exists())

        active_paths = [
            REPO_ROOT / "README.md",
            REPO_ROOT / "galaxy.yml",
            REPO_ROOT / ".gitignore",
            REPO_ROOT / ".ansible-lint.yml",
            REPO_ROOT / ".ansible-lint-ignore",
        ]
        active_paths.extend((REPO_ROOT / "docs").glob("*.md"))
        active_paths.extend((REPO_ROOT / "roles").glob("*/README.md"))
        active_paths.extend((REPO_ROOT / "extensions" / "molecule").glob("**/*.yml"))
        for root in WORKFLOW_ROOTS.values():
            active_paths.extend(root.glob("*.yml"))
        for path in active_paths:
            with self.subTest(path=path.relative_to(REPO_ROOT)):
                self.assertNotIn("vagrant", path.read_text(encoding="utf-8").lower())

        galaxy = _load_yaml(REPO_ROOT / "galaxy.yml")
        self.assertNotIn("Vagrantfile", galaxy.get("build_ignore", []))
        gitignore = (REPO_ROOT / ".gitignore").read_text(encoding="utf-8").splitlines()
        self.assertNotIn(".vagrant/", gitignore)
        self.assertNotIn("tests/vagrant/collections/", gitignore)

    def test_workflows_restrict_permissions_and_checkout_credentials(self):
        for forge, root in WORKFLOW_ROOTS.items():
            with self.subTest(forge=forge):
                workflow_paths = sorted(root.glob("*.yml"))
                self.assertEqual(len(workflow_paths), WORKFLOW_COUNTS[forge])
                checkout_count = 0
                for workflow_path in workflow_paths:
                    workflow = _load_yaml(workflow_path)
                    self.assertEqual(
                        workflow.get("permissions"),
                        {"contents": "read"},
                        workflow_path.name,
                    )
                    for job_name, job in workflow["jobs"].items():
                        if workflow_path.name == "docs.yml" and job_name == "publish":
                            self.assertEqual(
                                job.get("permissions"),
                                {
                                    "contents": "write",
                                    "pages": "write",
                                    "id-token": "write",
                                },
                                workflow_path.name,
                            )
                        elif (
                            workflow_path.name == "latest.yml"
                            and job_name == "report-failure"
                        ):
                            # Only the failure reporter may write issues; the
                            # detection lane itself stays read-only.
                            self.assertEqual(
                                job.get("permissions"),
                                {"contents": "read", "issues": "write"},
                                workflow_path.name,
                            )
                        else:
                            self.assertNotIn("permissions", job, workflow_path.name)
                        for step in job.get("steps", []):
                            if step.get("uses", "").startswith("actions/checkout@"):
                                checkout_count += 1
                                self.assertIs(
                                    step.get("with", {}).get("persist-credentials"),
                                    False,
                                    workflow_path.name,
                                )
                                # Omitting `ref` checks out the event's tag/SHA on push.
                                self.assertNotIn(
                                    "ref", step.get("with", {}), workflow_path.name
                                )
                self.assertEqual(checkout_count, CHECKOUT_COUNTS[forge])

    def test_docs_workflow_builds_and_publishes_without_pr_target(self):
        root = WORKFLOW_ROOTS["github"]
        docs = _load_yaml(root / "docs.yml")
        self.assertEqual(
            docs["on"],
            {
                "pull_request": None,
                "push": {"branches": ["main"], "tags": ["v*"]},
                "workflow_dispatch": None,
            },
        )
        self.assertEqual(docs["permissions"], {"contents": "read"})
        self.assertNotIn("pull_request_target", (root / "docs.yml").read_text(encoding="utf-8"))

        sha = "be617f7d7e2241f97be0d92c2cee4759e19bdfbd"
        jobs = docs["jobs"]
        self.assertEqual(set(jobs), {"build", "publish"})
        build = jobs["build"]
        self.assertEqual(
            build["uses"],
            "ansible-community/github-docs-build/.github/workflows/_shared-docs-build-push.yml@%s"
            % sha,
        )
        self.assertEqual(
            build["with"],
            {
                "collection-name": "thystips.proxmox",
                "collection-path": "thystips/proxmox",
                "squash-hierarchy": True,
                "init-lenient": False,
                "init-fail-on-error": True,
                "artifact-upload": "${{ github.event_name != 'pull_request' }}",
                "extra-collections": (
                    "ansible.posix:>=2.2.2,<3 "
                    "community.general:>=14.0.1,<15 "
                    "ansible.utils:>=6.1.1,<7"
                ),
                "intersphinx-links": "jinja2:https://jinja.palletsprojects.com/",
            },
        )
        tokens = build["with"]["extra-collections"].split()
        for name, spec in GALAXY_DEPENDENCIES.items():
            self.assertIn("%s:%s" % (name, spec), tokens)

        publish = jobs["publish"]
        self.assertEqual(publish["needs"], "build")
        self.assertEqual(
            publish["uses"],
            "ansible-community/github-docs-build/.github/workflows/_shared-docs-build-publish-gh-pages.yml@%s"
            % sha,
        )
        self.assertEqual(
            publish["if"],
            "github.event_name != 'pull_request' && "
            "github.repository == 'thystips/ansible-collection-proxmox' && "
            "(github.ref == 'refs/heads/main' || startsWith(github.ref, 'refs/tags/v'))",
        )
        self.assertEqual(
            publish["with"],
            {
                "artifact-name": "${{ needs.build.outputs.artifact-name }}",
                "publish-gh-pages-branch": True,
            },
        )
        self.assertEqual(
            publish["secrets"],
            {"GH_TOKEN": "${{ secrets.GITHUB_TOKEN }}"},
        )
        self.assertEqual(
            publish["permissions"],
            {"contents": "write", "pages": "write", "id-token": "write"},
        )

    def test_forgejo_workflows_directory_removed(self):
        self.assertFalse((REPO_ROOT / ".forgejo" / "workflows").exists())

    def test_workflows_pin_action_sha_and_container_digest(self):
        self.assertFalse((REPO_ROOT / ".github" / "dependabot.yml").exists())
        for forge, root in WORKFLOW_ROOTS.items():
            with self.subTest(forge=forge):
                for workflow_path in sorted(root.glob("*.yml")):
                    workflow = _load_yaml(workflow_path)
                    raw = workflow_path.read_text(encoding="utf-8")
                    uses_lines = [
                        line.strip()
                        for line in raw.splitlines()
                        if line.strip().startswith("uses: actions/checkout@")
                    ]
                    checkout_steps = sum(
                        1
                        for job in workflow["jobs"].values()
                        for step in job.get("steps", [])
                        if step.get("uses", "").startswith("actions/checkout@")
                    )
                    self.assertEqual(len(uses_lines), checkout_steps, workflow_path.name)
                    for line in uses_lines:
                        self.assertEqual(
                            line, "uses: actions/checkout@%s # v7.0.1" % CHECKOUT_SHA
                        )
                    for job in workflow["jobs"].values():
                        if "uses" in job:
                            self.assertNotIn("container", job, workflow_path.name)
                            self.assertNotIn("steps", job, workflow_path.name)
                            continue
                        self.assertEqual(
                            job.get("container"), ACT_IMAGE, workflow_path.name
                        )
                        for step in job["steps"]:
                            if "uses" in step:
                                self.assertRegex(
                                    step["uses"], r"^actions/checkout@[0-9a-f]{40}$"
                                )

    def test_github_workflows_set_explicit_bash_shell_for_bashisms(self):
        for workflow_path in sorted(WORKFLOW_ROOTS["github"].glob("*.yml")):
            workflow = _load_yaml(workflow_path)
            defaults = workflow.get("defaults", {})
            self.assertEqual(
                defaults.get("run", {}).get("shell"), "bash", workflow_path.name
            )
            shell = defaults["run"]["shell"]
            result = subprocess.run(
                [
                    shell,
                    "-c",
                    "set -euo pipefail; printf '%s' $'ok\\n' | grep -q '^ok$'",
                ],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(result.returncode, 0, workflow_path.name)

    def test_dependency_metadata_matches_tested_floors(self):
        runtime = _load_yaml(REPO_ROOT / "meta" / "runtime.yml")
        self.assertEqual(runtime["requires_ansible"], ">=2.21.0")
        lint_config = _load_yaml(REPO_ROOT / ".ansible-lint.yml")
        self.assertIn("2.21.", lint_config["supported_ansible_also"])
        galaxy = _load_yaml(REPO_ROOT / "galaxy.yml")
        self.assertEqual(galaxy["dependencies"], GALAXY_DEPENDENCIES)
        for role in ROLES:
            meta = _load_yaml(REPO_ROOT / "roles" / role / "meta" / "main.yml")
            self.assertEqual(meta["galaxy_info"]["min_ansible_version"], "2.21", role)
        self.assertIn(
            "Ansible >= 2.21 ", (REPO_ROOT / "README.md").read_text(encoding="utf-8")
        )

        expected_specs = [
            ("%s:%s" % (name, spec), '"%s:%s"' % (name, spec))
            for name, spec in GALAXY_DEPENDENCIES.items()
        ]
        for workflow_name, job_name in (
            ("ci.yml", "build-and-syntax-check"),
            ("lint.yml", "ansible-lint"),
        ):
            run = _step_run(_steps(workflow_name, job_name), "Install dependent collections")
            tokens = shlex.split(run)
            for token, quoted in expected_specs:
                self.assertIn(quoted, run, workflow_name)
                self.assertIn(token, tokens, workflow_name)
            for name in GALAXY_DEPENDENCIES:
                self.assertNotIn(name, tokens, workflow_name)

        # The unit-test job runs real playbooks against the locked environment,
        # so it must install the same dependencies as galaxy.yml declares.
        sanity_run = _step_run(
            _steps("ci.yml", "sanity-and-unit-tests"),
            "Install dependent collections",
        )
        sanity_tokens = shlex.split(sanity_run)
        for token, quoted in expected_specs:
            self.assertIn(quoted, sanity_run)
            self.assertIn(token, sanity_tokens)
        for name in GALAXY_DEPENDENCIES:
            self.assertNotIn(name, sanity_tokens)
        for scenario in ("default", "vm"):
            molecule = _load_yaml(
                REPO_ROOT / "extensions" / "molecule" / scenario / "molecule.yml"
            )
            command = molecule["dependency"]["command"]
            self.assertIn('"community.general:>=14.0.1,<15"', command, scenario)
            tokens = shlex.split(command)
            self.assertIn("community.general:>=14.0.1,<15", tokens, scenario)
            self.assertIn("${MOLECULE_PROJECT_DIRECTORY}", tokens, scenario)
            self.assertNotIn("community.general", tokens, scenario)

    def test_galaxy_publish_uses_token_file_without_argv_or_interpolation(self):
        for root in WORKFLOW_ROOTS.values():
            for workflow_path in sorted(root.glob("*.yml")):
                for job in _load_yaml(workflow_path)["jobs"].values():
                    for step in job.get("steps", []):
                        self.assertNotIn("${{", step.get("run", ""), workflow_path.name)

        root = WORKFLOW_ROOTS["github"]
        publish = next(
            step
            for step in _steps("galaxy.yml", "publish", root)
            if step["name"] == "Publish the collection to Galaxy"
        )
        self.assertEqual(
            publish.get("env"), {"GALAXY_API_KEY": "${{ secrets.GALAXY_API_KEY }}"}
        )
        self.assertNotIn("--token", publish["run"])

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            home = root / "home"
            ansible_dir = home / ".ansible"
            ansible_dir.mkdir(parents=True)
            os.chmod(ansible_dir, 0o777)
            token_file = ansible_dir / "galaxy_token"
            token_file.write_text("token: stale\n", encoding="utf-8")
            os.chmod(token_file, 0o644)
            (root / "thystips-proxmox-0.0.1-alpha.1.tar.gz").write_bytes(b"fake")

            bin_dir = root / "bin"
            bin_dir.mkdir()
            stub = bin_dir / "ansible-galaxy"
            stub.write_text(
                '#!/bin/sh\nprintf "%s\\n" "$@" > "$ARGV_OUT"\n', encoding="utf-8"
            )
            stub.chmod(0o755)

            fake_token = "fake-galaxy-token-0123456789abcdef"
            env = {
                **os.environ,
                "HOME": str(home),
                "GALAXY_API_KEY": fake_token,
                "PATH": "%s:%s" % (bin_dir, os.environ["PATH"]),
                "ARGV_OUT": str(root / "argv.txt"),
            }
            result = subprocess.run(
                ["bash", "-c", publish["run"]],
                cwd=root,
                env=env,
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            argv = (root / "argv.txt").read_text(encoding="utf-8").splitlines()
            self.assertEqual(
                argv,
                ["collection", "publish", "thystips-proxmox-0.0.1-alpha.1.tar.gz"],
            )
            for output in (result.stdout, result.stderr, "\n".join(argv)):
                self.assertNotIn(fake_token, output)
            self.assertEqual(stat.S_IMODE(ansible_dir.stat().st_mode), 0o700)
            self.assertEqual(stat.S_IMODE(token_file.stat().st_mode), 0o600)
            self.assertEqual(
                yaml.safe_load(token_file.read_text(encoding="utf-8")),
                {"token": fake_token},
            )
            try:
                from ansible.galaxy.token import GalaxyToken
            except ImportError:
                GalaxyToken = None
            if GalaxyToken is not None:
                with mock.patch(
                    "ansible.galaxy.token.C.GALAXY_TOKEN_PATH", str(token_file)
                ):
                    self.assertEqual(
                        GalaxyToken().headers(),
                        {"Authorization": "Token %s" % fake_token},
                    )

    def test_build_log_and_secret_exclusions_in_gitignore_and_tarball(self):
        gitignore = (REPO_ROOT / ".gitignore").read_text(encoding="utf-8").splitlines()
        for pattern in (
            "build.log",
            "*.key",
            "*.pem",
            ".env",
            ".env.*",
            "secrets/",
            "/.venv",
        ):
            self.assertIn(pattern, gitignore)

        galaxy = _load_yaml(REPO_ROOT / "galaxy.yml")
        build_ignore = galaxy["build_ignore"]
        for pattern in (
            "build.log",
            "*.key",
            "*.pem",
            ".env",
            ".env.*",
            "*/.env",
            "*/.env.*",
            "secrets",
            "*/secrets",
            ".venv",
            "pyproject.toml",
            "uv.lock",
        ):
            self.assertIn(pattern, build_ignore)

        fake_paths = [
            "build.log",
            ".env",
            ".env.local",
            "root.key",
            "root.pem",
            "secrets/token.txt",
            "roles/pve/.env",
            "roles/pve/.env.prod",
            "roles/pve/secrets/nested.key",
            "roles/ssl/files/fake.key",
            "roles/ssl/files/fake.pem",
            "roles/proxmox/secrets/deep/token.txt",
        ]
        apt_keys = [
            "roles/repository/files/proxmox-release-bookworm.gpg",
            "roles/repository/files/proxmox-release-trixie.gpg",
            "roles/repository/files/proxmox-ve-release-6.x.asc",
            "roles/repository/files/proxmox-ve-release-7.x.asc",
        ]
        check = subprocess.run(
            ["git", "-C", str(REPO_ROOT), "check-ignore", "--no-index", "--stdin"],
            input="\n".join(fake_paths) + "\n",
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(check.returncode, 0, check.stderr)
        self.assertEqual(set(check.stdout.splitlines()), set(fake_paths))
        check_public = subprocess.run(
            ["git", "-C", str(REPO_ROOT), "check-ignore", "--no-index", "--stdin"],
            input="\n".join(apt_keys) + "\n",
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(check_public.returncode, 1, check_public.stdout)

        ansible_galaxy = Path(sys.executable).with_name("ansible-galaxy")
        if not ansible_galaxy.is_file():
            self.skipTest("ansible-galaxy is required for the real tarball build")
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            src = root / "src"
            shutil.copytree(
                REPO_ROOT,
                src,
                ignore=shutil.ignore_patterns(
                    ".git", ".ansible", ".venv", "__pycache__", "*.tar.gz"
                ),
            )
            for rel in fake_paths:
                target = src / rel
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_text("fake secret material\n", encoding="utf-8")
            (src / ".venv" / "bin").mkdir(parents=True)
            (src / ".venv" / "bin" / "python").write_text(
                "fake venv\n", encoding="utf-8"
            )
            out = root / "out"
            out.mkdir()
            home = root / "home"
            home.mkdir()
            build = subprocess.run(
                [
                    str(ansible_galaxy),
                    "collection",
                    "build",
                    "--force",
                    "--output-path",
                    str(out),
                ],
                cwd=src,
                env={**os.environ, "HOME": str(home)},
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(build.returncode, 0, build.stderr)
            tarballs = list(out.glob("thystips-proxmox-*.tar.gz"))
            self.assertEqual(len(tarballs), 1)
            with tarfile.open(tarballs[0], "r:gz") as tar:
                names = set(tar.getnames())
            for rel in fake_paths:
                self.assertNotIn(rel, names)
            for directory in ("secrets", "roles/pve/secrets", "roles/proxmox/secrets"):
                self.assertNotIn(directory, names)
            for rel in apt_keys + [
                "LICENSE",
                "LICENSE-MIT",
                "LICENSE-APACHE",
                "LICENSE_IMPORTS",
                "README.md",
            ] + [
                "roles/%s/meta/argument_specs.yml" % role for role in ROLES
            ]:
                self.assertIn(rel, names)
            for rel in ("pyproject.toml", "uv.lock", ".venv/bin/python"):
                self.assertNotIn(rel, names)

    def test_galaxy_publish_gated_by_reused_ci_and_lint_without_secrets(self):
        root = WORKFLOW_ROOTS["github"]
        galaxy_wf = _load_yaml(root / "galaxy.yml")
        self.assertEqual(galaxy_wf["on"], {"push": {"tags": ["v*"]}})
        self.assertEqual(galaxy_wf["permissions"], {"contents": "read"})

        jobs = galaxy_wf["jobs"]
        self.assertEqual(set(jobs), {"ci", "lint", "publish"})
        for name in ("ci", "lint"):
            target = "./%s/workflows/%s.yml" % (
                root.parent.name,
                name,
            )
            self.assertEqual(jobs[name], {"uses": target})
            reused = _load_yaml(root / Path(target).name)
            self.assertIn("workflow_call", reused["on"])
            self.assertEqual(reused["permissions"], {"contents": "read"})
            reused_text = (root / Path(target).name).read_text(encoding="utf-8")
            self.assertNotIn("GALAXY_API_KEY", reused_text)

        publish = jobs["publish"]
        self.assertEqual(publish["needs"], ["ci", "lint"])
        self.assertEqual(publish["environment"], "release")
        self.assertNotIn("if", publish)

    def test_galaxy_publish_verifies_tag_matches_galaxy_version(self):
        steps = _steps("galaxy.yml", "publish", WORKFLOW_ROOTS["github"])
        step_names = [step["name"] for step in steps]
        check_index = step_names.index("Verify tag matches galaxy.yml version")
        self.assertLess(check_index, step_names.index("Build the collection"))
        self.assertLess(check_index, step_names.index("Publish the collection to Galaxy"))

        run = steps[check_index]["run"]
        self.assertNotIn("${{", run)
        self.assertIn("GITHUB_REF_NAME", run)

        bin_dir = str(Path(sys.executable).parent)
        cases = [
            ("0.0.1-alpha.1", "v0.0.1-alpha.1", 0),
            ("0.0.1-alpha.1", "v0.0.1-alpha.2", 1),
            ("0.0.1-alpha.1", "0.0.1-alpha.1", 1),
            ("0.0.1-alpha.1", "v0.0.1", 1),
            ("0.0.1-alpha.1", "v2.0.0-alpha.1", 1),
            ("0.0.1-alpha.1", "feat/collection", 1),
            ("0.0.1-alpha.1", None, 1),
            ("0.0.1-rc.1", "v0.0.1-rc.1", 0),
            ("0.0.1-alpha.1", "v0.0.1-alpha.1$(touch pwned)", 1),
        ]
        for version, ref_name, expected_rc in cases:
            with self.subTest(version=version, ref_name=ref_name):
                with tempfile.TemporaryDirectory() as tmp:
                    root = Path(tmp)
                    (root / "galaxy.yml").write_text(
                        "namespace: thystips\nname: proxmox\nversion: %s\n" % version,
                        encoding="utf-8",
                    )
                    env = {
                        **os.environ,
                        "PATH": "%s:%s" % (bin_dir, os.environ["PATH"]),
                    }
                    env.pop("GITHUB_REF_NAME", None)
                    if ref_name is not None:
                        env["GITHUB_REF_NAME"] = ref_name
                    result = subprocess.run(
                        ["bash", "-c", run],
                        cwd=root,
                        env=env,
                        capture_output=True,
                        text=True,
                        check=False,
                    )
                    self.assertEqual(
                        result.returncode, expected_rc, result.stdout + result.stderr
                    )
                    self.assertFalse((root / "pwned").exists())
                    if expected_rc:
                        self.assertIn("Refusing to publish", result.stderr)

    def test_changelog_release_notes_and_plugin_cache_exclusions(self):
        galaxy = _load_yaml(REPO_ROOT / "galaxy.yml")
        self.assertEqual(galaxy["version"], "0.0.1-alpha.2")
        self.assertIn("changelogs/.plugin-cache.yaml", galaxy["build_ignore"])

        gitignore = (REPO_ROOT / ".gitignore").read_text(encoding="utf-8").splitlines()
        self.assertIn("changelogs/.plugin-cache.yaml", gitignore)
        check = subprocess.run(
            [
                "git",
                "-C",
                str(REPO_ROOT),
                "check-ignore",
                "--no-index",
                "changelogs/.plugin-cache.yaml",
            ],
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(check.returncode, 0, check.stderr)

        changelog = _load_yaml(REPO_ROOT / "changelogs" / "changelog.yaml")
        changes = changelog["releases"]["0.0.1-alpha.1"]["changes"]
        self.assertIsInstance(changes["release_summary"], str)
        self.assertTrue(changes["release_summary"].strip())
        self.assertTrue(changes["breaking_changes"])
        self.assertTrue(changes["security_fixes"])

        rst = (REPO_ROOT / "changelogs" / "CHANGELOG-v0.0.rst").read_text(
            encoding="utf-8"
        )
        for heading in (
            "Release Summary",
            "Breaking Changes / Porting Guide",
            "Security Fixes",
        ):
            self.assertIn(heading, rst)

        fragments_dir = REPO_ROOT / "changelogs" / "fragments"
        pending = [
            path
            for pattern in ("*.yml", "*.yaml")
            for path in fragments_dir.glob(pattern)
        ]
        for fragment in pending:
            with self.subTest(fragment=fragment.name):
                data = _load_yaml(fragment)
                self.assertIsInstance(data, dict)
                self.assertNotIn("release_summary", data)
                self.assertIsInstance(data.get("bugfixes"), list)
                self.assertTrue(data["bugfixes"])
                for item in data["bugfixes"]:
                    self.assertIsInstance(item, str)
                    self.assertTrue(item.strip())


if __name__ == "__main__":
    unittest.main()
