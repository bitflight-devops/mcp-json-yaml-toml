<p align="center">
  <img src=".github/logo.png" alt="JYT Logo" width="600">
</p>

<h1 align="center">mcp-json-yaml-toml</h1>

<p align="center">
  <em>A token-efficient, schema-aware MCP server for reading and checking JSON, JSON Lines, YAML, and TOML files</em>
</p>

<p align="center">
  <a href="#getting-started">Getting Started</a> •
  <a href="#claude-code-cli">CLI Usage</a> •
  <a href="#available-tools">Available Tools</a> •
  <a href="#development">Development</a>
</p>

<p align="center">
  <a href="https://github.com/bitflight-devops/mcp-json-yaml-toml/actions/workflows/test.yml"><img src="https://github.com/bitflight-devops/mcp-json-yaml-toml/actions/workflows/test.yml/badge.svg" alt="Test"></a>
  <a href="https://github.com/bitflight-devops/mcp-json-yaml-toml/actions/workflows/auto-publish.yml"><img src="https://github.com/bitflight-devops/mcp-json-yaml-toml/actions/workflows/auto-publish.yml/badge.svg" alt="Publish"></a>
  <a href="https://badge.fury.io/py/mcp-json-yaml-toml"><img src="https://badge.fury.io/py/mcp-json-yaml-toml.svg" alt="PyPI version"></a>
  <a href="https://app.codspeed.io/bitflight-devops/mcp-json-yaml-toml?utm_source=badge"><img src="https://img.shields.io/endpoint?url=https://codspeed.io/badge.json" alt="CodSpeed"/></a>
</p>

---

Stop AI coding tools from breaking your data files. No more grep guesswork, hallucinated fields, or non-schema-compliant data added to files. This MCP server gives AI assistants a strict interface for reading and checking structured data.

## The Problem

AI coding tools often destroy structured data files:

- They **grep** through huge json, yaml, and toml files (like json logs, or AI transcript files) and guess at keys.
- They **hallucinate** fields that never existed.
- They use **sed and regex** that leave files in invalid states.
- They break **YAML indentation** and **TOML syntax**.
- They don't **validate** what they wrote.

## The Solution

**mcp-json-yaml-toml** provides AI assistants with proper tools for structured data:

