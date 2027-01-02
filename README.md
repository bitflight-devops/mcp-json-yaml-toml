<p align="center">
  <img src=".github/logo.png" alt="JYT Logo" width="600">
</p>

<h1 align="center">mcp-json-yaml-toml</h1>

<p align="center">
  <em>An MCP server that reads JSON, JSON Lines, YAML, and TOML files, and checks them against their schemas</em>
</p>

<p align="center">
  <a href="#install-the-server">Install the server</a> •
  <a href="#set-up-your-project">Set up your project</a> •
  <a href="#tools">Tools</a> •
  <a href="#development">Development</a>
</p>

<p align="center">
  <a href="https://github.com/bitflight-devops/mcp-json-yaml-toml/actions/workflows/test.yml"><img src="https://github.com/bitflight-devops/mcp-json-yaml-toml/actions/workflows/test.yml/badge.svg" alt="Test"></a>
  <a href="https://github.com/bitflight-devops/mcp-json-yaml-toml/actions/workflows/auto-publish.yml"><img src="https://github.com/bitflight-devops/mcp-json-yaml-toml/actions/workflows/auto-publish.yml/badge.svg" alt="Publish"></a>
  <a href="https://badge.fury.io/py/mcp-json-yaml-toml"><img src="https://badge.fury.io/py/mcp-json-yaml-toml.svg" alt="PyPI version"></a>
  <a href="https://app.codspeed.io/bitflight-devops/mcp-json-yaml-toml?utm_source=badge"><img src="https://img.shields.io/endpoint?url=https://codspeed.io/badge.json" alt="CodSpeed"/></a>
</p>

---

AI agents edit data files well with their own tools. They are worse at finding out what a large file holds, and at noticing that an edit broke a file or its schema. This server does those two things. [The goals](GOALS.md) say what the project is meant to achieve, and every pull request is checked against them.

## What the server does

- **Checks files against schemas.** You choose the schema, or the server finds one on SchemaStore.org that fits the name of the file.
- **Checks each edit.** The plugin for Claude Code, Codex, OMP, and Pi tells the agent when its edit tool broke a file, and what breaks its schema. It does not see files that a shell command changes. See [the check after each edit](docs/after-edit-check.md).
- **Checks files before a commit.** A hook for prek, pre-commit, or husky stops a commit with a broken file or an error against an explicit schema, whoever made it. See [how to set up the hook](docs/commit-hook.md). The same check works [in CI](docs/ci-check.md).
- **Shows what a large file holds.** An outline shows paths, types, counts, and the few values that come again. For a log, it describes each kind of record, even if the file has gigabytes. The agent then reads the values it needs with its own tools.

The tools never write to your data files. Your files stay on your computer. The server downloads schemas, and it downloads [yq](docs/yq-wrapper.md) if the computer has no version that fits. [The privacy page](PRIVACY.md) lists what it requests. To avoid the download of yq, [install it yourself](docs/install-yq.md).

