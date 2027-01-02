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
      → build: next_version.py picks the version, by the rules in cliff.toml
               write_notes.py writes the notes from the commits, with git-cliff
               uv build, for the wheel that runs everywhere but has no jyt-core
      → wheels: a wheel with jyt-core for each system that has one
      → keep: pushes the jyt-core of each wheel to refs/jyt-core/<commit>/<system>, for the commit hook
      → hook: builds the commit hook of this commit as prek and pre-commit do, and checks a file with it
      → bundle: scripts/pack_bundle.sh, in its own job, so that no npm package can change what goes to PyPI
      → publish: compares the names of all wheels with a list, then uv publish (PyPI)
      → release: creates the tag, and the GitHub release with the notes and the MCPB bundle
```

**Do not manually create git tags or GitHub releases.** The release job creates both.

See the version and the notes that the next release would get:

```bash
git fetch --tags
uv run .github/scripts/write_notes.py "$(uv run .github/scripts/next_version.py)"
```

`feat` starts a minor release. `fix`, `perf`, and `revert` start a patch release. A `!` after the type or scope, or a `BREAKING CHANGE:` line, puts the change under "Breaking Changes" in the notes and starts a minor release, for any type. The maintainer wants no major release for now, so `.github/scripts/next_version.py` turns the major version that git-cliff picks into the next minor one. Other commits start no release and are not in the notes.

The notes give each change the `## Why` section of its commit. The section ends at the next line that starts with `##`, and hidden comments that start a line are left out. The squash commit gets its body from the pull request, so an edit of the pull request after the merge does not reach the notes. Some squash commits have no body all the same, such as those of #350 and #357, and the cause is not known. For those, `.github/scripts/write_notes.py` asks GitHub for the description of the pull request. A commit without the section gets its whole body. The notes also print the `BREAKING CHANGE:` text of a commit, which runs to its next footer or its end. When GitHub joins the messages of several commits, that includes the messages after it.

The tag is the only place that holds the version. `hatch-vcs` reads it for the package, and `scripts/pack_bundle.sh` writes it into the bundle. No commit bumps a file.

The bundle has no code of the server. The app that installs it gets the package of the same version from PyPI, with the `jyt-core` for its system.

The tag is created after PyPI has the package. So the newest tag is the last version that people can install, and the notes list everything since then. When a publish fails before PyPI has a file, no tag exists, and the next release lists those changes too.

prek and pre-commit build the commit hook from the source of a release, which has no `jyt-core`, and so do `uv` and `pip` if somebody gives them the Git address of this repository. `hatch_build.py` gets it with Git from the refs that `keep` pushed. Never delete a ref in `refs/jyt-core`. Without it, a new install of the hook of that release stops every commit that has a data file. A normal clone does not get these refs. `git ls-remote origin 'refs/jyt-core/*'` lists them.

