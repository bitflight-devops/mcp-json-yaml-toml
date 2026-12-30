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

# Check if the release job ran (not skipped/cancelled)
gh run view <run-id> --json jobs --jq '.jobs[] | select(.name == "Tag and Release") | {status, conclusion}'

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
    → release job: tags via mathieudutour/github-tag-action
      → writes the generated list of changes to release-notes.md
      → .github/scripts/release_notes.py adds each pull request's "## Why" section
      → creates GitHub release via ncipollo/release-action (bodyFile: release-notes.md)
      → starts .github/workflows/auto-publish.yml on the new tag
          → uv build → uv publish (PyPI)
          → mcpb pack → upload MCPB bundle to release
```

**Do not manually create git tags or GitHub releases.** The pipeline handles both automatically from conventional commit prefixes (`feat:`, `fix:`, etc.). `default_bump: false` means no tag is created without a conventional prefix. A `!` after the type or scope (`feat!:`) creates a major release.

Release notes hold the generated list of changes and, under it, the `## Why` section of
each pull request in the release, read from the GitHub API by
`.github/scripts/release_notes.py`. A pull request whose body has no such section keeps
only its line in the list. That step is `continue-on-error`, so a release still goes out
with the list alone when the reasons cannot be read. A pull request body never reaches a
shell or a `${{ }}` expression: it travels from the API to `release-notes.md`, which
`ncipollo/release-action` reads with `bodyFile`.

The release job uses the built-in `GITHUB_TOKEN`. GitHub starts no workflow for a release created with that token, so the job starts `auto-publish.yml` itself with `gh workflow run`. Publishing stays in `auto-publish.yml` because PyPI does not accept a reusable workflow as a trusted publisher.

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
| `release`           | Tag + GitHub release (main push only, after all above pass)                  |

The test jobs install and run the newest dependencies, so their token can only read. Only `coverage-summary` and `release` get write permissions.

In both jobs the end-to-end tests start the server that `uv tool install` installed from the wheel, so they test what users get. `MCP_SERVER_DIR` names the directory that holds it. Without that variable, as in the full test run or on your machine, the tests start the server of the checkout.

A pull request skips `platform`, and GitHub reports a skipped job as a success. On main, `release` needs `platform`, and GitHub skips a job unless every job it needs succeeded. So a failed or cancelled `platform` blocks the release.

## Publishing — `.github/workflows/auto-publish.yml`

Triggers: `workflow_dispatch` only, started by the release job. It publishes only when run on a `v*` tag, so creating a GitHub release by hand does not publish.

1. Checkout at the tag the workflow runs on
2. `uv build`
3. `uv publish` to PyPI
4. `mcpb pack` to create MCPB bundle
5. Upload MCPB bundle to GitHub release

## Dependency Updates — `.github/workflows/yq-update.yml`

Triggers: weekly cron (Monday 9:00 UTC), manual dispatch.

Updates the pinned yq version and opens a pull request. See `yq-wrapper.md`.
