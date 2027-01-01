# Check data files in CI

The command `mcp-json-yaml-toml check` works as one step of a CI job. It finds what got past the [check before a commit](commit-hook.md), for example because someone has no hook in their clone.

If your CI already runs all hooks with `prek run --all-files` or `pre-commit run --all-files`, set up the [hook](commit-hook.md) instead. It then runs in CI too.

Each job below checks every data file that Git tracks. The job fails if one of the files has a [result that stops a commit](commit-hook.md#what-stops-a-commit). It reports old errors too, so correct those first, or [turn the check off](commit-hook.md#turn-the-check-off-for-a-file) for the files that are not meant to pass.

## GitHub Actions

Create `.github/workflows/data-files.yml`:

```yaml
name: Data files

on:
  pull_request:
  push:
    branches: [main]

permissions:
  contents: read

jobs:
  check:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v7
      - uses: astral-sh/setup-uv@v10.4.2
      - shell: bash
        run: |
          git ls-files -z -- ':(icase)*.json' ':(icase)*.jsonc' ':(icase)*.jsonl' ':(icase)*.ndjson' ':(icase)*.yaml' ':(icase)*.yml' ':(icase)*.toml' |
            xargs -0 uvx mcp-json-yaml-toml@latest check --
```

If your default branch has another name, replace `main`. Keep `shell: bash`: with it, the step also fails if `git ls-files` fails.

## GitLab CI/CD

Add this job to `.gitlab-ci.yml`:

```yaml
check-data-files:
  image: python:3.13
  rules:
    - if: $CI_PIPELINE_SOURCE == "merge_request_event"
    - if: $CI_COMMIT_BRANCH == $CI_DEFAULT_BRANCH
  script:
    - set -o pipefail
    - pip install mcp-json-yaml-toml
    - >-
      git ls-files -z -- ':(icase)*.json' ':(icase)*.jsonc' ':(icase)*.jsonl' ':(icase)*.ndjson' ':(icase)*.yaml' ':(icase)*.yml' ':(icase)*.toml'
      | xargs -0 mcp-json-yaml-toml check --
```

The image needs Git. `python:3.13` has it, and `python:3.13-slim` does not. With `set -o pipefail`, the job also fails if `git ls-files` fails.

## Any other CI

Run the same command where Git, Python 3.11 or newer, and the package are there. The job can also check only the files that a change touches. Give their names to `mcp-json-yaml-toml check --`.

The command downloads [yq](environment-variables.md) and the schemas that it needs. If a schema cannot be downloaded, the job says so and does not fail.

A new release can find more errors than the one before it. To choose yourself when that happens, name a version, such as `mcp-json-yaml-toml@3.3.0` for `uvx` or `mcp-json-yaml-toml==3.3.0` for `pip`.

### Schemas in private repositories

If the project uses [schemas in other repositories](schema-choice.md#schemas-in-other-repositories), Git needs a login for them in the job. Without one, the job reports the files as `not checked`, and does not fail.

One way is a token that can read these repositories, saved as a secret of the CI. This step for GitHub Actions gives it to Git, before the step that checks the files:

```yaml
- env:
    SCHEMAS_TOKEN: ${{ secrets.SCHEMAS_TOKEN }}
  run: git config --global url."https://x-access-token:${SCHEMAS_TOKEN}@github.com/".insteadOf "https://github.com/"
```

To stop the job when the login is missing or has expired, ask for one of the repositories in the next step:

```yaml
- working-directory: ${{ runner.temp }}
  run: git ls-remote --exit-code https://github.com/team/product.git
```

It has to run outside the checkout, where `actions/checkout` keeps the login of the job, which Git would send in place of yours.

GitHub gives no secrets to a job for a pull request from a fork, so this step fails there too.

The login was tried with a Git server that asks for one, but not yet in a job on GitHub ([#282](https://github.com/bitflight-devops/mcp-json-yaml-toml/issues/282)).