> [!NOTE]
>
> **JSON with comments**: The server reads comments and trailing commas in `.json` and `.jsonc` files. It [reports them](docs/tools.md#json-with-comments) in a `.json` file, unless the schema or `.gitattributes` allows them. It also reads them in a schema and in a project's [schema catalog](docs/schema-choice.md#project-schema-associations).
>
> **JSON Lines**: In `.jsonl` and `.ndjson` files, such as logs, each line is checked by itself. See [JSON Lines](docs/tools.md#json-lines).

---

## Install the server

Install [uv](https://docs.astral.sh/uv/getting-started/installation/) first. In Claude Code, add the plugin:

```text
/plugin marketplace add bitflight-devops/mcp-json-yaml-toml
/plugin install json-yaml-toml@mcp-json-yaml-toml
```

[Add the server to your client](docs/clients.md) has the steps for Codex, OMP, Pi, VS Code, Zed, Cursor, and other clients. Most other clients read this JSON:

```json
{
  "mcpServers": {
    "json-yaml-toml": {
      "command": "uvx",
      "args": ["mcp-json-yaml-toml"]
    }
  }
}
```

Only the plugin checks each edit. With this JSON, the agent has to ask for the check.

On an Intel Mac, [set one variable](docs/clients.md#install-the-server-on-an-intel-mac) first. Without it, the installation compiles two libraries and can fail.

---

## Set up your project

Run the prompt `setup_jyt` of the server once for each project, and answer its questions:

- With the plugin in Claude Code: `/mcp__plugin_json-yaml-toml_json-yaml-toml__setup_jyt`
- After `claude mcp add json-yaml-toml -- uvx mcp-json-yaml-toml`: `/mcp__json-yaml-toml__setup_jyt`
- In another client: its command for MCP prompts. If it has none, ask the agent to follow the skill [`setup-jyt`](packages/mcp_json_yaml_toml/skills/setup-jyt/SKILL.md), which uses the playbook [`setup-schemas`](packages/mcp_json_yaml_toml/skills/setup-schemas/SKILL.md).

The agent looks at your data files, shows you what it recommends, and sets up only the parts that you choose:

- **Schemas** for the files that the server cannot match by their names. After you add data files, run only this part with the prompt `setup_schemas`.
- **Files to leave out** of the automatic checks, such as Helm templates.
- **The [check before a commit](docs/commit-hook.md)**, in prek, pre-commit, or husky.
- **The [check in CI](docs/ci-check.md)**, on GitHub Actions or GitLab CI/CD.
- **The [check after each edit](docs/after-edit-check.md)**, which comes with the plugin.

Commit the changes, so that everyone who works on the project gets the same checks.

The server uses the first schema that it finds:

1. The `schema_url` of the call.
2. The schema that the file names, with `# yaml-language-server: $schema=...`, `# $schema: ...`, `#:schema ...`, or a `$schema` key.
3. The project schema association that matches the path of the file, in `.schemas/catalog.json`. `.schemas/config.json` can name [the catalogs of other Git repositories](docs/schema-choice.md#schemas-in-other-repositories), so that several projects share them.
4. What is outside the project: the user schema association that you saved for the file with `data_schema`, then the `.schemas` of the [folders above the repository and of your home folder](docs/schema-choice.md#folders-outside-the-project), and then the match for the name of the file in a catalog that you added. The [check before a commit](docs/commit-hook.md) does not use it.
5. The match for the name of the file in an extension of VS Code or Cursor, or on SchemaStore.org.

The schemas from 1 to 4 are explicit: somebody assigned them. A schema from 5 is only implied by the path of the file, and the reply says so. If several schemas fit equally, the reply lists them and the server uses none. See [how the server finds the schema of a file](docs/schema-choice.md).

---

## Tools

| Tool          | What it does                                                            |
| ------------- | ----------------------------------------------------------------------- |
| `data`        | Shows the structure of a file, or a schema                              |
| `data_schema` | Checks files against their schemas, and lists, finds, and saves schemas |

[The tools](docs/tools.md) describes every parameter.

---

## Development

### Set up a clone

```bash
git clone https://github.com/bitflight-devops/mcp-json-yaml-toml.git
cd mcp-json-yaml-toml
uv sync
uv run prek install  # Check every commit
```

### Run the tests

```bash
uv run pytest
```

The tests of the outline need the program `jyt-core`, so build it first.

### Build jyt-core

The tool `data` runs `jyt-core`, a program in [Blood](https://blood-lang.org) with its code in `blood/`. The packages for Linux, Windows, and macOS 15 or newer contain it. Without it, `data` cannot show a file or a schema, and `data_schema` works.

You can build it on those systems, except on an Intel Mac, which has no Blood compiler. Blood needs Clang 16 or newer. On ARM it needs Clang 18 or newer, or Apple Clang 17 or newer on a Mac. On Debian and Ubuntu, also install `musl-dev`. On Windows, install LLVM and the Visual Studio Build Tools, and use Git Bash.

```bash
scripts/install_blood.sh  # Puts the Blood compiler into ~/.blood
PATH="$HOME/.blood/bin:$PATH" scripts/build_core.sh
```

### Run the benchmarks

The benchmarks in `benchmarks/` run with [pytest-codspeed](https://codspeed.io/docs/benchmarks/python). [CodSpeed](https://app.codspeed.io/bitflight-devops/mcp-json-yaml-toml) measures `benchmarks/test_internals.py` on each pull request and reports changes in performance.

```bash
# Run the benchmarks once, as tests
uv run pytest benchmarks/ --no-cov -n 0

# Measure them
uv run pytest benchmarks/ --codspeed --no-cov -n 0
```

`benchmarks/test_tools.py` calls the tools, and the tools start yq. A start of yq is too slow for the CPU simulation of CodSpeed, so CI runs these benchmarks once, as tests. Before and after you change how the server uses yq, measure them yourself. `benchmarks/test_internals.py` measures the Python steps without yq.

### Check your changes

Check only the files that you changed, so that your pull request holds no other changes:

```bash
uv run prek run --files <path> <path>
```

### Read why the server works as it does

[docs/research](docs/research/README.md) explains how other tools check data files, what we chose for this server, and how we tested each choice. Read it before you change how a file is checked.

---

## Tokens in one test

In February 2026, two Claude Code agents with the same model and the same task listed the MCP servers in a large `~/.claude.json`. One used its `Read` tool, and the other had to use this server. Both gave the same correct answer. Each ran once, so part of the difference can be chance.

| Measure   | `Read` tool  | This server  |
| --------- | ------------ | ------------ |
| Tokens    | 37,119       | 28,734       |
| Tool uses | 4            | 2            |
| Time      | 29.3 seconds | 12.7 seconds |

[docs/research](docs/research/README.md) has later experiments.

---

<p align="center">
  Built with <a href="https://github.com/jlowin/fastmcp">FastMCP</a> and <a href="https://github.com/mikefarah/yq">yq</a>
</p>
