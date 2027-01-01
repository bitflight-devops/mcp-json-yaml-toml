# Tools

The server has two tools for JSON, JSON Lines, YAML, and TOML files. They say what a file holds and whether it is right. Neither returns the data itself or changes a data file. Agents read and edit with their own tools, and then check the file with `data_schema`.

To read values, use `jq` 1.7 or newer or Python for JSON, `tomllib` of Python for TOML, and `yq --yaml-fix-merge-anchor-to-spec` for YAML. Without that flag, yq 4.55.1 lets a merge key replace a key that stands before it in the same mapping. It rounds an integer above 2^53 in JSON. It also [loses values of some TOML files](module-usage.md#why-yq-does-not-read-the-values-of-toml) without an error.

| Tool                          | What it does                                                          |
| ----------------------------- | --------------------------------------------------------------------- |
| [`data`](#data)               | Shows the structure of a file, or a schema                            |
| [`data_schema`](#data_schema) | Checks a file against its schema, and manages which schema a file has |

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

### Several YAML documents

`document_index` picks one document of a YAML file, counted from 0. Without it, `data` describes all documents together.

### Errors

A call that fails returns a tool error with a message, such as `File not found: /work/app.yaml`. A call of `data` can take up to 5 minutes, and one of `data_schema` up to 60 seconds. In `data_schema`, one run of yq can take up to 30 seconds.

If a file is not UTF-8 text, the result depends on the tool and the format:

| Tool          | Format              | Result                                                                  |
| ------------- | ------------------- | ----------------------------------------------------------------------- |
| `data`        | JSON Lines          | The lines with such a byte are left out, and the `advisory` names them. |
| `data`        | JSON, YAML and TOML | An error with the line                                                  |
| `data_schema` | Any                 | The file does not parse.                                                |

## `data`

Shows the structure of a file as an outline, or shows a schema: the one that the file has, or any other. Use it before you read from a file that is large or that you do not know.

### Parameters

| Parameter        | Type    | Default  | Meaning                                                                                                           |
| ---------------- | ------- | -------- | ----------------------------------------------------------------------------------------------------------------- |
| `file_path`      | string  | Required | The file                                                                                                          |
| `key_path`       | string  | None     | The [path of the part](#key-paths) to show. Without it, the reply covers the whole file or schema.                |
| `data_type`      | enum    | `data`   | `data` for the outline, `schema` for the schema of the file, or `meta` for server details                         |
| `document_index` | integer | None     | One [YAML document](#several-yaml-documents)                                                                      |
| `page`           | integer | 1        | The [page](#pages) of a long outline                                                                              |
| `kinds_by`       | string  | None     | The field that tells the [kinds](#kinds) apart, such as `.type`                                                   |
| `schema_url`     | string  | None     | With `data_type` `schema`: shows this schema in place of the one that the file has. Then the file need not exist. |

With `data_type` `meta`, the reply has the version and the uptime of the server. The call still needs a `file_path`, but the server does not read the file.

### Schemas

With `data_type` `schema`, the reply has the schema of the file. With a `schema_url`, it has that schema, such as one from [`find`](#find):

```json
{
  "file_path": "package.json",
  "data_type": "schema",
  "schema_url": "https://www.schemastore.org/package.json"
}
```

| Field                  | Meaning                                                                                                            |
| ---------------------- | ------------------------------------------------------------------------------------------------------------------ |
| `schema`               | The schema, or the part of it at the `key_path`, as JSON                                                           |
| `outline`              | An [outline](#outlines) instead, if the part has more than 9,500 characters. Each path in it is also a `key_path`. |
| `page`, `pages`        | The [page](#pages) of that outline, and how many there are                                                         |
| `title`, `description` | What a part with an outline says about itself. The middle of a long text is cut out                                |
| `schema_file`          | The file with the whole schema                                                                                     |
| `schema_info`          | [Where the schema comes from](#schema_info)                                                                        |

There is also an outline if a `key_path` fits several parts, if the file has more than 32 MB, or if JSON would hide something: a key that is twice in one object, which `message` then names, or a number such as `0x10` or `1e400`.

If no single schema can be used, the call still succeeds. The reply then has `"success": false`, and `message` gives the reason.

### Outlines

An outline has one line for each path, with its type and how often it occurs. If a path has few different values, and short ones, the line shows them with their counts. Otherwise it says how many different values there are, and shows one:

```text
.  object, 1x; holds: .name .version .scripts .dependencies
.name  string, 1x: "app"
.version  string, 1x: "1.4.0"
.scripts  object, 1x; holds: .build .test
.dependencies  object, 1x; its names are data: 42 different, such as .react .zod .vite
.dependencies[]  string, 42x, 34 values: "^16.8.0" 4x, "^11.7.0" 3x, "^5.6.0" 2x, "^16.5.0" 2x, "^8.7.0" 2x, ...
.scripts.build  string, 1x: "vite build"
.scripts.test  string, 1x: "vitest"
```

#### Logs

For a whole JSON Lines file, the `result` is about its records:

```json
{
  "file_path": "events.jsonl"
}
```

```text
900 records, one on each line and all different, of 3 kinds by .type, which is a guess. Below is each kind with its number, a real record of each form that it has, and the values of the fields. … marks what is cut.

Fields that many kinds have:
  .id: rises with the lines from 0 to 899, and never goes back, all different

Texts of one field that stand in another, each counted once:
  .call: all 150 in .message.id, which has 300, some more than once

select(.type == "user")  300x
  300x in lines 1 to 899: {"type":"user","id":0,"session":"s1","turn":1,"text":"question 0"}
  values: .session "s1":75 "s2":75 "s3":75 "s4":75; .turn 1 to 75, all different per .session; .text all different like "question 0"

select(.type == "answer")  450x, which share 300 different .message.id. All with the same .message.id repeat the same .message, so a sum over these records counts them more than once
  450x in lines 2 to 900: {"type":"answer","id":1,"message":{"id":"msg_0000","model":"small","tokens":1247}}
  values: .message.id 300 different like "msg_0000"; .message.model "small":310 "large":140; .message.tokens 58 to 3992

select(.type == "tool")  150x
  150x in lines 4 to 898, .error not always set: {"type":"tool","id":27,"call":"msg_0008","tool":"Grep","ms":6104,"error":"timed out"}
  values: .call all different like "msg_0000"; .tool "Read":56 "Grep":47 "Bash":47; .ms 30 to 8919; .error null:131 "timed out":19
```

- Each [kind](#kinds) has a real record of each form, with the lines where that form first and last stands. So you see names, types, and nesting as they are in the file.
- `values` has the values of a field with their counts if they are few, and otherwise the range of its numbers or what its texts look like. If a field has values of several types, it says in which lines each stands. The values of a field that all kinds have stand at the top.
- The first line says whether records repeat an earlier one exactly.
- `all different` means that no value comes twice. `all different per .session` means that no value comes twice in one session, but that several sessions have the same.
- If the texts of one field stand in another, as the `.call` of a tool is the `.message.id` of an answer, the top of the page says how many of them do, and whether the other field has some of them more than once.

All of this counts for the whole file and not for a sample. Numbers are compared as they are written, so `1` and `1.0` are two values. Texts are compared by what they say, so `"\u00e9"` and `"é"` are one. Lines count as the same only if they are written the same. Some facts need every value to be compared. If there are too many to keep, the page says nothing of them.

The first page names every kind that it has room for, and says how many are left out. If a kind has more than fits, its line starts with `*`, and the next pages have more of it. To see the types and counts path by path, give a part as the `key_path`, such as `.message`.

#### Time and memory

A log of 350 MB takes about 2 seconds on 4 cores, and the program less than 100 MB of memory. Many fields with very many different values can take up to 300 MB. Each line is read as a whole, so very long lines take more: 620 MB for a line with a list of 25 million numbers, and 1.3 GB for five of them. YAML and TOML files are read as a whole, which takes more memory, so the limit for them is 256 MB, and for YAML also 40 million keys and values.

#### Values and paths

Numbers stand as they are in the file, also an ID with 19 digits or `1e-7`. A text stands as JSON, so `"\u00e9"` in the file is `"é"` in the outline.

The paths are in the language of `jq` and yq. `[]` stands for all items of a list. Six things differ there:

- In `jq`, a step into values of several types needs a `?`, as in `.items[]?.name?`.
- yq reads `*` and `?` in a key as wildcards, also in quotes, so such a path can give more than one value there.
- yq compares the value in `select(...)` with how a value is written, whatever its type, and reads `*` and `?` in it as wildcards too. So `select(.t == 1)` also finds the text `"1"` there, and `select(.t == true)` does not find `True`.
- In yq 4.55.1, `select(.t == 17)` does not find a record whose `t` is an alias of 17, such as `*v`. The outline counts it.
- yq names other types than `jq`: `select(.type | type == "object")` needs `"!!map"` there, and `"array"` is `"!!seq"`.
- If a list and an object stand at the same path, or an object has both fields and names that are data, `[]` gives more in `jq` and yq than the outline counts. The line then says so.

#### Kinds

Records of a log often have a field that says what they are, such as `type`. If one splits them into groups with different fields, the outline describes each group, a kind, separately. In a log, a second field can split the records that lack the first one. Records without the field are the kind `null`. If the value takes more than 256 bytes in the file, the outline counts the record but does not describe it. It describes at most 256 kinds, and says so if there are more. It says that its choice of the field is a guess. To choose another field, name it in `kinds_by`. With a `key_path`, `kinds_by` counts for the objects at that path.

In JSON and TOML, the numbers `1`, `1.0`, and `1e0` are one kind, as in `jq`. Another notation in TOML, such as `0x1F`, stays a kind of its own. In YAML, `1`, `1.0`, and `1e0` are three kinds, as in yq. The path of a YAML number has quotes if yq may refuse it without them, as in `select(.mode == "0o644")`. yq finds the number with them.

If the records with the same ID repeat other fields, such as the cost of one request on several lines, the outline says so, because a sum over the records counts them more than once. In the [log above](#logs), this is the message of an answer.

#### Names that are data

Some objects have names that are data, such as IDs or the versions of a package. The outline then describes all their values together, at the path with `[]`, and says how many names there are. With the path of such an object as `key_path`, it lists them all.

#### Pages

A page has less than 10,000 characters, and the first page about a [log](#logs) up to 20,000. `pages` says how many there are. Instead of the next page, you can ask for a part: each path at the start of a line is also a `key_path`.

An outline has at most 20,000 paths, and 64 levels below the part that the key path names. It says if the file has more.

### Key paths

The same rules apply to all formats:

| Key path                       | Part of the file                                        |
| ------------------------------ | ------------------------------------------------------- |
| `project.name`                 | The key `name` in `project`. A leading `.` is optional. |
| `servers[0].name`              | An item of a list. `[-1]` is the last one.              |
| `servers.0.name`               | The same item, or the key `0` if `servers` is a mapping |
| `servers[].name`               | The names of all servers                                |
| `files["a.txt"].size`          | The key `a.txt`. Single quotes also work.               |
| `select(.type == "user").text` | The texts of one [kind](#kinds)                         |
| `.` or empty text              | The whole file                                          |

- Quote a key that has spaces, dots, or other special characters. In quotes, `*` and `?` match only themselves.
- A path that matches nothing gives an error.
- A key path is not a yq or `jq` expression. Only the forms in this table work.

### Faults in a file

| What the file has                                             | What `data` does                                                        |
| ------------------------------------------------------------- | ----------------------------------------------------------------------- |
| A line in JSON Lines that cannot be read                      | Leaves it out, and names it in the `advisory`                           |
| One JSON value on each line, in a file that ends in `.json`   | Reads it as JSON Lines, and says so in the `advisory`                   |
| A key that is twice in one object                             | Describes both values, and names the key and the line in the `advisory` |
| A list or an object as a key in YAML, such as `{{ name }}: 1` | Describes the rest, and says so in the `advisory`                       |
| YAML that is not indented enough for YAML 1.2                 | Reads it as yq does, and names the lines in the `advisory`              |
| An alias in YAML without its anchor, or inside its own value  | Gives an error that names the alias                                     |
| Anything else that its format does not allow                  | Gives an error with the line                                            |

### Reply

| Field           | Meaning                                                       |
| --------------- | ------------------------------------------------------------- |
| `result`        | The page of the outline                                       |
| `page`, `pages` | The number of the page, and how many there are                |
| `file`          | The absolute path of the file                                 |
| `advisory`      | What to know about the file, such as lines that were left out |
| `schema_info`   | The [schema that the file has](#schema_info)                  |

### `schema_info`

The replies of `data` and `validate` name the schema of the file, and where the link between the two is written:

| Field         | Meaning                                                                                                                                                                                                              |
| ------------- | -------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `name`, `url` | The schema. For one in a Git repository, the URL has the full commit                                                                                                                                                 |
| `source`      | [What links the file to it](schema-choice.md#where-the-link-to-a-schema-is-written), such as `project` or `schemastore`                                                                                              |
| `implied`     | `true` if only a pattern from a public list or an extension links the two, so that it can be [the wrong schema](schema-choice.md#the-order)                                                                          |
| `named_by`    | The place to correct: the path of a file, the address of a catalog, or the ID of an extension                                                                                                                        |
| `extended_by` | The [side file](schema-choice.md#schemas-in-other-repositories) that brought in the catalog of `named_by`, if one did                                                                                                |
| `pattern`     | The pattern that fits the file                                                                                                                                                                                       |
| `description` | What the catalog says about the schema                                                                                                                                                                               |
| `follows`     | The tag or branch that led to the commit in `url`, or `HEAD` for the default branch                                                                                                                                  |
| `file`        | The file with the address in `url`: one [in the project](schema-choice.md#schema-files-of-a-project), outside it, or in another repository, with commit, or a [local copy](schema-choice.md#local-copies-of-schemas) |
| `problem`     | Why the schema cannot be used, if the server knows that already                                                                                                                                                      |

A field that has no value is left out.

### Systems with an outline

The outline and the view of a schema come from `jyt-core`, a program that the packages for Linux, Windows, and macOS 15 or newer contain. On another system, `data` says that the program is missing and where the file with the schema is, and `data_schema` works.

## `data_schema`

Checks a file against its schema, and manages which schema a file has.

### Actions

| `action`                        | What it does                                                  | Needs                                          |
| ------------------------------- | ------------------------------------------------------------- | ---------------------------------------------- |
| [`validate`](#validate)         | Checks that a file parses and fits its schema                 | `file_path`                                    |
| [`find`](#find)                 | Lists the schemas that fit a file, or searches the known ones | `file_path`, `schema_name`, or both            |
| [`associate`](#associate)       | Saves the schema of a file, a user schema association         | `file_path`, and `schema_url` or `schema_name` |
| [`disassociate`](#disassociate) | Removes the user schema association of a file                 | `file_path`                                    |
| [`add_catalog`](#add_catalog)   | Adds a catalog of schemas                                     | `name`, `uri`                                  |
| [`add_dir`](#add_dir)           | Adds a directory with schemas                                 | `path`                                         |
| [`scan`](#scan)                 | Searches directories for schemas, and saves those with some   | `search_paths`                                 |
| [`list`](#list)                 | Shows the saved settings                                      | Nothing                                        |

Running servers share what `associate`, `add_dir`, `add_catalog`, and `scan` save. A server uses a new setting from its next check on, with one exception. A schema from `scan` can take up to 24 hours to [replace one that the server downloaded](schema-choice.md#local-copies-of-schemas).

The settings are in `~/.cache/mcp-json-yaml-toml/schemas/schema_config.json`. If that file is broken, `list` and the actions that save fail, and `validate` checks a file only if the call, the file, or the project names its schema. For other files, the message says which file to correct or delete.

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

| Field                          | Meaning                                                                                                                                                                                                                                                                                    |
| ------------------------------ | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------ |
| `parses`                       | `true` or `false`                                                                                                                                                                                                                                                                          |
| `parse_error`                  | Why the file does not parse                                                                                                                                                                                                                                                                |
| `schema_check`                 | `valid`, `invalid`, or `not checked`                                                                                                                                                                                                                                                       |
| `note`                         | That a `.json` file has [comments or trailing commas](#json-with-comments). It does not change the two results.                                                                                                                                                                            |
| `schema_message`               | The errors, or why the file was not checked. For an implied schema, also [what links it to the file](schema-choice.md#what-a-message-says-about-an-implied-schema)                                                                                                                         |
| `schema_info`                  | The [schema that was used](#schema_info)                                                                                                                                                                                                                                                   |
| `not_searched`                 | Only for an implied schema: the lists of schemas that could not be loaded, each with the reason. They can have another schema for the file.                                                                                                                                                |
| `unknown_keys`                 | The keys that this server does not know, for each [side file](schema-choice.md#schemas-in-other-repositories) that has some. Only if there is one                                                                                                                                          |
| `catalogs_not_trusted`         | The catalogs of [other users of the computer](schema-choice.md#project-schema-associations) that do not count unless a side file names them, each with the reason. Only if there is one                                                                                                    |
| `catalogs_not_read`            | Shared catalogs that could [say where the schema is](schema-choice.md#sources-where-the-schemas-with-an-address-are), and folders of shared catalogs that could have it, if they could not be read, each with the reason. Only if there is one                                             |
| `outside_the_project`          | The address of the schema, if [something outside the project](schema-choice.md#the-order) assigns it to the file, with what that is: `saved for this file` for a user schema association, or else the catalog that has it. The command [`check`](commit-hook.md) leaves the assignment out |
| `copies_only_on_this_computer` | The [local copy](schema-choice.md#what-a-reply-says-about-a-copy) that gave the schema its content, with the address of the schema, if only this computer has the copy. The command [`check`](commit-hook.md) leaves the copy out                                                          |
| `copies_from_cache_dirs`       | The same for a copy in a directory from [`MCP_SCHEMA_CACHE_DIRS`](environment-variables.md#formats-and-schemas), which `check` uses too                                                                                                                                                    |
| `schema_file`                  | The file with the schema                                                                                                                                                                                                                                                                   |
| `schema_files`                 | In place of `schema_file` if the call has `schema_paths`: the schema file of each document                                                                                                                                                                                                 |
| `document_results`             | For a YAML file with several documents, the `schema_check` of each one                                                                                                                                                                                                                     |
| `schemas_found`                | Only if no single schema fits: how many do, `0` or more than one                                                                                                                                                                                                                           |

- `valid` means that the file fits its schema. If a part of the file was not checked, and the rest is right, the result is `not checked`.
- If a shared catalog cannot be used, `schema_info` has its address, and `named_by` is the side file that names it.
- If a side file lets [no implied schema](schema-choice.md#explicit-only-files-that-get-no-implied-schema) count for the file, and the file has no explicit one, `schema_message` names the side file and the pattern.
- For the [side file](schema-choice.md#schemas-in-other-repositories) itself, `schema_info` has the schema of the server, and `schema_message` lists the catalogs and folders that it names and that could not be read.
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

Shows which schemas a file could have, and how to give it one of them:

```json
{
  "action": "find",
  "file_path": "data/version.json"
}
```

| The call has                  | The reply lists                                                                                                              |
| ----------------------------- | ---------------------------------------------------------------------------------------------------------------------------- |
| `file_path`                   | The schemas that fit the file, in [the order](schema-choice.md#the-order) in which they count. The file need not exist.      |
| `file_path` and `schema_name` | The known schemas that match any word of `schema_name`: those that fit the file first, and public ones last                  |
| A folder as `file_path`       | The schemas of its project and of row 4 in [the order](schema-choice.md#the-order). With `schema_name`, also the public ones |
| `schema_name`                 | The matches in your home folder, in the catalogs that you added, in extensions, and on SchemaStore.org, but not in a project |

With a file alone, `find` reads the [other Git repositories](schema-choice.md#schemas-in-other-repositories) that count for that file. With a folder, or with a `file_path` and words, it reads all that the side files bring in, in the project and [outside it](schema-choice.md#folders-outside-the-project). So does `associate` with a name. With words alone, it reads what the side file in your home folder brings in. If an entry names a schema in a repository by a tag or a branch, `find` does not ask for it unless the file has that schema. Its `url` then keeps the tag or branch in place of a commit, and an association with that `url` follows new versions. A repository that does not answer in time is not asked again for a minute, also not by `validate`.

| Field                                                    | Meaning                                                                                                                                                                                                                                                                      |
| -------------------------------------------------------- | ---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `schemas`                                                | Up to 10 schemas that somebody chose for a project or for this computer, and up to 10 public ones, with the same fields as [`schema_info`](#schema_info). `used` marks the one that the file has. `files` has up to 5 patterns, if there are more than the one in `pattern`. |
| `message`                                                | Why the file has none of the schemas that fit it, such as two that fit equally, or a side file that lets [no implied schema](schema-choice.md#explicit-only-files-that-get-no-implied-schema) count                                                                          |
| `not_listed`, `more_names`                               | How many more there are, and the names of the first 100 of them                                                                                                                                                                                                              |
| `not_searched`                                           | The places that could not be read, each with the reason. They can have more schemas.                                                                                                                                                                                         |
| `unknown_keys`, `catalogs_not_trusted`                   | As in the reply of [`validate`](#validate)                                                                                                                                                                                                                                   |
| `catalogs_not_read`                                      | As in the reply of [`validate`](#validate)                                                                                                                                                                                                                                   |
| `copies_only_on_this_computer`, `copies_from_cache_dirs` | As in the reply of [`validate`](#validate), for each schema in `schemas`                                                                                                                                                                                                     |
| `next`                                                   | The calls that show a schema, list all schemas of the project, and save one, and the entry that gives the file a schema in the project's catalog, with what would keep that entry from having an effect. For a shared schema also where an edit counts for all projects      |

`implied` is missing for a schema that nothing links to the file.

If a schema from outside the project has a `file`, pass that path as `schema_url` to view it with `data`. A call looks for an address [only in the project](schema-choice.md#folders-outside-the-project). If a folder outside the project gives the file its schema, `next` also has `leave_out_other_folders`. It names the side file in which [`root`](schema-choice.md#root-the-end-of-the-search) ends the search before that folder.

For a side file, `next` has no step that gives it another schema, because the schema of the server comes first.

A file can pass the check of a wrong schema, so read what the schema is for before you choose it.

### `associate`

```json
{
  "action": "associate",
  "file_path": ".gitlab-ci.yml",
  "schema_name": "gitlab-ci"
}
```

`schema_name` is the exact name of a schema that [`find`](#find) can list for the file. If several schemas have the name, nothing is saved, and the message lists their URLs. If a place could not be read, the reply names it in `not_searched`, because it can have another schema with the name. If the schema is in another Git repository, the association follows the tag or branch that the project's catalog names. For any other schema, pass its `schema_url`. That can also be a `file://` URL.

If you pass a name, nothing is saved for a schema that the server can tell is unusable without a download, such as a file that is missing. A schema that has to be downloaded is saved without a try, because the download can fail now and work later. `validate` then says whether it works.

The schema counts [on this computer only](schema-choice.md#the-order), and only while neither the file nor the project names a schema for the file. If one of them does, the association is saved all the same, and `message` says that it has no effect, and what counts first.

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

The server downloads a catalog again if its copy is more than 24 hours old. It asks for a URL that failed again after one minute. To load the catalog again at once, add it again under the same name. The address that `list` shows is enough for that.

### `add_dir`

```json
{
  "action": "add_dir",
  "path": "/home/user/schemas"
}
```

[Local copies of schemas](schema-choice.md#local-copies-of-schemas) says when the server uses a schema from such a directory. A copy that you add, edit, or delete there counts at the next check. The command [`check`](commit-hook.md#copies-of-schemas) leaves these copies out, unless [`MCP_SCHEMA_CACHE_DIRS`](environment-variables.md#formats-and-schemas) names their directory too.

### `scan`

```json
{
  "action": "scan",
  "search_paths": ["/home/user/projects"],
  "max_depth": 3
}
```

`max_depth` is 5 by default. `scan` finds each directory that is named `schemas` or `jsonSchemas`, or that has a `catalog.json` or a file ending in `.schema.json`. The reply lists them in `discovered_dirs`. In a folder such as `/tmp`, where everyone can add files, it leaves out what belongs to another user, and the folder itself. `dirs_not_trusted` names each of these, with the reason. If you name such a directory in `search_paths`, it counts, unless everyone can add files to it. The server then looks in them, except in its own cache, for [local copies of schemas](schema-choice.md#local-copies-of-schemas). The command [`check`](commit-hook.md#copies-of-schemas) leaves these copies out, unless [`MCP_SCHEMA_CACHE_DIRS`](environment-variables.md#formats-and-schemas) names their directory too. Name all directories in one call, because each scan replaces the result of the last one.

### `list`

```json
{
  "action": "list"
}
```

The reply has the settings in `config`. To see schemas, use [`find`](#find). The web address of a catalog is shown without its login and query, which can hold a token. The server keeps the whole address.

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

- The outline of `data` describes the [records](#logs) and their [kinds](#kinds).
- If some lines are not JSON, such as a last line that is cut off, `data` uses the others. The `advisory` names the first five that it left out, and counts the rest.
- `document_index` does not work with these files.

`validate` checks each line against the one schema of the file:

- It says how many lines do not fit. For up to 8 kinds of errors, it shows the first line that has it.
- It counts lines from 1, and it counts blank lines.
- If some lines are not JSON, `parses` is `false` and `parse_error` names them. The server still checks the other lines.
- After 40 seconds, or earlier if the schema took long to arrive, it stops and says how many lines it checked. The command `check` always takes the 40 seconds.
- A `$schema` key in a line belongs to the data of that line, and does not choose the schema of the file. A [project schema association](schema-choice.md#project-schema-associations) with the pattern `logs/*.jsonl` does.

If the lines have several shapes, give each shape a constant in its option of `oneOf`, such as `"type": {"const": "user"}`. An error then names the wrong value in the option that the line is meant for.

## Long integers

yq rounds an integer above 2^53 in a JSON file, such as an ID with 19 digits. An outline shows it as it is in the file. `validate` reads JSON and JSON Lines without yq, so it stays exact there too. There is one exception: if a schema file has the same key twice in one object, or half of a surrogate pair, yq reads it. Its integers are then rounded, and nothing says so.

If a TOML file has an integer that needs more than 64 bits, `data` refuses the file, and `validate` reads it.

## Prompts and skills

Two prompts set up a project. In both, the agent recommends, asks you, and writes only what you choose:

| Prompt          | What it sets up                                                                                                                                                | When to run it                                            |
| --------------- | -------------------------------------------------------------------------------------------------------------------------------------------------------------- | --------------------------------------------------------- |
| `setup_jyt`     | Schemas, files to leave out, the [check before a commit](commit-hook.md), the [check in CI](ci-check.md), and the [check after each edit](after-edit-check.md) | Once for each project                                     |
| `setup_schemas` | Only the schemas: the agent looks for one for each data file that has none, and writes the schema associations                                                 | After you add data files, or when a schema no longer fits |

Each prompt gives the agent the text of a skill. `setup_jyt` gives both. Clients can read the skills as resources, such as `skill://setup-jyt/SKILL.md` and `skill://setup-schemas/SKILL.md`. The resource `_manifest` in the same place lists the files of a skill, with the size and hash of each.

Clients that support the Skills extension of MCP can also find them with `skills/list`.

Three more prompts take a `file_path`: `explain_config`, `suggest_improvements`, and `convert_to_schema`, which asks for a JSON schema that fits the file.
