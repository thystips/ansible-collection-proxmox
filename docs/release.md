# Release Preparation and Publication

This document describes how to prepare a `thystips.proxmox` release locally
(e.g. `0.0.1-alpha.1`). It does not authorize merging, tagging, or publishing.

## 1. Changelog (`antsibull-changelog`)

1. Check that `galaxy.yml` already has the target version
   (`version: 0.0.1-alpha.1`). Do not bump `galaxy.yml` in the preparation PR
   if the version is already correct.
2. Add a single fragment `changelogs/fragments/<version>.yml` with
   `release_summary` as a reStructuredText **string** (`|`), not a list:

   ```yaml
   ---
   release_summary: |
     First alpha release of ``thystips.proxmox`` 0.0.1. ...
   ```

   Official documentation:
   <https://docs.ansible.com/projects/antsibull-changelog/changelogs/#changelog-fragment-categories>.
3. Lint the fragments, then compile the changelog:

   ```sh
   antsibull-changelog lint
   antsibull-changelog release --version 0.0.1-alpha.1
   ```

4. With `keep_fragments: false`, fragments are deleted and
   `changelogs/changelog.yaml` is updated. Verify that the `breaking_changes`
   and `security_fixes` sections appear in the release notes.
5. `changelogs/.plugin-cache.yaml` is a local cache ignored by Git
   (`.gitignore`) and excluded from the Galaxy tarball (`build_ignore`). Never
   commit it.
6. `changelogs/` is excluded from `ansible-lint` (`.ansible-lint.yml`) because
   `antsibull-changelog` enforces its own YAML format.

`antsibull-changelog` 0.38.0 behavior:

- `changelog_filename` and `changelog_filename_depth` in
  `changelogs/config.yaml` are legacy keys ignored by 0.38.0. The generated
  file is `changelogs/CHANGELOG-v0.0.rst` (default template `CHANGELOG-v%s.rst`).
- If `0.0.1-alpha.1` already exists in `changelogs/changelog.yaml`, running
  without `--update-existing` prints
  `WARNING release 0.0.1-alpha.1 already exists` (exit code 0) and ignores new
  fragments.
- With `--update-existing`:
  - The command prints `WARNING Found no release_summary section in the
    changelog for this release` if no new fragment sets `release_summary`, even
    when the existing compiled `release_summary` is kept.
  - `--date` defaults to the current date and writes
    `release_date: 'YYYY-MM-DD'` to `changelog.yaml`. Remove that line after
    compiling to avoid recording an artificial date. To regenerate only the RST
    without touching YAML or adding a date, run
    `antsibull-changelog generate 0.0.1-alpha.1`.
  - Without `release_date`, `antsibull-changelog lint-changelog-yaml` reports
    `release_date is expected to be <class 'str'>, but got None`. Set the real
    date at release time with `--update-existing --date YYYY-MM-DD`; do not
    suppress the warning.

## 2. Current CI gates and version check (Forgejo)

CI currently runs on Forgejo (`git.thystips.cloud`, v16.0.6, using
`forgejo/runner/v12` `v12.13.2`). The `.github/workflows/` equivalents now exist
but are not active or verified before the GitHub migration. Forgejo has no
`GALAXY_API_KEY`, so Galaxy publishing is not configured there; the publish
target is the protected GitHub `release` environment.

`.forgejo/workflows/galaxy.yml` triggers on `push` of tag `v*` and publishes
only after the gates in the same workflow succeed:

- `ci` calls `./.forgejo/workflows/ci.yml` via `on.workflow_call`: collection
  build without `[WARNING]:`, standalone syntax-check of all 9 roles, unit
  tests, and `ansible-test sanity`.
- `lint` calls `./.forgejo/workflows/lint.yml` via `on.workflow_call`
  (`ansible-lint` production profile).
- `publish` declares `needs: [ci, lint]` and `environment: release`, with no
  bypass `if:`.
- No `secrets:` are passed to `ci` or `lint`, so reusable workflows receive no
  repository secrets. Each workflow sets `permissions: contents: read`.
- `actions/checkout` steps omit `ref:`, so tag pushes check out the event
  tag/SHA.
- Before build/publish, a Python step strictly compares
  `os.environ["GITHUB_REF_NAME"]` to `"v" + galaxy.yml["version"]` and fails on
  mismatch. No `${{ }}` expression interpolates the ref into `run:`.

Forgejo v16.0 references:

- `on.workflow_call`:
  <https://forgejo.org/docs/v16.0/user/actions/reference/#onworkflow_call>
- `jobs.<job_id>.uses` (local `./.forgejo/workflows/...` path):
  <https://forgejo.org/docs/v16.0/user/actions/reference/#jobsjob_iduses>
- `jobs.<job_id>.needs`:
  <https://forgejo.org/docs/v16.0/user/actions/reference/#jobsjob_idneeds>
- `jobs.<job_id>.secrets` (no inheritance without `secrets:`):
  <https://forgejo.org/docs/v16.0/user/actions/reference/#jobsjob_idsecrets>
- End-to-end example (local `uses` job with `needs`, no secrets passed without
  `secrets:`):
  <https://code.forgejo.org/forgejo/end-to-end/src/branch/main/actions/example-workflow-call-expansion>

Verified in the `v16.0.6` source: `services/actions/reusable_workflows.go`
reads local reusable workflows from the exact event commit
(`gitRepo.GetCommit(commitSHA)`), and `services/actions/secret.go`
(`getSecretsOfInnerWorkflowCall`) passes secrets only via `secrets: inherit` or
an explicit `secrets:` mapping.

## 3. Secret/tag protection, migration, and validation

- **Current secret and tag protection (Forgejo)**: a repository administrator
  must scope `GALAXY_API_KEY` to the `release` environment in Forgejo
  (Settings > Actions > Secrets; card `e75f7381-6787-4932-9817-7fb20b59ae04`)
  and protect `v*` tags. The workflow writes the key to
  `~/.ansible/galaxy_token` (`0700`/`0600`), never on argv.
- **Forgejo environment limitation**: Forgejo v16.0/v17 documents
  `workflow_call`, `uses`, `needs`, and `secrets`, but not
  `jobs.<job_id>.environment` (also absent from the `forgejo/runner/v12`
  `v12.13.2` `Job` model). `environment: release` records the expected contract
  in YAML but does not by itself enforce instance-side protection; protected
  `v*` tags and secret restrictions must be configured in Forgejo (card
  `e75f7381-6787-4932-9817-7fb20b59ae04`).
- **Future GitHub migration**: the target repository is
  <https://github.com/thystips/ansible-collection-proxmox> (`main` branch).
  Migration has not happened yet; `.github/workflows/` contains the ported
  workflows but they are not active or verified. Their gates are:
  - `.github/workflows/galaxy.yml` keeps `ci` and `lint` as reusable
    `workflow_call` jobs and gates `publish` by `needs: [ci, lint]` on `v*`
    tags.
  - Store `GALAXY_API_KEY` in a protected GitHub `release` environment and
    restrict `v*` tag creation to maintainers.
  - Keep `permissions: contents: read`, pinned actions, no secrets passed to
    reusable CI/lint jobs, checkout of the event tag without forced `ref:`, and
    the strict tag/`galaxy.yml` version check.
- **Merge validation**: the release card forbids any merge without separate,
  explicit ThysTips approval.
- **E2E tests**: heavy Molecule/Incus scenarios remain under ThysTips'
  responsibility and are not run during local preparation.
- **No automatic publication**: local preparation creates no commit, push, tag,
  or Galaxy publication.
