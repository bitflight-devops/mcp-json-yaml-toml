# How other tools check data files

Many tools check JSON, YAML, and TOML files against a schema. They disagree on which schema applies, on what a value means, and on which error to name. This page explains how they work, where they disagree, and what we took from that.

We ran the tools marked "run" and read the source or docs of the others in December 2026. Each version is the one that we used.

## What already checks the files that agents edit

An agent that edits a file with its own tools gets no feedback unless something looks at the file afterwards. These programs do.

| Tool                                                                                                                                        | How the agent hears about an error                  | How we know |
| ------------------------------------------------------------------------------------------------------------------------------------------- | --------------------------------------------------- | ----------- |
| yaml-language-server 2.0.0, through a [Claude Code plugin](https://github.com/boostvolt/claude-code-lsps/tree/351b4e0/yaml-language-server) | The editor protocol sends diagnostics after an edit | run         |
| [v8r](https://github.com/chris48s/v8r) 6.1.0                                                                                                | A command. It picks the schema by file name         | run         |
| [check-jsonschema](https://github.com/python-jsonschema/check-jsonschema/tree/3f03cf6) 0.40.0                                               | A command. The user names the schema                | run         |
| [Serena](https://github.com/oraios/serena/tree/8fbaa08) (commit 8fbaa08)                                                                    | Its own edit tools return diagnostics               | source      |
| [cli-lsp-client](https://github.com/jgoz/cli-lsp-client/tree/bd5f6f9) (commit bd5f6f9)                                                      | A hook around YAML and JSON language servers        | source      |
| [json-explorer-mcp](https://www.npmjs.com/package/json-explorer-mcp) 1.1.0                                                                  | An MCP server that outlines and validates JSON      | run         |

Agents also bring checks of their own. Aider lints every file that it edits, and accepts any command for it. [OpenCode](https://github.com/anomalyco/opencode/tree/8027bc3) (commit 8027bc3) documents a YAML server that is off by default. We read both and ran neither. The version of Aider was not recorded, so treat that claim as unverified.

### Does this server earn its place?

Yes, but not everywhere. We put errors into a workflow, `pyproject.toml`, `package.json`, and `tsconfig.json`. In a Claude Code 2.1.358 terminal, 27 lines of settings for three language servers caught them. For a wrong value in a workflow, the YAML plugin's message had 180 characters and named the expected type. The message of this server's 2.1.2 release had 545 characters and did not name the cause.

The server did two things that the language servers did not:

- **It works where language servers do not start.** [Claude Code's docs](https://code.claude.com/docs/en/plugins/code-intelligence.md) say that cloud sessions do not start them, and our run in remote mode gave nothing.
- **It names the candidates for an ambiguous file.** yaml-language-server mixed three schemas and demanded a key from the wrong one.

Neither the language servers nor the check after each edit sees a file that a shell command changed. In the test, the check found such a file if the command named it. We removed that, because the server had to guess the names from the text of the command. The [check before a commit](../commit-hook.md) covers these files now.

The test used a stand-in for the model's API. It shows which text reaches the agent. It does not show whether the agent acts on it.

## How tools choose a schema

yaml-language-server looks first for a schema that the file names, and then at the user's settings. Last, it compares the file's name with the [SchemaStore](https://www.schemastore.org) catalog. Other tools leave out some of these steps. They also differ when the catalog has more than one match, or when a schema is missing.

| Tool                                                                                                                                                                 | Reads a schema named in the file                  | Several schemas match equally                     | A schema cannot be found   |
| -------------------------------------------------------------------------------------------------------------------------------------------------------------------- | ------------------------------------------------- | ------------------------------------------------- | -------------------------- |
| [yaml-language-server](https://github.com/redhat-developer/yaml-language-server/blob/adef1b0/src/languageservice/services/yamlSchemaService.ts) 2.0.0                | yes, first of all sources                         | applies all of them                               | not recorded               |
| [vscode-json-languageservice](https://github.com/microsoft/vscode-json-languageservice/blob/51f7edb/src/services/jsonSchemaService.ts) (commit 51f7edb, source only) | not recorded                                      | joins them with `allOf`                           | not recorded               |
| [v8r](https://github.com/chris48s/v8r/blob/3dc7fe7/src/catalogs.js) 6.1.0                                                                                            | no                                                | refuses, also when one entry has several versions | not recorded               |
| [Taplo](https://github.com/tamasfe/taplo/blob/08f343b/crates/taplo-common/src/schema/associations.rs) 0.9.0                                                          | not recorded                                      | one wins silently                                 | the run fails              |
| [Tombi](https://github.com/tombi-toml/tombi/blob/5229de0/docs/src/routes/docs/json-schema.mdx) 1.12.11                                                               | not recorded                                      | not recorded                                      | a warning, and exit code 0 |
| [check-jsonschema](https://github.com/python-jsonschema/check-jsonschema/blob/3f03cf6/src/check_jsonschema/catalog.py) 0.40.0                                        | no discovery, the user names it                   | does not apply                                    | not recorded               |
| [kubeconform](https://github.com/yannh/kubeconform/blob/0563200/pkg/validator/validator.go) (commit 0563200)                                                         | picks by `kind` and `apiVersion` in each document | does not apply                                    | not recorded               |

### Where they disagree

- **Equal matches.** A Bukkit `plugin.yml` got errors from the BungeeCord and PocketMine schemas in yaml-language-server, because all three claim that name. We refuse to choose, and list the candidates. No tool that we read does better.
- **Name patterns.** Catalog entries match file names with patterns such as `**/*.yml`. We compared our matcher at commit `daaf5a7` with `minimatch`, the library that v8r uses. The test had 99 public repositories with 155,621 data files. Our matcher skipped 255 GitHub issue forms, and it chose a schema for 671 files where `minimatch` finds none. We chose the rule that already matches the project's own map. In a prototype, it agreed with `minimatch` on 3,274 of 3,275 patterns.
- **Versions.** A catalog entry's main address is the [latest version](https://github.com/SchemaStore/schemastore/blob/master/CONTRIBUTING.md), and 129 entries with file patterns list several. A correct file for an older version looks wrong. A `skaffold/v2beta29` file failed against version 3 and passed its own.
- **Turning the check off.** The yaml-language-server [README](https://github.com/redhat-developer/yaml-language-server/blob/main/README.md) and source on its main branch accept `# yaml-language-server: $schema=none` and `# $schema: none`, in any letter case. The file then has no schema, and the later sources are not asked.
- **A silent pass.** Tombi ends with success when the schema is missing. Our rule is to answer "not checked", with the reason.

We picked the 99 repositories by hand, so the counts show that a problem exists and not how common it is.

## How tools use files from another repository

A team with many repositories wants to write a schema once. A copy in each project has to be updated in each project, so we looked at tools whose settings name another Git repository instead.

| Tool                                                                                                                  | How the settings name it                                                  | Without a version         | A version that moves, such as a branch                   |
| --------------------------------------------------------------------------------------------------------------------- | ------------------------------------------------------------------------- | ------------------------- | -------------------------------------------------------- |
| [Renovate](https://github.com/renovatebot/renovate/blob/45.60.5/docs/usage/config-presets.md) 45.60.5, shared presets | One text with repository, path, and tag: `github>abc/foo//path/xyz#1.2.3` | The default branch counts | not recorded                                             |
| [pre-commit](https://github.com/pre-commit/pre-commit/blob/v4.7.0/pre_commit/clientlib.py#L294-L310) 4.7.0            | The keys `repo` and `rev`                                                 | not recorded              | Warns that it is never updated after the first install   |
| [go-getter](https://github.com/hashicorp/go-getter/tree/v1.8.10) 1.8.10, which Terraform uses                         | One text: `git::<address>//<path>?ref=<version>`                          | not recorded              | not recorded                                             |
| [uv](https://github.com/astral-sh/uv/blob/0.14.0/crates/uv-git/src/git.rs#L250-L275) 0.14.0                           | not recorded                                                              | not recorded              | Fetches again, and fails if that fails, also with a copy |

We read the source or docs of these tools, and ran none of them.

- **One text with a version and a path** is enough, as in Renovate and go-getter. It fits into `url`, so the catalog keeps its format.
- **A version that moves is allowed.** A shared schema has to reach every project without a change there. pre-commit has another aim, because its repositories hold programs that it runs.
- **If a check cannot get a new version, the saved copy counts, and the check does not say so.** A check that stops when the network does would leave files unchecked. Nobody knows then whether the original has changed. A [refresh that somebody asks for](../schema-choice.md#get-new-versions-now) names what it could not fetch.
- **Git gets none of the variables that it sets for its hooks.** [pre-commit](https://github.com/pre-commit/pre-commit/blob/v4.7.0/pre_commit/git.py#L27-L48) removes them too. In a commit from a linked worktree, our first prototype kept them, and put files of the shared repository into the user's commit.
- **Nothing in an address or a version is an option for Git.** With git 2.43.0 and a repository on the same disk, `git fetch origin "--upload-pack=<command>"` ran the command. With `--` before `origin`, it did not.

### Which associations of the other repository count

We simulated a product with 20 components and 168 files, in which some components have a schema for their own `settings/app.json` or `config.yaml`:

| Rule                                                         | Files checked against a private schema of another component | Files without a schema that get several | Repositories fetched to check one file |
| ------------------------------------------------------------ | ----------------------------------------------------------- | --------------------------------------- | -------------------------------------- |
| All associations of a repository count for every file        | 7                                                           | 21                                      | 21                                     |
| The owner keeps a second catalog for other projects          | 0                                                           | 0                                       | 21                                     |
| The entry says for which files the other repository is asked | 0                                                           | 0                                       | 2                                      |
| Each project names each schema that it needs                 | 0                                                           | 0                                       | 1                                      |

We chose the third. With the fourth, each project keeps the file patterns of others, and has to change them when the owner does. The third needs no second catalog, and a check after an edit fetches only the repositories on the way to the schema. The components were made up, so the numbers show which mistakes happen and not how often. If an entry uses `**` for every component, the first row applies. The script and its output are in [#264](https://github.com/bitflight-devops/mcp-json-yaml-toml/issues/264).

## What a value means

Tools also disagree about the values in a file. These pages have the details:

- [An unquoted date](dates.md) is text for some YAML readers and a date for others. For TOML, Taplo 0.9.3 and check-jsonschema 0.40.0 accept it as text, and Tombi 1.12.11 gives an error.
- [A YAML tag](yaml-tags.md) is an error in yaml-language-server until the user lists it. check-jsonschema refuses the file.
- [A long whole number](long-numbers.md) is rounded by `yq` 4.55.1 and kept by `jq` 1.7.

## Which error they name

A schema often allows several forms for one value. When the value fits none, a tool has to choose which form to complain about.

| Tool                                                                                                                               | How it chooses                                                                             | Where that goes wrong                                                                                 |
| ---------------------------------------------------------------------------------------------------------------------------------- | ------------------------------------------------------------------------------------------ | ----------------------------------------------------------------------------------------------------- |
| [jsonschema](https://raw.githubusercontent.com/python-jsonschema/jsonschema/v4.26.0/jsonschema/exceptions.py) 4.26.0, `best_match` | The deepest error. It stops on a tie                                                       | It blames a correct constant when the real error is at the same depth                                 |
| [VS Code's JSON service](https://raw.githubusercontent.com/microsoft/vscode-json-languageservice/main/src/parser/jsonParser.ts)    | The most matching constants, then the most matching keys                                   | On a tie, the first form wins. The result can change when the schema lists the forms in another order |
| yaml-language-server 2.0.0, `genericComparison`                                                                                    | The most keys with a value that fits, then the most constants, then the most matching keys | The same as for VS Code. It states a guess as a fact                                                  |
| [hyperjump json-schema-errors](https://raw.githubusercontent.com/hyperjump-io/json-schema-errors/main/src/error-handlers/oneOf.js) | Drops a form that fails a key which another form accepts                                   | It fails when a loose form accepts a value with a typo inside                                         |
| Ajv, better-ajv-errors 3.0.3, and santhosh-tekuri/jsonschema v6                                                                    | List every form                                                                            | One CloudFormation error gave 387,000 to 624,000 characters                                           |

The links to VS Code and hyperjump point to a main branch, so the code there can change. The version of Ajv was not recorded.

We put one error into each of 314 copies of 29 real YAML files. yaml-language-server named the faulty key in each one. check-jsonschema did so in 312. This server's 2.1.2 release named it in 112. 274 of the copies use the workflow schema.

The Python check then chose the form with the scores of [yaml-language-server](https://github.com/redhat-developer/yaml-language-server) 2.0.0 (MIT License) and called the result the closest match. On 3,043 broken files from SchemaStore it named the faulty key in 2,806. It listed the key among others in 167, and named only a wrong one in 37. On 339 other files, the counts were 312, 22, and 1. yaml-language-server named the right key alone in more of these files, 2,866 and 320, and only a wrong key in more of them, 114 and 8. [Errors under `anyOf` and `oneOf`](union-errors.md) has the rule, the test, and what has changed since.

## Which engine checks the schema

The server first had the Python library `jsonschema`, and its messages. `jsonschema-rs` is much faster. In a test with version 0.68.0 and a 7.6 MB CloudFormation schema, a check took 11.9 seconds. It took 0.64 seconds when `jsonschema-rs` answered yes or no and Python only explained the errors. It cannot replace `jsonschema`, for these reasons:

- One dead link makes the whole schema unusable.
- An endless `$ref` passes as valid.
- TOML and YAML dates raise an error.

The choice was to use both. `jsonschema-rs` ran first, and its "yes" ended the check. The Python library explained the errors. It also took over where the two may disagree. [Issue #208](https://github.com/bitflight-devops/mcp-json-yaml-toml/issues/208) has the plan. Since then, [a program of our own](blood.md) checks the files, and the server uses neither library for that.

We compared the server with and without this first check. No reply differed on 4,866 files from the tests of SchemaStore, on 24,085 changed copies of them, or on the 18,582 cases of the official test suite. That is true for Python 3.11 and 3.15, except that the SchemaStore files ran only on 3.15. The [scripts for both comparisons](https://github.com/bitflight-devops/mcp-json-yaml-toml/tree/b90f32f949d369d8e3eedb3767a72f51b108f81b/research-evidence/first-check) say how to run them again.

Each number is the median of five runs of the whole server, with `jsonschema-rs` 0.67.0:

| Case                                    | Before | After  |
| --------------------------------------- | ------ | ------ |
| CloudFormation schema, small valid file | 12.3 s | 0.80 s |
| CloudFormation schema, small wrong file | 13.5 s | 1.2 s  |
| 50 MB of JSON Lines, 1 KB a line        | 2.4 s  | 0.45 s |
| 50 MB of JSON Lines, 194 bytes a line   | 12.5 s | 2.7 s  |
| 9.5 MB of JSON                          | 3.4 s  | 0.60 s |
| GitHub workflow                         | 41 ms  | 23 ms  |

Most of the 2.7 seconds is Python reading 258,159 lines. A file with many errors is still slow, because Python explains them. A resource with the CloudFormation schema takes about 65 ms.

## What we left out

- **Language servers in place of this server.** The user has to install three programs and list the JSON schemas by hand.
- **Kubernetes by `kind`.** kubeconform does it well. For us it would be a new feature that also needs a cluster version.
- **`sourcemeta/jsonschema`.** It has the only lock file with hashes that we found. Its license is AGPL-3.0, so we do not depend on it.

## What we could not check

- The documentation site of OpenCode. It was blocked, so we read the repository.
- IntelliJ's rules for choosing a schema. Its site was blocked, and we did not find the source.
- Codex, Cline, and Pi. We found no official source for the first and did not check the other two.
- json-explorer-mcp and v8r on more than a few files.
- The timings are 5 runs or fewer on a machine with other work.

The scripts of this survey are not in the evidence branch. It holds the scripts for the decisions that the other pages describe.
