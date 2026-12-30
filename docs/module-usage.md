# Module Dependencies Usage

This document describes each dependency and its specific usage within the MCP JSON/YAML/TOML server.

---

## Core Dependencies

### `fastmcp` (>=4.2.11,<5)

**Purpose**: MCP (Model Context Protocol) server framework

**Usage**:

- `FastMCP` class - Main server instance
- `@tool` and `@prompt` decorators - Component definitions in `tools/`, registered in `server.py`
- `ToolError` exception - Error handling for tool failures
- Provides the foundation for exposing tools to LLMs via MCP

**Files**: `server.py`, `tools/`, `services/`, `config.py`, `formats/base.py`

---

### `tomlkit` (>=0.13.0)

**Purpose**: Style-preserving TOML parser and writer

**Usage**:

- Writing TOML for `data_query`

**Files**: `toml_utils.py`, `formats/base.py`, `schemas/loading.py`

**Why tomlkit?**:

- `tomli` is read-only
- `tomli-w` does not preserve comments or formatting
- `tomlkit` keeps comments when a whole TOML file is read as TOML

---

### `httpx` (>=0.27.0)

**Purpose**: Async HTTP client for fetching schemas

**Usage**:

- Fetching JSON schemas from SchemaStore.org
- Downloading schema catalogs
- Async requests for better performance when validating multiple files

**Files**: `schemas/manager.py`, `services/schema_validation.py`, `backends/binary_manager.py`

---

### `json-strong-typing` (>=0.4.2)

**Purpose**: Enhanced type safety and automated deserialization

**Usage**:

- Modeling structured data in `schemas/`
- Automatic conversion from JSON dictionaries to Python `@dataclass` instances
- Used for `SchemaConfig`, `SchemaCatalog`, and `IDESchemaIndex`.

**Files**: `schemas/`

---

### `jsonschema` (>=4.25.1)

**Purpose**: Core schema validation engine

**Usage**:

- Validating files for `data_schema` and for the check after each edit
- Integrated with `referencing` to manage schema registries and avoid legacy auto-fetches.

**Files**: `services/schema_validation.py`

---

### `jsonschema-rs` (~=0.67.0)

**Purpose**: Fast first check, before `jsonschema`

**Usage**:

- Its "yes" ends the check. `jsonschema` checks everything else, and explains the errors.
- It calls `jsonschema`'s own `multipleOf` and `pattern`, because its results differ. For `uniqueItems`, it calls our own rule.
- `jsonschema` alone checks what the two may read differently. Examples are a link to another file, `unevaluatedProperties`, dates, and data with more than 24 levels.
- A new minor version can change results. Before you allow one, run the [scripts that compare the results](https://github.com/bitflight-devops/mcp-json-yaml-toml/tree/4ad7e4782c523473d8dc60d9dfc8dff2f6123b1e/research-evidence/first-check).

**Files**: `services/first_check.py`

---

## External Tool Dependencies

### `yq` (binary)

**Purpose**: Multi-format data manipulation and transformation

**Usage**:

- Primary engine for `data_query`
- Handles complex path expressions and format translations
- Reads and writes all YAML, including typed loading (`yaml_utils.py`)
- JIT asset: Auto-downloaded and managed by `backends/binary_manager.py`.

---

## Summary

| Dependency           | Purpose                        | Status          |
| -------------------- | ------------------------------ | --------------- |
| `fastmcp`            | MCP server framework           | Core            |
| `tomlkit`            | Style-preserving TOML          | Core            |
| `json-strong-typing` | Type safety & dataclasses      | Core            |
| `jsonschema`         | Schema validation              | Core            |
| `jsonschema-rs`      | Fast first check of a schema   | Core            |
| `referencing`        | Schema registry management     | Core (internal) |
| `yq` (binary)        | Data manipulation & conversion | Core            |

---

## Dependency Consolidation

### ✅ Standardized: `json-strong-typing`

Replaced manual dictionary validation with strong-typed dataclasses for configuration and schema metadata.

### ✅ Removed: `pyyaml` and `ruamel.yaml`

yq does all YAML work, so the server needs no YAML library. `ruamel.yaml` parses in pure Python, so it was slow for large files. It also rejected some YAML that yq accepts. [Issue #92 compares the compiled alternatives](https://github.com/bitflight-devops/mcp-json-yaml-toml/issues/92), which were tested in December 2026:

| Package            | Why not                                                                                                                                                                            |
| ------------------ | ---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `py-yaml12` 0.2.1  | It leaves merge keys and dates unresolved, rounds large integers, and changes keys like `01234`.                                                                                   |
| `yaml-rs` 0.1.6    | It leaves merge keys unresolved and treats the keys `1` and `true` as duplicates.                                                                                                  |
| `ryaml` 0.6.0      | It rejects custom tags, `=`, and impossible dates. It also changes keys like `01234`.                                                                                              |
| `pyyaml` 6.0.5     | By default, it has the same problems as `ryaml`. With its C parser and about 50 lines of our own type rules, it reads YAML as yq does. Switch to it if yq stops meeting our needs. |
| `rapidyaml` 0.15.2 | Its JSON output leaves aliases and merge keys unresolved. It has no wheels for Python 3.15.                                                                                        |

yq's JSON output loses the types of dates and floats, so `yaml_utils.py` restores them. `yaml_utils.py` also rejects three kinds of YAML:

- Lists and mappings used as keys. yq writes these keys to JSON as empty strings.
- Values that contain themselves. JSON cannot represent them.
- Aliases that multiply. yq expands them until it runs out of memory.

### ✅ Updated: `jsonschema` & `referencing`

Migrated to modern `Registry` based validation to eliminate deprecated auto-resolving behavior.