`keep` and `hook` run before `publish`. So a hook that cannot check a file stops the release with nothing on PyPI and without a tag. If they ran after it, PyPI would have a version without a tag, and each later release that picks this version would stop in `build`. Correct the cause in a new commit, or re-run the failed jobs if the cause was outside this repository. The refs of a commit that gets no release do no harm, and another run for the same commit replaces them. In that run, they are there before `build` starts. So `build` sets [`HATCH_BUILD_NO_HOOKS`](https://hatch.pypa.io/latest/config/build/#environment-variables), with which Hatch leaves out `hatch_build.py`.

`hook` builds with the newest packages from PyPI, so it has no permission. `keep` can write to this repository, so it runs nothing from a package.

When `publish` uploaded a file and then it or `release` failed, re-run the failed jobs of that run. Until then PyPI has a version without a tag. A release that picks that version again fails in `build` and says so.

A release has no source package. Without Blood, it would give a wheel without `jyt-core` on a system that has one.

`publish` uploads nothing unless it has one wheel of this version for each system, and the one without `jyt-core`. So a job that builds for the wrong system, or the wrong version, stops the release with nothing on PyPI. Correct the cause in a new commit, because a re-run of `publish` gets the same wheels. For a new system, add a job to `wheels` and the name of its wheel to the list in `publish`.

`publish` uploads the wheel without `jyt-core` last, in a call of its own, because `uv publish` sorts the files that it gets. While a system has no wheel of the new version, `pip` and `uv` install the version before. With the wheel that runs everywhere, they would install the new version without `jyt-core`, and it could neither show nor check a file.

`wheels` uses no cache, because a job that runs the newest dependencies could have written to it.

Publishing stays in `auto-publish.yml` because PyPI trusts that file by name and does not accept a reusable workflow as a trusted publisher.

## Release Notes — `.github/workflows/pull-request.yml`

Triggers: a pull request to any branch that is opened or reopened, gets a commit, or has its title or body edited.

The check fails when `cliff.toml` puts the title in the release and the `## Why` section is missing or empty. It also refuses a title that git-cliff would leave out by mistake: one without a type, such as `fixup! …`, or with a type that is not in lower case. And it refuses a line in the body that starts with `BREAKING CHANGE:`, because the title says with `!` that a change breaks something. The same goes for a body that git-cliff cannot read, such as one that ends in `Closes:` without a value, and for a `## Why` section that the notes would cut short, such as one with a line in a code block that starts with `##`.

The repository allows only squash merges, and the squash commit gets the title and the body of the pull request. So the check reads those two, and not the commits. Do not change them in the merge dialog, because nothing checks that.

## Compared Projects — `.github/workflows/pull-request.yml`

For a title with the type `feat`, the same job fails when the section `## Compared with` has no Markdown link with a full commit ID to another repository, or when a server answers that such a page does not exist. It cannot tell whether the project solves the hard part. The audit in `docs/agents/audit-description.md` does that.

## Quality Gates — `.github/workflows/test.yml`

Jobs run on push to main and on every pull request, also one that is stacked on another branch, unless the table names one of them.

| Job                | What it checks                                                                                                                    |
| ------------------ | --------------------------------------------------------------------------------------------------------------------------------- |
| `format`           | `ruff format --check`                                                                                                             |
| `lint`             | `ruff check`, and no new private Python names                                                                                     |
| `typecheck`        | `ty check packages/`, and for Windows and macOS `systems/`, `openssl.py`, and `certificates.py`                                   |
| `lint-extra`       | markdownlint, oxfmt, shellcheck, shfmt, and the syntax of JSON and YAML                                                           |
| `bundle`           | The server starts from the MCPB bundle, with the package of this commit                                                           |
| `blood`            | On Linux (x86_64 and ARM), macOS, and Windows: Blood tests, a wheel with `jyt-core`, `test_outline.py`, and `test_e2e_package.py` |
| `intel-mac`        | On an Intel Mac: end-to-end tests of the wheel that `intel-mac-wheel` built on another Mac                                        |
| `test`             | On Linux: all tests on Python 3.11, then end-to-end tests (`-m e2e`) on 3.15                                                      |
| `platform`         | On macOS and Windows: end-to-end tests on Python 3.15 (main push only)                                                            |
| `coverage-summary` | PR comment with coverage % (PR only)                                                                                              |
| `release`          | Starts `auto-publish.yml` (main push only, after all above pass)                                                                  |

The test jobs install and run the newest dependencies, so their token can only read. Only `coverage-summary` and `release` get write permissions.

In `intel-mac`, `test`, and `platform`, the end-to-end tests start the server that `uv tool install` installed from the wheel, so they test what users get. `MCP_SERVER_DIR` names the directory that holds it. Without that variable, as in the full test run or on your machine, the tests start the server of the checkout.

The action `.github/actions/build-wheel` installs Blood, runs the Blood tests, builds `jyt-core`, and runs it from the finished wheel. `blood`, `intel-mac-wheel`, `test`, `platform`, and the release use it, so a release builds each wheel in the way that the tests did. Its steps fail when Blood's download host is down, and GitHub cancels a macOS job that gets no runner in 15 minutes. If that stops `wheels`, nothing is on PyPI yet. Re-run the failed jobs of that run.

Blood has no compiler that runs on an Intel Mac, so a Mac with Apple silicon builds that wheel, with the target `x86_64-apple-darwin`.

A pull request skips `platform`, so a fault of the server on macOS or Windows can first show on main. `blood` runs only the tests of `jyt-core` and of the build of the commit hook there. GitHub also reports a skipped job as a success. On main, `release` needs `platform`, and GitHub skips a job unless every job it needs succeeded. So a failed or cancelled `platform` blocks the release.

The tests of `platform` are in `.github/workflows/platform.yml`, which also has a manual start: `gh workflow run platform.yml --ref <branch>`. The branch must contain that file. Such a run tests the last commit of the branch, without what is new on main, and starts no release.

## Publishing — `.github/workflows/auto-publish.yml`

Triggers: `workflow_dispatch` only, with the commit to release. The release job of `test.yml` starts it. Each job has only the permission that it needs: `build`, `wheels`, and `bundle` read the code, `keep` and `release` write to the repository, `hook` has none, and `publish` gets the PyPI identity.
