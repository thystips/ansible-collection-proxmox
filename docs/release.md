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
   uv run antsibull-changelog lint
   uv run antsibull-changelog release --version 0.0.1-alpha.1
   ```

   `uv run` uses the `antsibull-changelog` version pinned in `uv.lock`, the same
   one CI runs.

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

## 2. CI gates (GitHub Actions)

GitHub Actions is the active CI for
<https://github.com/thystips/ansible-collection-proxmox> (`main` branch).
`.github/workflows/ci.yml` runs the collection build (failing on Ansible
collection warnings), standalone syntax-check of all 9 roles, unit tests, and
`ansible-test sanity` on `plugins/modules/` and `plugins/module_utils/`.
`.github/workflows/lint.yml` runs `ansible-lint` (production profile) and
also lints the changelog with `antsibull-changelog lint` and
`antsibull-changelog lint-changelog-yaml changelogs/changelog.yaml`.
Both workflows install the locked tooling from `pyproject.toml`/`uv.lock` with
`uv sync --locked`.
Both run on pull requests and pushes to `main`, and both are reusable through
`workflow_call`.

`.forgejo/workflows/` is removed: Forgejo (`git.thystips.cloud`) is a pull
mirror without CI or publication.

`.github/workflows/galaxy.yml` triggers on `v*` tags, reuses `ci.yml` and
`lint.yml` as `workflow_call` jobs, and gates `publish` with
`needs: [ci, lint]` in the protected GitHub `release` environment.

## 3. Secret/tag protection and validation

- **Before pushing any `v*` tag**: store `GALAXY_API_KEY` in the protected
  GitHub `release` environment (Settings > Environments > release) and
  restrict `v*` tag creation to maintainers. The `publish` job writes the key
  to `~/.ansible/galaxy_token` (0600) through `env`; no secrets are passed to
  the reusable CI/lint jobs.
- **Publish gates**: `permissions: contents: read`, pinned actions and
  container digest, checkout of the event tag without forced `ref:`, and the
  strict tag/`galaxy.yml` version check before build and publish.
- **Merge validation**: the release card forbids any merge without separate,
  explicit ThysTips approval.
- **E2E tests**: heavy Molecule/Incus scenarios remain under ThysTips'
  responsibility and are not run during local preparation.
- **No automatic publication**: local preparation creates no commit, push, tag,
  or Galaxy publication.
