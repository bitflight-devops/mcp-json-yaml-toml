# Tool Reference

**Audience:** AI agents using the MCP server, and developers integrating the server into applications. This document provides API-level reference for all tools and parameters.

For client setup instructions, see [clients.md](clients.md). For configuration options, see the [README.md](../README.md).

## Overview

The server provides these tools for JSON, JSON Lines, YAML, and TOML files:

| Tool                          | Purpose                          | Key Features                                    |
| ----------------------------- | -------------------------------- | ----------------------------------------------- |
| [`data`](#data)               | Get a value or an outline        | Outline of a large file on one page             |
| [`data_query`](#data_query)   | Advanced data extraction         | yq expressions, and conversion between formats  |
| [`data_schema`](#data_schema) | Schema validation and management | **Automatic detection** and catalog management  |
| [`data_diff`](#data_diff)     | Compare two files                | Works across formats, and can ignore list order |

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

| Parameter        | Type    | Required | Description                                                            |
| ---------------- | ------- | -------- | ---------------------------------------------------------------------- |
| `file_path`      | string  | Yes      | Path to JSON, JSON Lines, YAML, or TOML file                           |
| `expression`     | string  | Yes      | yq expression (e.g., `.items[]`, `.data.users`)                        |
| `output_format`  | enum    | No       | Output format: `json`, `jsonl`, `yaml`, `toml`                         |
| `cursor`         | string  | No       | Pagination cursor for large results                                    |
| `document_index` | integer | No       | For a YAML file with several documents: the one to use, counted from 0 |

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

### Convert a file

The expression `.` with an `output_format` returns the whole file in another format. JSON, JSON Lines, YAML, and TOML convert to each other:

```json
{
  "file_path": "pyproject.toml",
  "expression": ".",
  "output_format": "yaml"
}
```

The tool returns the result and does not write a file. A result over 10KB comes in [pages](#pagination), so join them before you save the text.

These things change or stop a conversion:

| From                                 | To             | What happens                                                                                                                                                                         |
| ------------------------------------ | -------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------ |
| Any                                  | Another format | Comments are lost. TOML to YAML keeps them, unless the file has a date or time without a time zone.                                                                                  |
| YAML                                 | JSON or TOML   | Tags such as `!Ref` are dropped, and aliases are replaced by their values.                                                                                                           |
| YAML or TOML                         | JSON           | Dates become text. Infinity and NaN give an error. So does `0b11`. In YAML, a whole number above 2^63 gives an error or loses digits.                                                |
| YAML                                 | JSON           | A repeated key, or a list used as a key, gives a result with an `advisory` that names the first such key and says what JSON holds in its place.                                      |
| YAML                                 | Any            | An alias that no anchor in the same document matches, that contains itself, or that multiplies to millions of values gives an error. A file over 1 MB is not checked for these.      |
| JSON or JSON Lines                   | JSON           | `1.0` becomes `1`.                                                                                                                                                                   |
| JSON or JSON Lines                   | YAML           | `1.0` becomes `1`, and whole numbers above 2^53 are rounded. The `advisory` names the first one.                                                                                     |
| JSON or TOML                         | YAML           | Text such as `NO`, `on`, and `10:30` has no quotes. YAML 1.1 readers, such as PyYAML, read it as another type.                                                                       |
| TOML                                 | YAML           | Infinity and NaN become text. `0b11` gives an error.                                                                                                                                 |
| Any                                  | TOML           | TOML has no null, needs a table at the top level, and holds whole numbers of up to 64 bits. Other data gives an error, except that a single value, such as `42`, comes back as text. |
| Several YAML documents or JSON lines | JSON           | They become one list. TOML output gives an error. For one YAML document, use `document_index`.                                                                                       |

That `advisory` costs a second read of the whole file, which grows with its size. So the keys are only looked at for a file of up to 100,000 bytes, on the first page of a JSON result, and in the document that `document_index` asks for. A larger file is not looked at.

### Merge two files

yq's `load` reads a second file, and `*c` merges it into the first one. Values of the second file win, and its lists replace those of the first:

```json
{
  "file_path": "base-config.yaml",
  "expression": "explode(.) *c (load(\"/path/to/production-override.yaml\") | explode(.) | (.. | select(kind != \"scalar\")) style=\"\")"
}
```

The result keeps most comments of a YAML file, and replaces aliases by their values. A comment beside an alias, or beside a value that becomes a mapping, can be lost or move to another key. The shorter `. * load("...")` can lose data or give YAML that cannot be read, if the second file is JSON or sets a value that has an anchor. The tool does not write a file. The second file can be YAML or JSON, but not TOML. The second file cannot be JSON with comments, because `load` puts the text of a comment into the next key, without an error. `load` refuses JSON that writes an emoji as `\ud83d\ude00`. Use an absolute path, because a relative one starts in the server's working directory.

The expression runs on every document of a YAML file with several documents, and on every line of a JSON Lines file. To merge one document, pass its `document_index`: the result is then that document alone. A JSON Lines file has no `document_index`.

No operator is right about the tags of both files, so read the result of a merge of tagged YAML:

| In the first file                                 | `*c`                                                                               | `*`                                                                                                        |
| ------------------------------------------------- | ---------------------------------------------------------------------------------- | ---------------------------------------------------------------------------------------------------------- |
| A mapping that the second file only adds a key to | loses its tag: `!Policy {x: 1}` becomes `!!map`                                    | keeps `!Policy`, and hides a tag that the second file gives the mapping                                    |
| A tagged value that the second file replaces      | takes the tag of the second file, or an explicit `!!str` or `!!int` if it has none | keeps the old tag: `!Ref my-bucket` and `other-bucket` give `!Ref other-bucket`, which is another resource |

So use `*c`, and `*` when the first file tags mappings that the second one only adds keys to. With `*`, read every value that the second file replaces.

Two JSON files need another program when a number matters. JSON output writes `1.0` as `1` and `2.50` as `2.5`, in every value of the result and not only in the merged ones, and it rounds whole numbers above 2^53. jq 1.7 keeps all of them:

```bash
jq -s '.[0] * .[1]' base.json override.json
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
- `note` says that a `.json` file has comments or trailing commas. It does not change the two results. See [JSON with comments](#json-with-comments).

For a YAML file with several documents, `document_results` gives the `schema_check` of each one. The file is `invalid` if one document is, and otherwise `not checked` if one document was not, also if you left it out with `document_index`.

The message lists up to 20 errors, each with the path of the invalid value, such as `$.server.port: 'x' is not of type 'integer'`. Validation follows the JSON Schema draft that the schema declares. `schema_info` shows which schema was used and whether it is a guess.

A schema cannot say everything about a date without quotes, such as `released = 2024-01-02`:

| File | The schema wants                                      | `schema_check`                                                                                      |
| ---- | ----------------------------------------------------- | --------------------------------------------------------------------------------------------------- |
| TOML | Text                                                  | `not checked`. If the file would fit with quotes around its dates, the message says to add quotes   |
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

## `data_diff`

Compare the data of two JSON, YAML, or TOML files. The files can have different formats. Comments, layout, and the order of keys do not count.

### Parameters

| Parameter      | Type    | Required | Description                                       |
| -------------- | ------- | -------- | ------------------------------------------------- |
| `file_path1`   | string  | Yes      | First file, the old state                         |
| `file_path2`   | string  | Yes      | Second file, the new state                        |
| `ignore_order` | boolean | No       | Ignore the order of list items (default: `false`) |

### Example

```json
{
  "file_path1": "staging.yaml",
  "file_path2": "production.toml"
}
```

If the port changed from 80 to 81 and `host` is missing in the second file, the reply has these fields:

```json
{
  "has_differences": true,
  "summary": "1 values changed, 1 items removed",
  "differences": {
    "values_changed": {
      "root['server']['port']": { "new_value": 81, "old_value": 80 }
    },
    "dictionary_item_removed": { "root['server']['host']": "a" }
  },
  "statistics": { "values_changed": 1, "dictionary_item_removed": 1 }
}
```

`root` stands for the whole file. If the files hold the same data, `has_differences` is `false` and the reply has no `differences`.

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

### JSON with comments

The server reads comments and trailing commas in every JSON file. Other programs differ. Prettier reads them. Python's `json` module, `check-jsonschema`, and the `yq` program refuse them.

If a file whose name ends in `.json` has them, `action="validate"` adds a `note`. It names the line of the first comment and the line of the first trailing comma. It also lists these choices and recommends none of them:

- Record in `.gitattributes` that they are intended. The note says what to add or change there, and that turns the note off for this file. Outside a Git repository, the note leaves this choice out.
- Rename the file to `.jsonc`.
- Take them out.

There is no note in these cases:

- `git check-attr linguist-language` prints `JSON-with-Comments` or `jsonc` for the file, in capital or small letters. You do not have to commit the line in `.gitattributes` first.
- The schema of the file allows them, at its top or in its `allOf`. `allowComments: true` allows comments. `allowTrailingCommas: true` and `allowsTrailingCommas: true` allow trailing commas.
- The file does not parse for another reason. `parse_error` gives that reason.

The check after an edit sends the same note once, when an edit brings the first comment or the first trailing comma into a file. It leaves out what the file already had at its last check or in the last Git commit. It skips a file whose extension has capital letters, such as `.JSON`.

### JSON Lines

A `.jsonl` or `.ndjson` file, such as a log, has one JSON value on each line. Only the extension decides: a `.json` file with several values is an error. Blank lines are allowed.

- The outline of `data` describes all lines together, such as `.type  string, 50000x, ...`.
- `data_query` runs the expression on each line by itself and returns one result per line. `select(.type == "error") | .message` works. An expression cannot count, sort, or group the lines. To count them, read the numbers in the outline.
- If some lines are not JSON, such as a last line that is cut off, `data` and `data_query` use the others, and the `advisory` names the lines that they left out.
- `validate` checks each line against the one schema of the file. It says how many lines do not fit, and shows the first line with each kind of error, for up to 8 kinds. Line numbers are those of the file, from 1, and blank lines count. If some lines are not JSON, `parses` is `false`, `parse_error` names them, and the other lines are still checked.
- After 40 seconds, `validate` stops and says how many lines it checked.
- A `$schema` key in a line belongs to that line's data, so it does not choose the schema of the file. Use [another way](#how-a-schema-is-chosen), such as a project schema association with `logs/*.jsonl`.
- `document_index` and `data_diff` do not work with these files.

If the lines have several shapes, let each shape name its constant, such as `"type": {"const": "user"}`, in an option of `oneOf`. An error then names the wrong value in the option that was meant.

### Long integers in JSON

yq rounds an integer above 2^53 in a JSON file, such as an ID with 19 digits. To keep such an integer exact, the server answers plain paths without yq.

- A plain path has only keys, quoted keys without `*` or `?`, indexes, and `[]`, as in `.items[].id` or `.["items"][0]`. With JSON or JSON Lines output, `data` and `data_query` return its integers exactly, unless the `advisory` names one.
- `data_diff` and `validate` compare the exact integers. For `data_diff`, a float above 2^53 equals an integer of the same value, such as `1e18` and `1000000000000000000`.
- Some clients round an integer above 2^53 when they read a response. Claude Code 2.1.358 is one of them. For this reason, a JSON result that holds such an integer is JSON text. `data_diff` shows such an integer as text, for example `1100000000000000001 (integer)`. The `advisory` says so.
- yq answers every other expression. It also writes every other output format, except a table as TOML. The `advisory` then names the first integer above 2^53 in the file.
- yq also reads a file that has the same key twice in one object, or half of a surrogate pair. `data`, `data_query`, and `data_diff` then name the first integer above 2^53 in the `advisory`. A schema file like this gives no `advisory`, and its integers above 2^53 are rounded.
- `data_diff` with `ignore_order` gives an error for an integer of more than 308 digits.
- yq reads a named pipe, and no `advisory` names an integer in it.
- A number with a fraction or an exponent is a 64-bit float, which is exact to about 16 digits. The `advisory` does not name it.
- In YAML, yq reads an integer that needs more than 64 bits as a float, and refuses one from 2^63 to 2^64-1. `data_diff` can then report it as different from the same integer in JSON. The `advisory` names the integer if it lost digits.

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

---

## MCP Skills

The server provides one skill, `set-up-schemas`. You run it once per project, and again after you add data files, with the prompt `set_up_schemas`. The agent recommends a schema for each file that has none, and writes the schema associations after your yes.

| Resource URI                       | Content                                               |
| ---------------------------------- | ----------------------------------------------------- |
| `skill://set-up-schemas/SKILL.md`  | The steps                                             |
| `skill://set-up-schemas/_manifest` | The skill's files, with the size and hash of each one |

Any client can list and read these resources. Clients that support the MCP Skills extension in the current protocol can also find the skill with `skills/list`.