- **Token-efficient**: Extract exactly what you need without loading entire files.
- **Schema validation**: Check files against the schemas that you choose, or against schemas in SchemaStore.org that fit the file's name.
- **Checks after every edit**: Agents edit with their own tools, and the [plugin](docs/clients.md#claude-code) tells them when an edit broke the file, and what breaks its schema. [The check after each edit](docs/after-edit-check.md) has the rules.
- **Outline of large files**: See every path, type and count of a file of any size on one page.
- **Multi-format**: JSON, JSON Lines, YAML, and TOML through a unified interface.
- **Directive-based detection**: Support for `# yaml-language-server`, `# $schema:`, `#:schema`, and `$schema` keys in all formats.
- **Constraint-based guided generation**: LMQL-style constraints for proactive validation of partial inputs.
- **Local-First**: All processing happens locally. No data ever leaves your machine.
- **Downloads what is missing**: The server downloads [yq](docs/yq-wrapper.md) if the computer has no version that fits, and it downloads schemas from SchemaStore.org and keeps a copy. To avoid the first download, [install yq yourself](docs/install-yq.md).

> [!NOTE]
>
> **JSON with comments**: `.json` and `.jsonc` files can have comments and trailing commas. So can a schema and a project's [schema catalog](docs/tools.md#project-schema-associations).
>
> **JSON Lines**: In `.jsonl` and `.ndjson` files, such as logs, each line is checked and queried by itself. See [JSON Lines](docs/tools.md#json-lines).

---

## Getting Started

### Prerequisites

- **Python ≥ 3.11** installed.
- An **MCP-compatible client** (Claude Code, Cursor, Windsurf, Gemini 2.0, n8n, etc.).

### Installation

The server uses `uvx` for automatic dependency management and zero-config execution.

#### AI Agents & CLI Tools

```bash
uvx mcp-json-yaml-toml
```

#### Claude Code (CLI)

```bash
claude mcp add --scope user mcp-json-yaml-toml -- uvx mcp-json-yaml-toml
```

#### Other MCP Clients

Add this to your client's MCP configuration:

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

> [!TIP]
> [Add the server to your client](docs/clients.md) has the steps for Codex, VS Code, Zed, Cursor, and other clients.

---

## Set Up Your Schemas

If agents edit the data files of your project, a schema for each file lets every edit be checked. Many files need nothing: their schema is found by their name. For the others, run the server's prompt `set_up_schemas` once per project, and again after you add data files. The agent finds the files without a schema and shows you the one it recommends for each. After your yes, it names the schemas in the files, or in the project's catalog for JSON and for several files. Commit the changes, and everyone who works on the project gets the same schemas. The plugin then checks each file after an edit. Without the plugin, the agent has to ask for the check.

In Claude Code, the prompt is a command. Its name depends on how you installed the server:

- With `claude mcp add` as above: `/mcp__mcp-json-yaml-toml__set_up_schemas`
- As a plugin: `/mcp__plugin_json-yaml-toml_json-yaml-toml__set_up_schemas`

## Schema Discovery & Recognition

The server automatically identifies the correct JSON schema for your files using multiple strategies:

1.  **Manual Choice**: Pass `schema_url` in a call, or save a user schema association with the `data_schema` tool, by schema URL or name.
2.  **Directives**: Recognizes `# yaml-language-server: $schema=...`, `# $schema: ...` and `#:schema ...` directives.
3.  **In-File Keys**: Detects `$schema` keys in JSON and YAML (also supports quoted `"$schema"` in TOML).
4.  **Project Schema Associations**: Matches the file's path against `.schemas/catalog.json` in the project.
5.  **Your Catalogs**: Matches the file's name against the catalogs that you added.
6.  **Guesses**: Matches the file's name against the extensions of VS Code or Cursor, and against SchemaStore.org.

Schemas from 1 to 5 were chosen by somebody. A schema from 6 is a guess, and a reply that lists its errors says so. If several schemas fit equally, the reply lists them and none is used. See [how a schema is chosen](docs/tools.md#how-a-schema-is-chosen).

---

## LMQL & Guided Generation

This server provides constraints in the style of **LMQL (Language Model Query Language)** to enable **Guided Generation**. This allows AI agents to validate partial inputs (e.g., path expressions) incrementally before execution.

- **Incremental Validation**: Check partial inputs (e.g., `.data.us`) and get the remaining pattern needed.
- **Improved Reliability**: Eliminate syntax errors by guiding the LLM toward valid tool inputs.
- **Rich Feedback**: Get suggestions and detailed error messages for common mistakes.

> [!TIP]
> See the [Deep Dive: LMQL Constraints](docs/tools.md#deep-dive-lmql-constraints) for detailed usage examples.

---

## Available Tools

| Tool                  | Description                                    |
| --------------------- | ---------------------------------------------- |
| `data`                | Get one value, or an outline of a large file   |
| `data_query`          | Advanced yq/jq expressions for transformations |
| `data_schema`         | Manage schemas and validate files              |
| `data_convert`        | Convert between JSON, YAML, and TOML           |
| `data_merge`          | Deep merge structured data files               |
| `data_diff`           | Compare two structured data files              |
| `constraint_validate` | Validate inputs against LMQL constraints       |
| `constraint_list`     | List available generation constraints          |

> [!NOTE]
> TOML has no null and needs a table at the top level. Data that breaks either rule gives an error that names the location.

---

## Development

### Setup

```bash
git clone https://github.com/bitflight-devops/mcp-json-yaml-toml.git
cd mcp-json-yaml-toml
uv sync
uv run prek install # Check every commit
```

### Testing

```bash
# Run all tests (coverage included)
uv run pytest
```

### Benchmarks

The benchmarks in `benchmarks/` run with [pytest-codspeed](https://codspeed.io/docs/benchmarks/python). [CodSpeed](https://app.codspeed.io/bitflight-devops/mcp-json-yaml-toml) measures `benchmarks/test_internals.py` on each pull request and reports changes in performance.

```bash
# Run the benchmarks once, as tests
uv run pytest benchmarks/ --no-cov -n 0

# Measure them
uv run pytest benchmarks/ --codspeed --no-cov -n 0
```

`benchmarks/test_tools.py` calls the tools, which run yq in a subprocess. yq runs too slowly under CodSpeed's CPU simulation, so CI only runs each of them once as a test, and does not measure them. Measure them yourself before and after a change to how the server uses yq. `benchmarks/test_internals.py` measures the Python steps without yq.

### Code Quality

The project uses `prek` (a Rust-based pre-commit tool) for unified linting and formatting. AI Agents MUST use the scoped verification command:

```bash
# Recommended: Verify only touched files
uv run prek run --files <file edited>
```

> [!IMPORTANT]
> Avoid `--all-files` during feature development to keep PR diffs clean and preserve git history.

### Design Research

[docs/research](docs/research/README.md) explains how other tools check data files, what we chose for this server, and how we tested each choice. Read it before you change how a file is checked.

---

## Project Structure

```mermaid
graph TD
    Repo[mcp-json-yaml-toml]
    Repo --> Packages[packages/mcp_json_yaml_toml]
    Repo --> Github[.github]
    Repo --> Docs[docs]
    Repo --> Config[pyproject.toml]

    subgraph "Core Logic"
        Packages --> Server[server.py<br/>MCP Server]
        Packages --> Schemas[schemas/<br/>Schema Discovery]
        Packages --> Constraints[lmql_constraints.py<br/>LMQL Constraints]
        Packages --> Tools[tools/<br/>Tools, Resources & Prompts]
        Packages --> Services[services/<br/>Operations]
        Packages --> YQ[backends/<br/>yq Binary & Execution]
        Packages --> YAML[yaml_utils.py<br/>YAML Utils]
        Packages --> TOML[toml_utils.py<br/>TOML Utils]
        Packages --> Conf[config.py<br/>Config Manager]
    end

    style Packages fill:#f9f,stroke:#333,stroke-width:2px
    style Repo fill:#eee,stroke:#333,stroke-width:4px
```

---

## Token Efficiency Experiment

Two identical Claude Code sub-agents were given the same task: read `~/.claude.json` and report every MCP server listed, including command, args, and env vars.

### Setup

- **Agent A** — standard prompt, used the built-in `Read` tool
- **Agent B** — same prompt with one line appended: `You must use the mcp__json-yaml-toml for all file interactions.`

Both agents used the `sonnet` model.

### Prompts

**Agent A prompt:**

```text
Read the file ~/.claude.json and report back:
1. Every MCP server listed in the mcpServers section
2. For each server: the command, args, and any env vars configured

Just report the raw findings. Do not summarize or interpret.
```

**Agent B prompt:**

```text
Read the file ~/.claude.json and report back:
1. Every MCP server listed in the mcpServers section
2. For each server: the command, args, and any env vars configured

You must use the mcp__json-yaml-toml for all file interactions.

Just report the raw findings. Do not summarize or interpret.
```

### Results

Both agents returned identical findings (8 MCP servers with correct configs).

| Metric           | Agent A (Read tool) | Agent B (mcp-json-yaml-toml) |
| ---------------- | ------------------- | ---------------------------- |
| **Total tokens** | 37,119              | 28,734                       |
| **Tool uses**    | 4                   | 2                            |
| **Duration**     | 29.3s               | 12.7s                        |

Agent B used **22.6% fewer tokens** and completed in **43% of the time** with half the tool calls.

### Why

The `Read` tool loads the entire file into context. `~/.claude.json` is a large file — the agent had to consume all of it to find the `mcpServers` section. The MCP server's `data_query` tool extracted just the `mcpServers` section directly, keeping the context window small.

---

<p align="center">
  Built with <a href="https://github.com/jlowin/fastmcp">FastMCP</a> and <a href="https://github.com/mikefarah/yq">yq</a>, with constraints inspired by <a href="https://github.com/eth-sri/lmql">LMQL</a>
</p>
