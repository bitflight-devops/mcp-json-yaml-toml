---
name: setup-jyt
description: Set up the checks of this project's data files, option by option. Run it once per project.
disable-model-invocation: true
---

# Set up the checks of data files

The user opts in to each part. Data files are all `.json`, `.jsonc`, `.jsonl`, `.ndjson`, `.yaml`, `.yml` and `.toml` files: content, records, test data and settings alike.

## 1. Explore

- In the project's top folder, check every data file that git tracks with one command. It lists the files with a problem, and counts those without a schema. More than about 1,500 files give several counts:

  ```bash
  git ls-files -z -- ':(icase)*.json' ':(icase)*.jsonc' ':(icase)*.jsonl' ':(icase)*.ndjson' ':(icase)*.yaml' ':(icase)*.yml' ':(icase)*.toml' | xargs -0 uvx mcp-json-yaml-toml@latest check --
  ```

- Read each file that cannot be parsed. It is broken by mistake, broken on purpose as test data, or a template that another tool fills in, such as a Helm chart.
- Look for schema associations at `.schemas/catalog.json` and `.schemas/config.json`, for a commit hook (`.pre-commit-config.yaml`, `prek.toml`, `.husky/`, or another runner), and for the CI of the project.

## 2. Ask, then write

Tell the user what you found in a few lines. Then take these parts in order. Ask one question with your recommendation, wait for the answer, and write what the user chose before you ask the next one. Skip a part that is already set up or has nothing to decide.

1. **Schemas.** A file is only checked against a schema if it has one. Ask: "Should we explore your schemas now, and add or update the schema associations?" On a yes, follow the playbook `setup-schemas`, then come back here.

2. **Files to leave out.** Ask which of the templates and files broken on purpose the automatic checks should skip. Say that the checks then miss real mistakes in them too. Each pattern gets a line in the `.gitattributes` of the project's top folder, such as `chart/templates/** -check-data`. A folder needs the `**`, and a pattern with a space needs double quotes around it.

3. **Commit check.** It stops a commit with a broken file or an error against an explicit schema, whoever made the change. Ask whether to add it to the runner of the project, or to which runner if there is none. Say which files would stop a commit that includes them, because it also reports old errors. For prek and pre-commit, add this to `.pre-commit-config.yaml`, or the same entry to `prek.toml`, with the number of the [newest release](https://github.com/bitflight-devops/mcp-json-yaml-toml/releases/latest), without the `v`, as `<version>`:

   ```yaml
   repos:
     - repo: local
       hooks:
         - id: check-data
           name: Check JSON, YAML and TOML files
           entry: mcp-json-yaml-toml check --
           language: python
           additional_dependencies: ["mcp-json-yaml-toml==<version>"]
           files: (?i)\.(json[cl]?|ndjson|ya?ml|toml)$
           require_serial: true
           verbose: true
   ```

   An entry that names this repository under `repo` checks nothing, because the program that checks the files is only in the package on PyPI. Replace it.

   Then run `prek install` or `pre-commit install`. Each person does that once in their clone. For husky, and for pre-commit on Python 3.10, follow [the page about the commit check](https://github.com/bitflight-devops/mcp-json-yaml-toml/blob/main/docs/commit-hook.md).

4. **CI check.** It finds what got past the commit check, for example because someone has no hook in their clone. Ask whether to add the job. It checks all files, so it fails until those old errors are gone. For GitHub Actions and GitLab CI/CD, take the job from [the page about CI](https://github.com/bitflight-devops/mcp-json-yaml-toml/blob/main/docs/ci-check.md). If the CI already runs all hooks with prek or pre-commit, the commit check covers it.

5. **Edit check.** It tells the agent what its edit tool broke, right after the edit. It comes only with the plugin for Claude Code, Codex, OMP, and Pi, which the user installs once for each machine. In Claude Code, it is there if the names of the server's tools start with `mcp__plugin_json-yaml-toml`. If it is missing, open [the page about clients](https://github.com/bitflight-devops/mcp-json-yaml-toml/blob/main/docs/clients.md), and show the user the commands for the client that you run in.

## 3. Check

Run the command from step 1 again, or the commit check on all files if you added it. You are done when each problem that it lists is one the user knows about.

Tell the user what you wrote and where, which parts they left out, which errors are left, and to commit the changes.
