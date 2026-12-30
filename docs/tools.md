# Tool Reference

**Audience:** AI agents using the MCP server, and developers integrating the server into applications. This document provides API-level reference for all tools and parameters.

For client setup instructions, see [clients.md](clients.md). For configuration options, see the [README.md](../README.md).

## Overview

The server provides 7 focused tools optimized for LLM interaction with JSON, JSON Lines, YAML, and TOML files:

| Tool                                          | Purpose                          | Key Features                                   |
| --------------------------------------------- | -------------------------------- | ---------------------------------------------- |
| [`data`](#data)                               | Get a value or an outline        | Outline of a large file on one page            |
| [`data_query`](#data_query)                   | Advanced data extraction         | yq/jq expressions for complex queries          |
| [`data_schema`](#data_schema)                 | Schema validation and management | **Automatic detection** and catalog management |
| [`data_convert`](#data_convert)               | Format conversion                | Convert between formats                        |
| [`data_merge`](#data_merge)                   | Merge two files                  | Deep merge with environment overrides          |
| [`constraint_validate`](#constraint_validate) | Input constraint validation      | Partial match for guided generation            |
| [`constraint_list`](#constraint_list)         | List available constraints       | Discover and document requirements             |

---

## `data`

Get a value, an outline, or the schema of a JSON, JSON Lines, YAML, or TOML file. There is no tool for edits: change a file with your own tools, then check it with [`data_schema`](#data_schema).

### Parameters

| Parameter        | Type    | Required | Description                                                            |
| ---------------- | ------- | -------- | ---------------------------------------------------------------------- |
| `file_path`      | string  | Yes      | Path to JSON, JSON Lines, YAML, or TOML file                           |
| `key_path`       | string  | No\*     | Path to one value (e.g., `project.name`). See [Key paths](#key-paths)  |
| `return_type`    | enum    | No       | `keys` (outline) or `all` (full data)                                  |
| `data_type`      | enum    | No       | `data`, `schema`, or `meta` for server info (default: `data`)          |
| `output_format`  | enum    | No       | Output format: `json`, `yaml`, `toml`                                  |
| `cursor`         | string  | No       | Pagination cursor for large results                                    |
| `document_index` | integer | No       | For a YAML file with several documents: the one to use, counted from 0 |

\*Required unless `return_type` is `keys` or `data_type` is not `data`

### Key paths

The same rules apply to JSON, YAML, and TOML.

| Key path              | Names                                                        |
| --------------------- | ------------------------------------------------------------ |
| `project.name`        | The key `name` in `project`. A leading `.` is optional.      |
| `servers[0].name`     | A position in a list. `[-1]` is the last one.                |
| `servers.0.name`      | The same position, or the key `0` if `servers` is a mapping. |
| `files["a.txt"].size` | The key `a.txt`. Single quotes also work.                    |
| `.` or empty text     | The whole file.                                              |

- Quote a key that has spaces, dots, or other special characters. In quotes, `*` and `?` match only themselves.
- A key path is not a yq expression. Use [`data_query`](#data_query) to read with one.

### Examples

#### Get a value

```json
{
  "file_path": "pyproject.toml",
  "key_path": "project.name"
}
```

Returns: `"mcp-json-yaml-toml"`

#### Get an outline

Shows every path once with its type, how often it occurs, its size, and its values when there are only a few. Start with it on a file that is large or that you do not know.

```json
{
  "file_path": "complex.json",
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

Values are only shown if there are a few different ones and none is long.

---

## `data_query`

Extract and transform data using yq expressions (jq-compatible syntax).

### Parameters

| Parameter       | Type   | Required | Description                                     |
| --------------- | ------ | -------- | ----------------------------------------------- |
| `file_path`     | string | Yes      | Path to JSON, JSON Lines, YAML, or TOML file    |
| `expression`    | string | Yes      | yq expression (e.g., `.items[]`, `.data.users`) |
| `output_format` | enum   | No       | Output format: `json`, `jsonl`, `yaml`, `toml`  |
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
| `schema_name`  | string  | No       | Schema name (for associate), or what to find       |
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

| Where the schema comes from                                                                                     | Kind   |
| --------------------------------------------------------------------------------------------------------------- | ------ |
| 1. `schema_url` in the call                                                                                     | Chosen |
| 2. A user schema association, saved with `associate`                                                            | Chosen |
| 3. The file: `# yaml-language-server: $schema=` or `# $schema:` in YAML, `#:schema` in TOML, or a `$schema` key | Chosen |
| 4. A project schema association, in `.schemas/catalog.json`                                                     | Chosen |
| 5. A catalog that you added with `add_catalog`, by the file's name                                              | Chosen |
| 6. An extension of VS Code or Cursor, or SchemaStore.org, by the file's name                                    | Guess  |

Different products use the same file names, so a guess can be wrong. The message of `validate` names a guessed schema and says that it is a guess. `schema_info.guessed` is `true` for every guess, also when the file fits it.

In row 3, a comment counts only at the top of the file, before the first value. Further down it can be part of a text, such as another file in a Kubernetes ConfigMap.

A YAML file with the comment `# yaml-language-server: $schema=none` or `# $schema: none` turns its schema off. Rows 4 to 6 are then not used, and the file is `not checked`.

If several schemas in one of the rows 4 to 6 fit a file, one whose pattern also names the folder wins. `**/custom_components/*/manifest.json` wins over `manifest.json`, for example. If several still fit equally, none is used, and the message lists the name and URL of each one. To choose one:

- Pass its URL as `schema_url` to `data_schema` with the action `validate`. It counts for that call only.
- Save it for the file as a user schema association, with the action `associate`.

#### Project schema associations

A project can give its files schemas in `.schemas/catalog.json`, a catalog in the format of SchemaStore.org:

```json
{
  "schemas": [
    {
      "name": "Product",
      "url": "../contracts/product.schema.json",
      "fileMatch": ["shop/*/product.json"]
    }
  ]
}
```

The server finds the catalog by itself. It applies to the files in the folder that holds `.schemas`, and in the folders below it, but not in another Git repository there. If several folders above a file have one, the closest catalog that fits the file is used.

- `url` is a web address or a path that starts in the `.schemas` folder.
- `fileMatch` is a glob that starts in the folder that holds `.schemas`. `*` stays within one folder. `**` stands for any number of folders, so `**/app.json` matches in every folder. `!(old|new).json` matches any JSON file except `old.json` and `new.json`.

If the catalog cannot be read, `validate` does not check the project's files that name no schema themselves and have no user schema association, and `schema_message` says so.

#### Local copies of schemas

Many files share a name, so a local copy replaces the download of a URL only if one of these is true:

- The copy's `$id` (`id` in Draft 4) is the schema's URL or URN.
- VS Code or its YAML extension saved the copy for that URL. Their caches name each file with a hash of the URL. Add the cache directory with `add_dir`, because the server does not search it by default.

If a file names its schema by a path, the path starts in the folder of that file. If the file is a symbolic link, that is the folder of the real file. If there is no such file, the file is not checked. Only for a name without a folder, such as `app.schema.json`, does the server then look for a file of that name in a directory from `add_dir` or `MCP_SCHEMA_CACHE_DIRS`, whatever its `$id`. This does not apply to `schema.json`.

Only a whole schema can be used. If the path or URL names a part, such as `s.json#/$defs/port`, the file is not validated, and the reply says so.

If several files in a directory have the schema's `$id`, the server uses the one with the file name from the URL.

These rules do not apply to `http` and `https` links inside a schema. Those schemas always come from their address.

To use a copy with another `$id`, or with none, `associate` the file with the copy's `file://` URL.

#### `validate`

Check that a file parses, and check its content against its schema:

```json
{
  "action": "validate",
  "file_path": ".gitlab-ci.yml"
}
```

The reply keeps the two results apart:

- `parses` is `true` or `false`. If it is `false`, `parse_error` gives the reason. A file that is not UTF-8 text does not parse. TOML is judged as Python's own reader reads it, so a lone carriage return, a control character, and a key or a table that the file fills twice are faults. That reader takes TOML 1.1 from Python 3.15 on. On an older Python a file in TOML 1.1 is accepted, and a key or a table that the file fills twice is missed when the 1.1 syntax stands before it.
- `schema_check` is `valid`, `invalid`, or `not checked`. It is `valid` only if a schema checked the whole file. If no schema matches the file, or its schema cannot be loaded, it is `not checked`, and `schema_message` says why.

For a YAML file with several documents, `document_results` gives the `schema_check` of each one. The file is `invalid` if one document is, and otherwise `not checked` if one document was not, also if you left it out with `document_index`.

The message lists up to 20 errors, each with the path of the invalid value, such as `$.server.port: 'x' is not of type 'integer'`. Validation follows the JSON Schema draft that the schema declares. `schema_info` shows which schema was used and whether it is a guess.

A schema cannot say everything about a date without quotes, such as `released = 2024-01-02`:

| File | The schema wants                                      | `schema_check`                                                                                      |
| ---- | ----------------------------------------------------- | --------------------------------------------------------------------------------------------------- |
| TOML | Text                                                  | `not checked`. If quotes around the value would let it fit, the message says to put them there      |
| TOML | Text with the `format` `date`, `date-time`, or `time` | `valid` if the value is of that kind, and otherwise `not checked`                                   |
| YAML | Text                                                  | YAML 1.2 has no date type, so rules such as `pattern` and `enum` apply to the text as it is written |
| Both | A number, object, list, or boolean                    | `invalid`                                                                                           |

A YAML value with a tag that YAML does not define, such as `!Ref Name` or `!include x.yaml`, can stand for anything. `validate` skips it with everything in it, and checks the rest. The file is `valid` if it fits whatever the skipped values stand for, and otherwise `not checked`. The message then gives their number and their tags. So a mistake in a tagged value is not found, such as `!Ref` where the schema wants an object. The tags that YAML itself defines, such as `!!binary`, `!!set`, and `!!omap`, stand for data that a schema can check, so they are checked. A tag on a key is dropped, and the key is the text in the file.

If the rest of the file has an error, the file is `invalid`, and the message also names the values that were not checked. A key or item that no part of the schema checks, whatever a skipped value next to it stands for, is such an error. Where the file is `not checked`, the message says that no other problem was found, which is not the same as fitting the schema.

To check against another schema once, pass its URL as `schema_url`, or its path as `schema_path`.

#### `associate`

Save a user schema association:

```json
{
  "action": "associate",
  "file_path": ".gitlab-ci.yml",
  "schema_name": "gitlab-ci"
}
```

Running servers share what `associate`, `add_dir`, `add_catalog` and `scan` save. A server that is already running uses it from its next check on. If the file with the saved settings is broken, nothing more is saved. `validate` then checks a file only against a schema that the call names. The message says which file to correct or delete.

#### `find`

Search the known schemas for a tool or format, when no schema matches a file's name:

```json
{
  "action": "find",
  "schema_name": "docker compose"
}
```

It lists at most 10 schemas with their URL, and `not_listed` says how many more match. A file can pass the check of a wrong schema, so read the description and files of each. Pass the right one as `schema_url` to `validate` or `associate`.

#### `disassociate`

Remove a file's user schema association:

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

Add a directory with schemas. A schema in it is found by its `$id`, or by its file name if a file names it without a folder:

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

A file that matches a `fileMatch` pattern in the catalog uses that schema, before any match in an editor extension or SchemaStore.org. A pattern is a glob as in `.schemas/catalog.json`, but it can start in any folder: `deploy/*.json` also matches `services/deploy/app.json`. The `associate` action also finds the catalog's schemas by name. If the catalog cannot be loaded, the message says so, and so does `validate` for a file without a schema. Other files are not affected. The server requests a URL that failed again after one minute. It keeps a downloaded catalog for a day. Add the catalog again to request it at once. If a schema that the catalog names cannot be loaded, `validate` does not check the matching files, and `schema_message` says so.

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

#### Merge two files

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
  "key_path": "."
}
// Returns: {"result": "...", "nextCursor": "abc123"}

// Next page
{
  "file_path": "large-file.json",
  "key_path": ".",
  "cursor": "abc123"
}
```

### Format Detection

The server automatically detects file format from extensions:

- `.json`, `.jsonc` → JSON
- `.jsonl`, `.ndjson` → JSON Lines
- `.yaml`, `.yml` → YAML
- `.toml` → TOML

### JSON Lines

A `.jsonl` or `.ndjson` file, such as a log, has one JSON value on each line. Only the extension decides: a `.json` file with several values is an error. Blank lines are allowed.

- The outline of `data` describes all lines together, such as `.type  string, 50000x, ...`.
- `data_query` runs the expression on each line by itself and returns one result per line. `select(.type == "error") | .message` works. An expression cannot count, sort, or group the lines. To count them, read the numbers in the outline.
- If some lines are not JSON, such as a last line that is cut off, `data` and `data_query` use the others, and the `advisory` names the lines that they left out.
- `validate` checks each line against the one schema of the file. It says how many lines do not fit, and shows the first line with each kind of error, for up to 8 kinds. Line numbers are those of the file, from 1, and blank lines count. If some lines are not JSON, `parses` is `false`, `parse_error` names them, and the other lines are still checked.
- After 40 seconds, `validate` stops and says how many lines it checked.
- A `$schema` key in a line belongs to that line's data, so it does not choose the schema of the file. Use [another way](#how-a-schema-is-chosen), such as a project schema association with `logs/*.jsonl`.
- `document_index`, `data_convert`, `data_merge`, and `data_diff` do not work with these files.

If the lines have several shapes, let each shape name its constant, such as `"type": {"const": "user"}`, in an option of `oneOf`. An error then names the wrong value in the option that was meant.

### Error Handling

All tools return structured responses:

```json
{
  "success": true|false,
  "result": "...",
  "error": "Error message if success=false",
  "format": "json|jsonl|yaml|toml",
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

| Variable                | Default          | Description                                                      |
| ----------------------- | ---------------- | ---------------------------------------------------------------- |
| `MCP_CONFIG_FORMATS`    | `json,yaml,toml` | Enabled formats. `json` includes JSON Lines                      |
| `MCP_SCHEMA_CACHE_DIRS` | None             | Extra schema directories, separated by `:`, or by `;` on Windows |

---

## Limitations

- Maximum file size: 100MB
- Pagination kicks in at 10KB per response
- TOML output is written with tomlkit, not yq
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
- Give the file another schema: see [Set up schema checks](../packages/mcp_json_yaml_toml/skills/set-up-schemas/SKILL.md)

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
      "description": "Valid file format: json, yaml, or toml",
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

The server provides one skill, `set-up-schemas`. You run it once per project, and again after you add data files, with the prompt `set_up_schemas`. The agent recommends a schema for each file that has none, and writes the schema associations after your yes.

| Resource URI                       | Content                                               |
| ---------------------------------- | ----------------------------------------------------- |
| `skill://set-up-schemas/SKILL.md`  | The steps                                             |
| `skill://set-up-schemas/_manifest` | The skill's files, with the size and hash of each one |

Any client can list and read these resources. Clients that support the MCP Skills extension in the current protocol can also find the skill with `skills/list`.
