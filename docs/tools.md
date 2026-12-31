# Tools

The server has four tools for JSON, JSON Lines, YAML, and TOML files. None of them changes a data file. Agents edit with their own tools, and then check the file with `data_schema`.

| Tool                          | What it does                                                          |
| ----------------------------- | --------------------------------------------------------------------- |
| [`data`](#data)               | Gets one value, an outline of the file, or the schema of the file     |
| [`data_query`](#data_query)   | Runs a yq expression, and can return the result in another format     |
| [`data_schema`](#data_schema) | Checks a file against its schema, and manages which schema a file has |
| [`data_diff`](#data_diff)     | Compares the data of two files                                        |

To set up the server, see [Add the server to your client](clients.md).

## What the tools share

### Formats

The ending of the file name decides the format:

| Ending              | Format     |
| ------------------- | ---------- |
| `.json`, `.jsonc`   | JSON       |
| `.jsonl`, `.ndjson` | JSON Lines |
| `.yaml`, `.yml`     | YAML       |
| `.toml`             | TOML       |

[`MCP_CONFIG_FORMATS`](environment-variables.md#formats-and-schemas) can turn formats off.

### Pages

A result of more than 10,000 characters comes in pages. The reply then has a `nextCursor`. To get the next page, repeat the call and pass that value as `cursor`:

```json
{
  "file_path": "large.json",
  "key_path": ".",
  "cursor": "eyJvZmZzZXQiOjEwMDAwfQ=="
}
```

The last page has no `nextCursor`. A result that comes in pages is text, also if its format is JSON.

### Several YAML documents

`document_index` picks one document of a YAML file, counted from 0. Without it, `data` and `data_query` use all documents, and return a list if the output is JSON.

### Errors

A call that fails returns a tool error with a message, such as `File not found: /work/app.yaml`. A call can take up to 60 seconds, and one run of yq up to 30.

If a file is not UTF-8 text, the result depends on the tool and the format:

| Tool                    | Format        | Result                                                                                 |
| ----------------------- | ------------- | -------------------------------------------------------------------------------------- |
| `data` and `data_query` | JSON          | `U+FFFD` stands in place of each byte that cannot be read. TOML output gives an error. |
| `data` and `data_query` | JSON Lines    | The lines with such a byte are left out, and the `advisory` names them.                |
| `data` and `data_query` | YAML and TOML | An error                                                                               |
| `data_schema`           | Any           | The file does not parse.                                                               |

## `data`

Gets a value, an outline, or the schema of a file.

### Parameters

| Parameter        | Type    | Default           | Meaning                                                                   |
| ---------------- | ------- | ----------------- | ------------------------------------------------------------------------- |
| `file_path`      | string  | Required          | The file                                                                  |
| `key_path`       | string  | None              | The [path of one value](#key-paths). Required for `return_type` `all`     |
| `return_type`    | enum    | `all`             | `all` for the value, or `keys` for an [outline](#outlines)                |
| `data_type`      | enum    | `data`            | `data`, `schema` for the schema of the file, or `meta` for server details |
| `output_format`  | enum    | The file's format | `json`, `yaml`, or `toml`                                                 |
| `cursor`         | string  | None              | The `nextCursor` of the page before                                       |
| `document_index` | integer | None              | One [YAML document](#several-yaml-documents)                              |

With `data_type` `schema`, the reply has the `schema`, and where it comes from in `schema_info`. If no single schema can be used, the call still succeeds. The reply then has `"success": false`, and `message` gives the reason.

With `data_type` `meta`, the reply has the version and the uptime of the server. The call still needs a `file_path`, but the server does not read the file.

### Key paths

The same rules apply to JSON, YAML, and TOML:

| Key path              | Value                                                   |
| --------------------- | ------------------------------------------------------- |
| `project.name`        | The key `name` in `project`. A leading `.` is optional. |
| `servers[0].name`     | An item of a list. `[-1]` is the last one.              |
| `servers.0.name`      | The same item, or the key `0` if `servers` is a mapping |
| `files["a.txt"].size` | The key `a.txt`. Single quotes also work.               |
| `.` or empty text     | The whole file                                          |

- Quote a key that has spaces, dots, or other special characters. In quotes, `*` and `?` match only themselves.
- A path that matches nothing gives `null`, as text unless the output is JSON. In YAML and TOML output, a quoted key with `*` or `?` that matches nothing gives an empty text.
- A negative index before the start of a list gives an error. So does `[-1]` on an empty list or on a key that does not exist.
- A key path is not a yq expression. To use one, call [`data_query`](#data_query).

### Reply

This call gets one value:

```json
{
  "file_path": "pyproject.toml",
  "key_path": "project.name",
  "output_format": "json"
}
```

The reply has these fields:

| Field         | Meaning                                                                                                                                                                                                                                                                                                                                           |
| ------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `result`      | The value, here `"mcp-json-yaml-toml"`. It is data if the format is JSON, and text otherwise.                                                                                                                                                                                                                                                     |
| `format`      | The format of the result. It is JSON if the file is TOML and TOML cannot hold the result.                                                                                                                                                                                                                                                         |
| `file`        | The absolute path of the file                                                                                                                                                                                                                                                                                                                     |
| `paginated`   | `true` if the result comes in pages, also on the last one                                                                                                                                                                                                                                                                                         |
| `nextCursor`  | The value for the next page                                                                                                                                                                                                                                                                                                                       |
| `advisory`    | What to know about the result, such as lines that were left out                                                                                                                                                                                                                                                                                   |
| `schema_info` | The name and URL of the schema that the file has, where it comes from, and whether it is a [guess](schema-choice.md). `problem` says why it cannot be used, if the server knows that already. `named_by` is the catalog in another repository that names the schema, if one does. A result that has several pages does not include `schema_info`. |

### Outlines

An outline shows every path once, with its type, how often it occurs, and its size. It also shows the values, if there are only a few and none is long. Use it first on a file that is large or that you do not know:

```json
{
  "file_path": "sessions.json",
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

An outline always fits on one page. If it would be longer, it leaves out the deepest parts. The `advisory` then says so, and gives a `key_path` for a second call that shows one of those parts. If the object itself is too wide for a page, the outline has as many of its keys as fit. Of an object with more than 300 keys, it names 10.

## `data_query`

Runs a [yq expression](https://mikefarah.gitbook.io/yq) on a file.

### Parameters

| Parameter        | Type    | Default           | Meaning                                                          |
| ---------------- | ------- | ----------------- | ---------------------------------------------------------------- |
| `file_path`      | string  | Required          | The file                                                         |
| `expression`     | string  | Required          | The yq expression                                                |
| `output_format`  | enum    | The file's format | `json`, `jsonl`, `yaml`, `toml`, `xml`, `csv`, `tsv`, or `props` |
| `cursor`         | string  | None              | The `nextCursor` of the page before                              |
| `document_index` | integer | None              | One [YAML document](#several-yaml-documents)                     |

The reply has the same fields as [that of `data`](#reply). `schema_info` is always `null`.

In a TOML file, an expression sees only the data. `line_comment` and the other comment operators give an empty text, `line` does not give the line in the file, and `filename` gives `-`. A whole number that the expression turns into text is decimal, so `.mode | to_string` gives `493` for `0o755`. yq compares numbers as text, so `.price == 1.5` is false for `1.50`, and `.mask == 0xFF` is false for `0xFF`. Use `.mask == 255`.

yq writes `csv` and `tsv` only from a list. To return a whole file in another format, or to merge two files, see [Convert and merge files](convert-and-merge.md).

### Expressions

The language looks like that of jq, but is not the same. In yq, the keys of a new object need quotes:

| To get                           | Expression                                                                               |
| -------------------------------- | ---------------------------------------------------------------------------------------- |
| One value                        | `.spec.template.spec.containers[0].image`                                                |
| The last item                    | `.items[-1]`                                                                             |
| The keys of an object            | `.dependencies \| keys`                                                                  |
| A count                          | `.items \| length`                                                                       |
| The items that fit a condition   | `.servers[] \| select(.environment == "production") \| .host`                            |
| Objects with other keys          | `.users \| map({"name": .fullName, "email": .email})`                                    |
| The entries whose value fits     | `.dependencies \| to_entries \| map(select(.value \| test("^\\^1\\."))) \| from_entries` |
| A sorted list without duplicates | `.tags \| unique \| sort`                                                                |

## `data_schema`

Checks a file against its schema, and manages which schema a file has.

### Actions

| `action`                        | What it does                                                | Needs                                          |
| ------------------------------- | ----------------------------------------------------------- | ---------------------------------------------- |
| [`validate`](#validate)         | Checks that a file parses and fits its schema               | `file_path`                                    |
| [`find`](#find)                 | Searches the known schemas for a tool or format             | `schema_name`                                  |
| [`associate`](#associate)       | Saves the schema of a file, a user schema association       | `file_path`, and `schema_url` or `schema_name` |
| [`disassociate`](#disassociate) | Removes the user schema association of a file               | `file_path`                                    |
| [`add_catalog`](#add_catalog)   | Adds a catalog of schemas                                   | `name`, `uri`                                  |
| [`add_dir`](#add_dir)           | Adds a directory with schemas                               | `path`                                         |
| [`scan`](#scan)                 | Searches directories for schemas, and saves those with some | `search_paths`                                 |
| [`list`](#list)                 | Shows the saved settings                                    | Nothing                                        |

Running servers share what `associate`, `add_dir`, `add_catalog`, and `scan` save. A server uses a new setting from its next check on, with one exception. A schema from `scan` can take up to 24 hours to [replace one that the server already has](schema-choice.md#local-copies-of-schemas).

The settings are in `~/.cache/mcp-json-yaml-toml/schemas/schema_config.json`. If that file is broken, `list` and the actions that save fail, and `validate` checks a file only against a schema that the call names. The message says which file to correct or delete.

### `validate`

```json
{
  "action": "validate",
  "file_path": ".gitlab-ci.yml"
}
```

These parameters change what is checked:

| Parameter        | Type    | Meaning                                                                                                   |
| ---------------- | ------- | --------------------------------------------------------------------------------------------------------- |
| `schema_url`     | string  | Checks against this schema, for this call only. Not together with a path.                                 |
| `schema_path`    | string  | Checks against this schema file, for this call only                                                       |
| `schema_paths`   | array   | For a YAML file with several documents, one schema file for each document                                 |
| `document_index` | integer | Checks one YAML document. If the file has several, the result for the file is then `not checked` at best. |

Without a schema in the call, the server [finds the schema of the file](schema-choice.md).

The reply keeps two results apart:

| Field              | Meaning                                                                                                                                                                       |
| ------------------ | ----------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `parses`           | `true` or `false`                                                                                                                                                             |
| `parse_error`      | Why the file does not parse                                                                                                                                                   |
| `schema_check`     | `valid`, `invalid`, or `not checked`                                                                                                                                          |
| `note`             | That a `.json` file has [comments or trailing commas](#json-with-comments). It does not change the two results.                                                               |
| `schema_message`   | The errors, or why the file was not checked                                                                                                                                   |
| `schema_info`      | Which schema was used, where it comes from, and whether it is a guess. `named_by` is the catalog in another repository that names it, if one does                             |
| `old_copies_used`  | The [other repositories](schema-choice.md#schemas-in-other-repositories) that could not be refreshed, each with the commit that was used and the reason. Only if there is one |
| `schema_file`      | The file with the schema                                                                                                                                                      |
| `schema_files`     | In place of `schema_file` if the call has `schema_paths`: the schema file of each document                                                                                    |
| `document_results` | For a YAML file with several documents, the `schema_check` of each one                                                                                                        |
| `schemas_found`    | Only if no single schema fits: how many do, `0` or more than one                                                                                                              |

- `valid` means that the file fits its schema. If a part of the file was not checked, and the rest is right, the result is `not checked`.
- A file with several documents is `invalid` if one document is.
- `schema_message` lists up to 20 errors. Each one starts with the path of the value, such as `$.server.port: 'x' is not of type 'integer'`.
- If the schema allows several forms for a value (`anyOf` or `oneOf`) and the value fits none, the message has the errors of the form that is closest. `closest match of 3 allowed forms:` marks this as a guess and says how many forms there are. Another form can be the right one. If several forms are equally close, the message lists what each one wants, such as `'run' is a required property, or 'uses' is a required property`. A long list ends with `or 5 more`.
- The check follows the draft of JSON Schema that the schema names in `$schema`, or 2020-12 if it names none.

Python's own reader judges TOML. It refuses a lone carriage return, a control character, and a key or a table that the file fills twice. Before Python 3.15, that reader does not know TOML 1.1. A file in TOML 1.1 still parses there, but the server can miss a key or a table that the file fills twice after the first TOML 1.1 syntax.

#### Dates without quotes

TOML has a date type, and JSON Schema has none. The result depends on what the schema wants for a value such as `released = 2024-01-02`:

| File | The schema wants                                      | `schema_check`                                                    |
| ---- | ----------------------------------------------------- | ----------------------------------------------------------------- |
| TOML | Text                                                  | `not checked`                                                     |
| TOML | Text with the `format` `date`, `date-time`, or `time` | `valid` if the value is of that kind, and otherwise `not checked` |
| YAML | Text                                                  | The check of the text as it is in the file                        |
| Both | A number, object, list, or boolean                    | `invalid`                                                         |

If a TOML file would fit with quotes around its dates, the message says to add quotes.

#### YAML tags

A value with a tag that YAML does not define, such as `!Ref Name` or `!include x.yaml`, can stand for anything. `validate` skips the value with everything in it, and checks the rest of the file:

- The file is `valid` if it fits whatever the skipped values stand for. Otherwise, it is `not checked`, and the message gives the number of these values and their tags.
- If the rest of the file has an error, the file is `invalid`. The message also names the values that were not checked.
- A mistake in a tagged value is not found, such as `!Ref` where the schema wants an object.
- A value with a tag that YAML defines, such as `!!binary` or `!!set`, is checked.
- A tag on a key is dropped.

### `find`

```json
{
  "action": "find",
  "schema_name": "docker compose"
}
```

The reply has up to 10 `schemas`. Each one has its name, description, and URL, and up to 5 patterns for the files it is for. `not_listed` says how many more fit, and `not_searched` names the catalogs that could not be read.

A file can pass the check of a wrong schema, so read the description and the patterns. Then pass the URL as `schema_url` to `validate` or `associate`.

### `associate`

```json
{
  "action": "associate",
  "file_path": ".gitlab-ci.yml",
  "schema_name": "gitlab-ci"
}
```

`schema_name` is the exact name of a schema in a known catalog. For any other schema, pass its `schema_url`. That can also be a `file://` URL.

### `disassociate`

```json
{
  "action": "disassociate",
  "file_path": ".gitlab-ci.yml"
}
```

`removed` is `false` if the file had no user schema association.

### `add_catalog`

```json
{
  "action": "add_catalog",
  "name": "acme",
  "uri": "https://acme.example/catalog.json"
}
```

`uri` is a URL or a local file in the [format of SchemaStore.org](https://json.schemastore.org/schema-catalog.json). [How catalogs are used](schema-choice.md#catalogs-that-you-add) has the rules.

The server downloads a catalog again if its copy is more than 24 hours old. It asks for a URL that failed again after one minute. To load the catalog again at once, add it again.

### `add_dir`

```json
{
  "action": "add_dir",
  "path": "/home/user/schemas"
}
```

[Local copies of schemas](schema-choice.md#local-copies-of-schemas) says when the server uses a schema from such a directory. A copy that you add, edit, or delete there counts at the next check.

### `scan`

```json
{
  "action": "scan",
  "search_paths": ["/home/user/projects"],
  "max_depth": 3
}
```

`max_depth` is 5 by default. `scan` finds each directory that is named `schemas` or `jsonSchemas`, or that has a `catalog.json` or a file ending in `.schema.json`. The reply lists them in `discovered_dirs`. The server then looks in them, except in its own cache, for [local copies of schemas](schema-choice.md#local-copies-of-schemas). Name all directories in one call, because each scan replaces the result of the last one.

### `list`

```json
{
  "action": "list"
}
```

The reply has the settings in `config`.

## `data_diff`

Compares the data of two files. The files can have different formats. Comments, layout, and the order of keys do not count. Dates and times are compared as text, so `17:00:00.5` and `17:00:00.50` differ. The text of a TOML date has a `T` before the time, also if the file has a space.

### Parameters

| Parameter      | Type    | Default  | Meaning                                                        |
| -------------- | ------- | -------- | -------------------------------------------------------------- |
| `file_path1`   | string  | Required | The old file                                                   |
| `file_path2`   | string  | Required | The new file                                                   |
| `ignore_order` | boolean | `false`  | Ignores the order of list items, and how often each one occurs |

### Reply of a comparison

```json
{
  "file_path1": "staging.yaml",
  "file_path2": "production.toml"
}
```

In this example, the port is 80 in the first file and 81 in the second, and `host` is only in the first. The reply has these fields, and the path and format of both files:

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

`root` stands for the whole file. If both files hold the same data, `has_differences` is `false` and `differences` is `null`.

## JSON with comments

The server reads comments and trailing commas in every JSON file. Other programs differ. Prettier reads them. Python's `json` module, `check-jsonschema`, and yq refuse them.

If a file whose name ends in `.json` has them, `validate` adds a `note`. The note names the line of the first comment and the line of the first trailing comma. It lists these choices and recommends none of them:

- Record in `.gitattributes` that they are intended. The note says what to add or change there, and that turns the note off for this file. Outside a Git repository, the note leaves this choice out.
- Rename the file to `.jsonc`.
- Take them out.

`validate` adds no `note` in these cases:

- `git check-attr linguist-language` prints `JSON-with-Comments` or `jsonc` for the file, in capital or small letters. You do not have to commit `.gitattributes` first.
- The schema of the file allows them, at its top or in its `allOf`. `allowComments: true` allows comments. `allowTrailingCommas: true` and `allowsTrailingCommas: true` allow trailing commas.
- The file does not parse. `parse_error` gives the reason.

The [check after each edit](after-edit-check.md) sends the same note once, when an edit brings the first comment or the first trailing comma into a file. It leaves out what the file already had at its last check or in the last Git commit. It skips a file whose extension has capital letters, such as `.JSON`.

## JSON Lines

A `.jsonl` or `.ndjson` file, such as a log, has one JSON value on each line. Blank lines are allowed.

- The outline of `data` describes all lines together, such as `.type  string, 50000x`.
- `data_query` runs the expression on each line by itself, and returns one result for each line. `select(.type == "error") | .message` works. An expression cannot count, sort, or group the lines. To count them, use the outline.
- If some lines are not JSON, such as a last line that is cut off, `data` and `data_query` use the others. The `advisory` names the lines that they left out.
- `document_index` and `data_diff` do not work with these files.

`validate` checks each line against the one schema of the file:

- It says how many lines do not fit. For up to 8 kinds of errors, it shows the first line that has it.
- It counts lines from 1, and it counts blank lines.
- If some lines are not JSON, `parses` is `false` and `parse_error` names them. The server still checks the other lines.
- After 40 seconds, it stops and says how many lines it checked.
- A `$schema` key in a line belongs to the data of that line, and does not choose the schema of the file. A [project schema association](schema-choice.md#project-schema-associations) with the pattern `logs/*.jsonl` does.

If the lines have several shapes, give each shape a constant in its option of `oneOf`, such as `"type": {"const": "user"}`. An error then names the wrong value in the option that the line is meant for.

## Long integers

yq rounds an integer above 2^53 in a JSON file, such as an ID with 19 digits. The server reads JSON without yq where it can, so that the integer stays exact:

| Call                                                                                               | Integers above 2^53 in JSON or JSON Lines              |
| -------------------------------------------------------------------------------------------------- | ------------------------------------------------------ |
| `data` and `data_query` with a plain path, such as `.items[].id`, and output in JSON or JSON Lines | Exact                                                  |
| `data` and `data_query` with a plain path to an object, and output in TOML                         | Exact                                                  |
| `data` and `data_query` with any other expression or output format                                 | yq may round them. The `advisory` names the first one. |
| `data_diff` and `validate`                                                                         | Exact                                                  |

A plain path has only keys, quoted keys without `*` or `?`, indexes, and `[]`.

These rules complete the table:

- Some clients round such an integer when they read a response. Claude Code 2.1.358 is one of them. A JSON result that holds one is therefore JSON text. `data_diff` shows it as text too, for example `1100000000000000001 (integer)`. The `advisory` says so.
- yq reads a file that has the same key twice in one object, or half of a surrogate pair. `data`, `data_query`, and `data_diff` then name the first integer above 2^53 in the `advisory`. If a schema file is like that, its integers are rounded, and nothing says so.
- For `data_diff`, a float above 2^53 equals an integer of the same value, such as `1e18` and `1000000000000000000`. With `ignore_order`, an integer of more than 308 digits can give an error.
- A number with a fraction or an exponent is a 64-bit float, which is exact to about 16 digits. The `advisory` does not name it.

In YAML, yq reads an integer that needs more than 64 bits as a float, and refuses one from 2^63 to 2^64-1. `data_diff` can report an integer of more than 64 bits as different from the same integer in JSON. The `advisory` names it if it lost digits. For an integer from 2^63 to 2^64-1, `data_diff` gives an error.

## Prompts and skills

Two prompts set up a project. In both, the agent recommends, asks you, and writes only what you choose:

| Prompt          | What it sets up                                                                                                                                                | When to run it                                            |
| --------------- | -------------------------------------------------------------------------------------------------------------------------------------------------------------- | --------------------------------------------------------- |
| `setup_jyt`     | Schemas, files to leave out, the [check before a commit](commit-hook.md), the [check in CI](ci-check.md), and the [check after each edit](after-edit-check.md) | Once for each project                                     |
| `setup_schemas` | Only the schemas: the agent looks for one for each data file that has none, and writes the schema associations                                                 | After you add data files, or when a schema no longer fits |

Each prompt gives the agent the text of a skill. `setup_jyt` gives both. Clients can read the skills as resources, such as `skill://setup-jyt/SKILL.md` and `skill://setup-schemas/SKILL.md`. The resource `_manifest` in the same place lists the files of a skill, with the size and hash of each.

Clients that support the Skills extension of MCP can also find them with `skills/list`.

Three more prompts take a `file_path`: `explain_config`, `suggest_improvements`, and `convert_to_schema`, which asks for a JSON schema that fits the file.
