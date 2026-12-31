---
paths:
  - ".github/**"
---

# CI/CD Pipeline Reference

Read workflow files before making claims about what they do. Do not infer behavior from filenames.

## Verification After Pushing to Main

After any push to main, verify the pipeline completed and a release was created:

```bash
# Check latest workflow run status
gh run list --workflow=test.yml --limit 3

# Check that the release was started, and how it ended
gh run view <run-id> --json jobs --jq '.jobs[] | select(.name == "Start the Release") | {status, conclusion}'
gh run list --workflow=auto-publish.yml --limit 3

# Check latest releases match the work done
gh release list --limit 5

# Compare: latest release tag should reflect recent conventional commits
gh api repos/{owner}/{repo}/tags --jq '.[0:5] | .[].name'
```

If the release job was skipped or cancelled, investigate which prerequisite job failed. The release job requires ALL quality gate jobs to pass.

## Release Pipeline (push to main → PyPI)

```
push to main
  → .github/workflows/test.yml (all quality gates)
    → release job: starts auto-publish.yml for the tested commit
      → build: git-cliff picks the version, by the rules in cliff.toml
               release_note.py takes the note of each change from its pull request
               git-cliff writes the notes
               uv build
      → bundle: mcpb pack, in its own job, so that no npm package can change what goes to PyPI
      → publish: uv publish (PyPI)
      → release: creates the tag, and the GitHub release with the notes and the MCPB bundle
```

**Do not manually create git tags or GitHub releases.** The release job creates both.

See the version and the notes that the next release would get:

```bash
git fetch --tags
export GITHUB_REPOSITORY=bitflight-devops/mcp-json-yaml-toml
uv run git-cliff --bump --unreleased --context |
  uv run .github/scripts/release_note.py notes |
  uv run git-cliff --from-context -
```

`feat` starts a minor release. `fix`, `perf`, and `revert` start a patch release. A `!` after the type or scope, or a `BREAKING CHANGE:` line, starts a major release for any type. Other commits start no release and are not in the notes.

The notes give each change the `release-note` and `upgrade-steps` blocks of its pull request, as they are when `build` runs. When a pull request landed as several commits, the first of them in the notes gets the blocks. A commit without a pull request, or with a pull request without a `release-note` block, gets the body of the commit.

`build` stops before anything is published when GitHub does not answer, or when it is not certain where a block ends. The error names the pull request. Correct its body, and re-run the failed jobs of that run. Nothing checks an edit that is made after the merge.

The tag is the only place that holds the version. `hatch-vcs` reads it for the package, and `auto-publish.yml` writes it into `manifest.json` in the bundle. No commit bumps a file.

The tag is created after PyPI has the package. So the newest tag is the last version that people can install, and the notes list everything since then. When a publish fails before PyPI has a file, no tag exists, and the next release lists those changes too.

When `publish` uploaded a file and then it or `release` failed, re-run the failed jobs of that run. Until then PyPI has a version without a tag. A release that picks that version again fails in `build` and says so.

Publishing stays in `auto-publish.yml` because PyPI trusts that file by name and does not accept a reusable workflow as a trusted publisher.

## Release Notes — `.github/workflows/pull-request.yml`

Triggers: a pull request to main that is opened or reopened, gets a commit, or has its title or body edited.

| Title                                              | `release-note` | `upgrade-steps` |
| -------------------------------------------------- | -------------- | --------------- |
| `feat`, `fix`, `perf`, or `revert`                 | Required       | Must be empty   |
| Any type with `!`                                  | Required       | Required        |
| No `!`, but a commit has a breaking change         | Refused        | Refused         |
| Any other type                                     | Must be empty  | Must be empty   |
| No type, such as `Merge …` or `fixup! …`           | Refused        | Refused         |
| In the release only when its type is in lower case | Refused        | Refused         |

`cliff.toml` decides which titles are in the release, and `release_note.py` asks git-cliff.

A squash commit can take its title from the only commit of a pull request, and the check does not see that title. Give the squash commit the title of the pull request.

## Quality Gates — `.github/workflows/test.yml`

Jobs run on push to main and pull requests to main, unless the table names one of them.

| Job                 | What it checks                                                               |
| ------------------- | ---------------------------------------------------------------------------- |
| `format`            | `ruff format --check`                                                        |
| `lint`              | `ruff check`, and no new private Python names                                |
| `typecheck`         | `ty check packages/`                                                         |
| `lint-extra`        | markdownlint, prettier, shellcheck, shfmt                                    |
| `validate-manifest` | `mcpb validate manifest.json`                                                |
| `test`              | On Linux: all tests on Python 3.11, then end-to-end tests (`-m e2e`) on 3.15 |
| `platform`          | On macOS and Windows: end-to-end tests on Python 3.15 (main push only)       |
| `coverage-summary`  | PR comment with coverage % (PR only)                                         |
| `release`           | Starts `auto-publish.yml` (main push only, after all above pass)             |

The test jobs install and run the newest dependencies, so their token can only read. Only `coverage-summary` and `release` get write permissions.

In both jobs the end-to-end tests start the server that `uv tool install` installed from the wheel, so they test what users get. `MCP_SERVER_DIR` names the directory that holds it. Without that variable, as in the full test run or on your machine, the tests start the server of the checkout.

A pull request skips `platform`, and GitHub reports a skipped job as a success. On main, `release` needs `platform`, and GitHub skips a job unless every job it needs succeeded. So a failed or cancelled `platform` blocks the release.

## Publishing — `.github/workflows/auto-publish.yml`

Triggers: `workflow_dispatch` only, with the commit to release. The release job of `test.yml` starts it. Each job has only the permission that it needs: `build` and `bundle` read the code, `build` also reads pull requests, `publish` gets the PyPI identity, and `release` writes to the repository.

## Dependency Updates — `.github/workflows/yq-update.yml`

Triggers: weekly cron (Monday 9:00 UTC), manual dispatch.

Updates the pinned yq version and opens a pull request. See `yq-wrapper.md`.
