# Tool Reference

**Audience:** AI agents using the MCP server, and developers integrating the server into applications. This document provides API-level reference for all tools and parameters.

For client setup instructions, see [clients.md](clients.md). For configuration options, see the [README.md](../README.md).

## Overview

The server provides 7 focused tools optimized for LLM interaction with JSON, YAML, and TOML files:

| Tool                                          | Purpose                          | Key Features                                         |
| --------------------------------------------- | -------------------------------- | ---------------------------------------------------- |
| [`data`](#data)                               | Get, set, delete, edit data      | **Enforced validation on write**, preserves comments |
| [`data_query`](#data_query)                   | Advanced data extraction         | yq/jq expressions for complex queries                |
| [`data_schema`](#data_schema)                 | Schema validation and management | **Automatic detection** and catalog management       |
| [`data_convert`](#data_convert)               | Format conversion                | Convert between formats                              |
| [`data_merge`](#data_merge)                   | Configuration merging            | Deep merge with environment overrides                |
| [`constraint_validate`](#constraint_validate) | Input constraint validation      | Partial match for guided generation                  |
| [`constraint_list`](#constraint_list)         | List available constraints       | Discover and document requirements                   |

---

## `data`

Get, set, or delete data at specific paths in JSON, YAML, or TOML files, or change many values with one yq expression.

### Parameters

| Parameter        | Type    | Required | Description                                                                                                                 |
| ---------------- | ------- | -------- | --------------------------------------------------------------------------------------------------------------------------- |
| `file_path`      | string  | Yes      | Path to JSON, YAML, or TOML file                                                                                            |
| `operation`      | enum    | Yes      | One of: `get`, `set`, `delete`, `edit`                                                                                      |
| `key_path`       | string  | No\*     | Path to one value (e.g., `project.name`). See [Key paths](#key-paths)                                                       |
| `value`          | string  | No\*     | Value for `set` operation (interpretation depends on `value_type`)                                                          |
| `value_type`     | enum    | No       | For `set`: How to interpret `value` parameter: `string`, `number`, `boolean`, `null`, or `json` (default: `json`)           |
| `return_type`    | enum    | No       | For `get`: `keys` (outline) or `all` (full data)                                                                            |
| `data_type`      | enum    | No       | For `get`: `data` or `schema` (default: `data`)                                                                             |
| `output_format`  | enum    | No       | Output format: `json`, `yaml`, `toml`                                                                                       |
| `cursor`         | string  | No       | Pagination cursor for large results                                                                                         |
| `schema_url`     | string  | No       | For `set`, `delete` and `edit`: the schema to check against, for this call only                                             |
| `document_index` | integer | No       | For a YAML file with several documents: the one to use, counted from 0                                                      |
| `expression`     | string  | No\*     | For `edit`: a yq expression that returns the whole document with the changes. See [Change many values](#change-many-values) |
| `dry_run`        | boolean | No       | For `set`, `delete` and `edit`: leave the file as it is. See [Dry run](#dry-run)                                            |

> **Note:** The `set`, `delete` and `edit` operations modify the file directly (in-place). An edit that breaks a schema that somebody chose is refused, and the file stays as it was. A schema that the server only guessed never stops an edit. See [How a schema is chosen](#how-a-schema-is-chosen). If the schema cannot be used, for example because the server is offline or the schema has a pattern that Python cannot read, the change is still made. `message` then says why it was not validated and how to give the file another schema. If the SchemaStore catalog has never been downloaded either, the server cannot tell that the file has a schema, so there is no `message`.

\*Required for certain operations

### Key paths

The same rules apply to JSON, YAML, and TOML.

| Key path              | Names                                                        |
| --------------------- | ------------------------------------------------------------ |
| `project.name`        | The key `name` in `project`. A leading `.` is optional.      |
| `servers[0].name`     | A position in a list. `[-1]` is the last one.                |
| `servers.0.name`      | The same position, or the key `0` if `servers` is a mapping. |
| `files["a.txt"].size` | The key `a.txt`. Single quotes also work.                    |
| `.` or empty text     | The whole file. Only `get` accepts it.                       |

- Quote a key that has spaces, dots, or other special characters. In quotes, `*` and `?` match only themselves.
- `set` creates missing keys and lists. It can add one item at the end of a list, but it does not leave gaps.
- `set` fails if the path goes through a value that is not a list or a mapping. An empty value (`null`) becomes the list or the mapping that the path needs.
- `delete` fails if the key does not exist. In a YAML file with several documents, one of them must have it.
- `set` and `delete` cannot use a path that names a YAML merge key (`<<`).
- A key path is not a yq expression. Use [`data_query`](#data_query) to read with one, and the operation `edit` to change values with one.

### Examples

#### Get a value

```json
{
  "file_path": "pyproject.toml",
  "operation": "get",
  "key_path": "project.name"
}
```

Returns: `"mcp-json-yaml-toml"`

#### Set a value (with JSON parsing)

```json
{
  "file_path": "config.json",
  "operation": "set",
  "key_path": "database.host",
  "value": "\"localhost\""
}
```

#### Set a string value (literal text, no JSON parsing)

```json
{
  "file_path": "config.yaml",
  "operation": "set",
  "key_path": "description",
  "value": "This is a literal string",
  "value_type": "string"
}
```

#### Set a numeric value

```json
{
  "file_path": "config.json",
  "operation": "set",
  "key_path": "timeout_seconds",
  "value": "30",
  "value_type": "number"
}
```

#### Set a boolean value

```json
{
  "file_path": "settings.toml",
  "operation": "set",
  "key_path": "features.experimental",
  "value": "true",
  "value_type": "boolean"
}
```

#### Set to null

```json
{
  "file_path": "config.yaml",
  "operation": "set",
  "key_path": "legacy_field",
  "value_type": "null"
}
```

#### Delete a key

```json
{
  "file_path": "settings.yaml",
  "operation": "delete",
  "key_path": "deprecated.feature"
}
```

#### Change many values

`edit` changes everything that one yq expression selects. You do not have to read the file first.

```json
{
  "file_path": "settings.json",
  "operation": "edit",
  "expression": "(.servers[] | select(.type == \"stdio\") | .timeout) = 30"
}
```

The reply counts the changes and lists the first 50. Each line starts with a path that works as `key_path`:

```json
{
  "result": "File modified successfully",
  "changed": 2,
  "changes": [
    ".servers.docs.timeout: 10 -> 30",
    ".servers[\"my db\"].timeout: added 30"
  ],
  "message": "Not validated: no schema was found for this file"
}
```

- A line has the old and the new value, `added` or `removed`. The path of a removed value is the one it had before the edit. Long values are cut off, and values below a key that can hold a credential, such as `env` or `token`, are hidden, except `null`, `[]` and `{}`.
- The expression has to return the whole document, such as `.a = 1` or `del(.a)`. To change a part with a function, write `.list |= sort`. An expression that returns only a part, several results or a single value is refused, and the file stays as it was.
- If nothing changes, the file is not written.
- In JSON and TOML files, only the text of the changed values changes. The order of keys stays, so `sort_keys` has no effect there. In YAML files, yq writes the file, as it does for `set`.
- Every document in a file is changed on its own. `document_index` limits the edit to one YAML document.
- yq adds empty entries where an expression only looks. For example, `(.servers[] | .env | select(.A == "1") | .B) = "2"` gives every server without `env` an `env: null`. `edit` leaves those entries out, and the `message` says how many. It also leaves out an entry whose assigned value does not exist, and one that is written only where a value is missing if the server cannot see that in the expression. To add an empty value, write `null` or `[]`. If the server cannot tell whether an entry is a side effect, for example because the expression writes a `null` or `[]`, it keeps the entry, and the `message` asks you to check the `changes`.
- Integers of any size stay exact, also when an expression copies them. If an expression calculates with one that needs more than 64 bits, yq rounds the result.
- If one expression removes some items of a list and changes others, the comments and the listed changes can belong to a neighbor of the item. Use two calls to avoid that.

#### Dry run

With `"dry_run": true`, `set`, `delete` and `edit` leave the file as it is. They check the result against the schema, write it to a new file in the system's temporary folder, and return the path of that file as `result_file`, together with `changed` and `changes`. Only your user can read the new file. It holds the whole result, secrets included, so delete it when you no longer need it. If the schema refuses the result, there is an error and no file.

#### Get an outline

Shows every path once with its type, how often it occurs, its size, and its values when there are only a few. Start with it on a file that is large or that you do not know.

```json
{
  "file_path": "complex.json",
  "operation": "get",
  "return_type": "keys"
}
```

The result is text with one line for each path:

```text
.projects  object, 1x, 7887542 chars, keys: /code/api, /code/web and 118 more
.projects[]  object, 120x, 7883702 chars
.projects[].trusted  boolean, 120x, 520 chars, values: true (80x), false (40x)
```

`[]` stands for all items of a list, and for all entries of an object with many entries that are alike. The paths work in `data_query`.

The outline always fits on one page. Where it would get longer, it leaves out the deepest parts, and the `advisory` says so. A line then names the first keys, and the `advisory` gives the `key_path` of one such value to go on from. If the object itself is too wide for a page, you get as many of its keys as fit.

Text is only shown if it is one or a few plain words, and never below a key that can hold a credential, such as `env` or `token`.

---

## `data_query`

Extract and transform data using yq expressions (jq-compatible syntax).

### Parameters

| Parameter       | Type   | Required | Description                                     |
| --------------- | ------ | -------- | ----------------------------------------------- |
| `file_path`     | string | Yes      | Path to JSON, YAML, or TOML file                |
| `expression`    | string | Yes      | yq expression (e.g., `.items[]`, `.data.users`) |
| `output_format` | enum   | No       | Output format: `json`, `yaml`, `toml`           |
| `cursor`        | string | No       | Pagination cursor for large results             |

### Examples

#### Query array elements

```json
{
  "file_path": ".gitlab-ci.yml",
  "expression": ".stages"
}
```

Returns: `["build", "test", "deploy"]`

#### Filter and transform

```json
{
  "file_path": "package.json",
  "expression": ".dependencies | keys"
}
```

Returns list of dependency names

#### Complex queries

```json
{
  "file_path": "config.yaml",
  "expression": ".servers[] | select(.environment == \"production\") | .host"
}
```

Returns production server hosts

#### Nested data extraction

```json
{
  "file_path": "k8s-deployment.yaml",
  "expression": ".spec.template.spec.containers[0].image"
}
```

---

## `data_schema`

Manage and validate against JSON schemas.

### Parameters

| Parameter      | Type    | Required | Description                                        |
| -------------- | ------- | -------- | -------------------------------------------------- |
| `action`       | enum    | Yes      | Action to perform (see below)                      |
| `file_path`    | string  | No\*     | Path to file (for validate/associate/disassociate) |
| `schema_path`  | string  | No       | Path to schema file                                |
| `schema_url`   | string  | No       | Schema URL (for validate/associate)                |
| `schema_name`  | string  | No       | Schema name from catalog                           |
| `path`         | string  | No       | Directory path (for add_dir)                       |
| `name`         | string  | No       | Catalog name (for add_catalog)                     |
| `uri`          | string  | No       | Catalog URI (for add_catalog)                      |
| `search_paths` | array   | No       | Paths to scan (for scan)                           |
| `max_depth`    | integer | No       | Max search depth (default: 5)                      |

\*Required for certain actions

### Actions

The `data_schema` tool acts as the central hub for schema management.

#### How a schema is chosen

The server uses the first of these that gives a schema:

| Where the schema comes from                                                     | Kind   | An edit that breaks it                  |
| ------------------------------------------------------------------------------- | ------ | --------------------------------------- |
| 1. `schema_url` in the call                                                     | Chosen | Is refused                              |
| 2. An association saved with `associate`                                        | Chosen | Is refused                              |
| 3. The file: `# yaml-language-server: $schema=`, `#:schema`, or a `$schema` key | Chosen | Is refused                              |
| 4. A catalog that you added with `add_catalog`, by the file's name              | Chosen | Is refused                              |
| 5. An extension of VS Code or Cursor, or SchemaStore.org, by the file's name    | Guess  | Is made, and `message` lists the errors |

Different products use the same file names, so a guess can be wrong. The message for a broken guess names the schema and says that it is a guess. `schema_info.guessed` is `true` for every guess, also when the file fits it.

If several schemas in row 4, or in row 5, fit a file, one whose pattern also names the folder wins. `**/custom_components/*/manifest.json` wins over `manifest.json`, for example. If several still fit equally, none is used. The edit is made without a check, and the message lists the name and URL of each one. To choose one:

- Pass its URL as `schema_url` in the next call of `data`, or of `data_schema` with the action `validate`. It counts for that call only.
- Save it for the file with the action `associate`.

#### Local copies of schemas

Many schemas share a file name, so a local copy replaces the download only if one of these is true:

- The copy's `$id` (`id` in Draft 4) is the schema's URL or URN.
- VS Code or its YAML extension saved the copy for that URL. Their caches name each file with a hash of the URL. Add the cache directory with `add_dir`, because the server does not search it by default.
- The copy has the file name from the URL, is in a directory from `add_dir` or `MCP_SCHEMA_CACHE_DIRS`, and has no URL in its `$id`. The name `schema.json` is too common to count.

If a file names its schema by a path, the path starts in the folder of that file. If the file is a symbolic link, that is the folder of the real file. If there is no such file, the server uses the file of that name in a directory from `add_dir` or `MCP_SCHEMA_CACHE_DIRS`, whatever its `$id`. This does not apply to `schema.json`.

Only a whole schema can be used. If the path or URL names a part, such as `s.json#/$defs/port`, the file is not validated, and the reply says so.

If several files in a directory have the schema's `$id`, the server uses the one with the file name from the URL.

These rules do not apply to `http` and `https` links inside a schema. Those schemas always come from their address.

To use a copy with another `$id`, `associate` the file with the copy's `file://` URL.

#### `validate`

Validate file syntax and optionally against schema:

```json
{
  "action": "validate",
  "file_path": ".gitlab-ci.yml"
}
```

The message lists up to 20 errors, each with the path of the invalid value, such as `$.server.port: 'x' is not of type 'integer'`. Validation follows the JSON Schema draft that the schema declares. If the file has a schema that cannot be loaded, `schema_validated` is `false` and the message names the schema. `schema_info` shows which schema was used and whether it is a guess. `overall_valid` is also `false` when the file breaks a guess.

To check against another schema once, pass its URL as `schema_url`, or its path as `schema_path`.

#### `associate`

Bind file to schema:

```json
{
  "action": "associate",
  "file_path": ".gitlab-ci.yml",
  "schema_name": "gitlab-ci"
}
```

#### `disassociate`

Remove file-to-schema binding:

```json
{
  "action": "disassociate",
  "file_path": "config.json"
}
```

#### `scan`

Search for schema directories:

```json
{
  "action": "scan",
  "search_paths": ["/home/user/.config"],
  "max_depth": 3
}
```

#### `add_dir`

Add a directory to search for downloaded schemas:

```json
{
  "action": "add_dir",
  "path": "/home/user/schemas"
}
```

#### `add_catalog`

Add a catalog in the SchemaStore.org format, from a URL or a local file:

```json
{
  "action": "add_catalog",
  "name": "acme",
  "uri": "https://acme.example/catalog.json"
}
```

A file that matches a `fileMatch` pattern in the catalog uses that schema, before any match in an editor extension or SchemaStore.org. The `associate` action also finds the catalog's schemas by name. If the catalog cannot be loaded, the message says so, and other files are not affected. The server requests a URL that failed again after one minute. It keeps a downloaded catalog for a day. Add the catalog again to request it at once. If a schema that the catalog names cannot be loaded, edits to the matching files are made without validation, and `message` says so.

#### `list`

Show current schema configuration:

```json
{
  "action": "list"
}
```

---

## `data_convert`

Convert JSON, YAML, or TOML files between formats.

### Parameters

| Parameter       | Type   | Required | Description                                   |
| --------------- | ------ | -------- | --------------------------------------------- |
| `file_path`     | string | Yes      | Source file path                              |
| `output_format` | enum   | Yes      | Target format: `json`, `yaml`, `toml`         |
| `output_file`   | string | No       | Output file path (returns content if omitted) |

### Supported Conversions

| From | To   | Supported |
| ---- | ---- | --------- |
| JSON | YAML | ✅        |
| JSON | TOML | ✅        |
| YAML | JSON | ✅        |
| YAML | TOML | ✅        |
| TOML | JSON | ✅        |
| TOML | YAML | ✅        |

> **Note:** TOML has no null and needs a table at the top level. Data that breaks either rule gives an error that names the location. A YAML file with several documents cannot be converted to JSON or TOML.

### Examples

#### Convert TOML to YAML

```json
{
  "file_path": "pyproject.toml",
  "output_format": "yaml"
}
```

#### Convert TOML to JSON

```json
{
  "file_path": "pyproject.toml",
  "output_format": "json"
}
```

#### Convert YAML to JSON

```json
{
  "file_path": "docker-compose.yml",
  "output_format": "json"
}
```

#### Convert JSON to YAML and save

```json
{
  "file_path": "config.json",
  "output_format": "yaml",
  "output_file": "config.yaml"
}
```

---

## `data_merge`

Deep merge two JSON, YAML, or TOML files.

### Parameters

| Parameter       | Type   | Required | Description                                      |
| --------------- | ------ | -------- | ------------------------------------------------ |
| `file_path1`    | string | Yes      | Base file (JSON, YAML, or TOML)                  |
| `file_path2`    | string | Yes      | Overlay file (JSON, YAML, or TOML)               |
| `output_format` | enum   | No       | Output format (defaults to format of first file) |
| `output_file`   | string | No       | Output file path (returns content if omitted)    |

### Examples

#### Merge configurations

```json
{
  "file_path1": "base-config.yaml",
  "file_path2": "production-override.yaml"
}
```

#### Merge and save

```json
{
  "file_path1": "default.json",
  "file_path2": "custom.json",
  "output_file": "merged.json"
}
```

#### Merge with format conversion

```json
{
  "file_path1": "base.toml",
  "file_path2": "override.toml",
  "output_format": "yaml"
}
```

---

## Common Patterns

### Pagination

For large results (>10KB), use the cursor for pagination:

```json
// First request
{
  "file_path": "large-file.json",
  "operation": "get"
}
// Returns: {"result": "...", "cursor": "abc123"}

// Next page
{
  "file_path": "large-file.json",
  "operation": "get",
  "cursor": "abc123"
}
```

### Format Detection

The server automatically detects file format from extensions:

- `.json` → JSON
- `.yaml`, `.yml` → YAML
- `.toml` → TOML

### Error Handling

All tools return structured responses:

```json
{
  "success": true|false,
  "result": "...",
  "error": "Error message if success=false",
  "format": "json|yaml|toml",
  "file": "/path/to/file"
}
```

### yq Expression Reference

The `data_query` tool uses yq v4 syntax (jq-compatible):

| Expression             | Description       |
| ---------------------- | ----------------- |
| `.`                    | Root object       |
| `.field`               | Access field      |
| `.field.nested`        | Nested access     |
| `.[]`                  | Array elements    |
| `.[0]`                 | First element     |
| `.[-1]`                | Last element      |
| `\| select(condition)` | Filter            |
| `\| keys`              | Object keys       |
| `\| length`            | Count items       |
| `\| map(expr)`         | Transform         |
| `\| sort`              | Sort array        |
| `\| unique`            | Remove duplicates |

### Advanced Examples

#### Extract and format

```json
{
  "file_path": "users.json",
  "expression": ".users | map({name: .fullName, email: .email})"
}
```

#### Conditional selection

```json
{
  "file_path": "config.yaml",
  "expression": ".environments[] | select(.active == true) | .name"
}
```

#### Complex transformation

```json
{
  "file_path": "package.json",
  "expression": ".dependencies | to_entries | map(select(.value | startswith(\"^1.\"))) | from_entries"
}
```

---

## Environment Variables

Configure server behavior:

| Variable                     | Default          | Description                                                      |
| ---------------------------- | ---------------- | ---------------------------------------------------------------- |
| `MCP_CONFIG_FORMATS`         | `json,yaml,toml` | Enabled formats                                                  |
| `MCP_SCHEMA_CACHE_DIRS`      | None             | Extra schema directories, separated by `:`, or by `;` on Windows |
| `YAML_ANCHOR_OPTIMIZATION`   | `true`           | Auto-generate YAML anchors                                       |
| `YAML_ANCHOR_MIN_SIZE`       | `3`              | Min structure size for anchoring                                 |
| `YAML_ANCHOR_MIN_DUPLICATES` | `2`              | Min duplicates to trigger anchoring                              |

---

## Limitations

- Maximum file size: 100MB
- Pagination kicks in at 10KB per response
- TOML write operations use tomlkit (not yq)
- Binary formats not supported

---

## Troubleshooting

### Common Issues

**"Format not enabled"**

- Check `MCP_CONFIG_FORMATS` environment variable
- Ensure format is in the enabled list

**"File not found"**

- Use absolute paths or ensure working directory is correct
- Check file permissions

**"Invalid expression"**

- Verify yq syntax (use jq documentation as reference)
- Test expression with command-line yq first

**"Schema not found"**

- Run scan action to discover schemas
- Add schema directory with add_dir action
- Check SchemaStore.org catalog availability

**"The schema for this file could not be used"**

- The file was not checked. The message gives the reason
- Follow the steps for that reason in the [Unusable schema playbook](../packages/mcp_json_yaml_toml/skills/schema-checks/playbooks/unusable-schema.md)

### Debug Mode

Enable debug output by setting environment variable:

```bash
export YQ_DEBUG=true
```

This will show yq command execution details in server logs.

---

## `constraint_validate`

Validate input values against LMQL-style constraints with support for partial matching.

This tool is designed to help LLMs generate valid inputs for the other tools. It detects not only complete matches but also partial matches that could become valid with more characters.

### Parameters

| Parameter         | Type   | Required | Description                                 |
| ----------------- | ------ | -------- | ------------------------------------------- |
| `constraint_name` | string | Yes      | Name of constraint (e.g., `YQ_PATH`, `INT`) |
| `value`           | string | Yes      | Value to validate against the constraint    |

### Response

Returns a validation result with:

| Field                | Type    | Description                                                          |
| -------------------- | ------- | -------------------------------------------------------------------- |
| `valid`              | boolean | Whether the input fully satisfies the constraint                     |
| `constraint`         | string  | Name of the constraint used                                          |
| `value`              | string  | The validated value                                                  |
| `error`              | string  | Error message (only if invalid)                                      |
| `is_partial`         | boolean | True if input could become valid with more characters                |
| `remaining_pattern?` | string  | Regex pattern for valid continuations; present only when is_partial  |
| `suggestions?`       | array   | Suggested completions; present for enum constraints or partial match |

### Examples

#### Validate a yq path

```json
{
  "constraint_name": "YQ_PATH",
  "value": ".users[0].name"
}
```

Returns:

```json
{
  "valid": true,
  "constraint": "YQ_PATH",
  "value": ".users[0].name"
}
```

#### Partial match detection

```json
{
  "constraint_name": "YQ_PATH",
  "value": "."
}
```

Returns:

```json
{
  "valid": false,
  "constraint": "YQ_PATH",
  "value": ".",
  "is_partial": true,
  "remaining_pattern": "[a-zA-Z_][a-zA-Z0-9_]*...",
  "error": "Incomplete yq path - needs identifier after dot"
}
```

#### Invalid input with suggestions

```json
{
  "constraint_name": "YQ_PATH",
  "value": "users"
}
```

Returns:

```json
{
  "valid": false,
  "constraint": "YQ_PATH",
  "value": "users",
  "error": "yq paths must start with '.'",
  "suggestions": [".users"]
}
```

> [!NOTE]
> For a technical deep dive on how to use these constraints for LLM steering, see [Deep Dive: LMQL Constraints](#deep-dive-lmql-constraints).

### Use Cases

1. **Guided Generation**: Use partial match detection to guide LLM token generation toward valid inputs.
2. **Early Error Detection**: Validate inputs before calling data tools to provide better error messages.
3. **Autocomplete**: Use suggestions and remaining patterns to offer completion options in UI tools.

---

## `constraint_list`

List all available LMQL constraints with their descriptions and patterns.

### Parameters

None required.

### Response

Returns a list of all registered constraints:

```json
{
  "constraints": [
    {
      "name": "YQ_PATH",
      "description": "Valid yq path expression starting with '.'",
      "pattern": "\\.[a-zA-Z_][a-zA-Z0-9_]*(\\.[a-zA-Z_][a-zA-Z0-9_]*|\\[\\d+\\]|\\[\\*\\])*",
      "examples": [".name", ".users[0]", ".data.items[*]"]
    },
    {
      "name": "CONFIG_FORMAT",
      "description": "Supported configuration file format",
      "allowed_values": ["json", "yaml", "toml"]
    }
    // ... more constraints
  ],
  "usage": "Use constraint_validate(constraint_name, value) to validate inputs."
}
```

### Example

```json
{}
```

Returns all constraint definitions for the LLM to understand available validation options.

---

## Deep Dive: LMQL Constraints

The `constraint_validate` tool exposes server-side validation in the style of [LMQL](https://lmql.ai). While traditional validation is binary (valid/invalid), LMQL constraints support **partial validation**, which is crucial for modern AI agent workflows.

### Partial Validation & `remaining_pattern`

When an AI agent is halfway through generating a string (e.g., to be used as a `key_path`), it can use `constraint_validate` to check if the string-so-far can still lead to a valid result.

If `is_partial` is `true`, the `remaining_pattern` field contains a Regex pattern describing exactly what characters are allowed to follow.

| Field               | Description                                                                                   |
| ------------------- | --------------------------------------------------------------------------------------------- |
| `is_partial`        | `true` if the input is syntactically correct so far but incomplete.                           |
| `remaining_pattern` | A regex pattern for the _continuation_ of the string.                                         |
| `suggestions`       | For `Enum` or `Regex` constraints, a list of strings that would make the current input valid. |

### Guided Generation Flow

AI agents can use this tool iteratively:

1. **Thought**: "I need to query the database host from `config.yaml`."
2. **Partial Call**: `constraint_validate(constraint_name="YQ_PATH", value=".db")`
3. **Response**: `is_partial=true`, `remaining_pattern="[a-zA-Z0-9_]*..."`
4. **Agent Action**: Continues generating `.db.host`, knowing `.db` is a valid start.

### Full List of Built-in Constraints

| Name            | Description                                | Regex Pattern (Simplified)                                    |
| --------------- | ------------------------------------------ | ------------------------------------------------------------- |
| `YQ_PATH`       | Strict yq path starting with `.`           | `\.[a-zA-Z_][\w]*(\.[\w]*\|\[\d+\]\|\[\*\])*`                 |
| `YQ_EXPRESSION` | Full yq expression with pipes              | `\.[@a-zA-Z_][\w\.\[\]\*]*(\s*\|\s*[a-zA-Z_][\w]*(\(.*\))?)*` |
| `CONFIG_FORMAT` | Supported file formats                     | `(json\|yaml\|toml)`                                          |
| `KEY_PATH`      | [Key path](#key-paths) for the `data` tool | `\.?(key\|\[-?[0-9]+\])(\.key\|\[-?[0-9]+\]\|\["key"\])*`     |
| `INT`           | Strictly digits (optional minus)           | `-?\d+`                                                       |
| `JSON_VALUE`    | Any valid JSON fragment                    | (State machine based)                                         |
| `FILE_PATH`     | Valid file path characters                 | `[~./]?[\w./-]+`                                              |

---

## MCP Resources

The server also provides MCP resources for constraint discovery:

| Resource URI                | Description                        |
| --------------------------- | ---------------------------------- |
| `lmql://constraints`        | List all constraint definitions    |
| `lmql://constraints/{name}` | Get specific constraint definition |

Both resources return JSON. MCP clients can read them to understand available constraints before making tool calls.
Clients that support argument completion get constraint name suggestions for `{name}`.

## MCP Skills

The server provides one skill, `schema-checks`. It teaches an agent to have the schema check each JSON, YAML and TOML file that it reads or changes. The entry point says which call checks the file in each case. It leads to playbooks, which an agent opens only when their case comes up.

| Resource URI                                         | Content                                                  |
| ---------------------------------------------------- | -------------------------------------------------------- |
| `skill://schema-checks/SKILL.md`                     | The entry point                                          |
| `skill://schema-checks/playbooks/unusable-schema.md` | Give a file a working schema when its own cannot be used |
| `skill://schema-checks/_manifest`                    | The skill's files, with the size and hash of each one    |

Any client can list and read these resources. Clients that support the MCP Skills extension in the current protocol can also find the skill with `skills/list`.
