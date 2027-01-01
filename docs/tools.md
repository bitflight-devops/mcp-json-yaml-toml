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

A call that fails returns a tool error with a message, such as `File not found: /work/app.yaml`. A call can take up to 60 seconds, and one run of yq up to 30.

If a file is not UTF-8 text, the result depends on the tool and the format:

| Tool          | Format        | Result                                                                  |
| ------------- | ------------- | ----------------------------------------------------------------------- |
| `data`        | JSON          | `U+FFFD` stands in place of each byte that cannot be read.              |
| `data`        | JSON Lines    | The lines with such a byte are left out, and the `advisory` names them. |
| `data`        | YAML and TOML | An error                                                                |
| `data_schema` | Any           | The file does not parse.                                                |

## `data`

Shows the structure of a file as an outline, or shows a schema: the one that the file has, or any other. Use it before you read from a file that is large or that you do not know.

### Parameters

| Parameter        | Type    | Default  | Meaning                                                                                                           |
| ---------------- | ------- | -------- | ----------------------------------------------------------------------------------------------------------------- |
| `file_path`      | string  | Required | The file                                                                                                          |
| `key_path`       | string  | None     | The [path of the part](#key-paths) to show. Without it, the reply covers the whole file or schema.                |
| `data_type`      | enum    | `data`   | `data` for the outline, `schema` for the schema of the file, or `meta` for server details                         |
| `document_index` | integer | None     | One [YAML document](#several-yaml-documents)                                                                      |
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

| Field                  | Meaning                                                                                                |
| ---------------------- | ------------------------------------------------------------------------------------------------------ |
| `schema`               | The schema, or the part of it at the `key_path`, if it has up to 9,500 characters                      |
| `outline`              | An [outline](#outlines) of a longer schema. Then `schema` is `null`, and a `key_path` leads to a part. |
| `title`, `description` | What the longer schema says about itself. The middle of a long text is cut out                         |
| `schema_file`          | The file with the whole schema                                                                         |
| `schema_info`          | [Where the schema comes from](#schema_info)                                                            |

If no single schema can be used, the call still succeeds. The reply then has `"success": false`, and `message` gives the reason.

### Outlines

An outline shows each path once, with its type, how often it occurs, and its size. It also shows the values, if there are only a few and none is long:

```json
{
  "file_path": "sessions.json"
}
```

The `result` is text with one line for each path:

```text
.projects  object, 1x, 7887542 chars, keys: /code/api, /code/web and 118 more
.projects[]  object, 120x, 7883702 chars
.projects[].trusted  boolean, 120x, 520 chars, values: true (80x), false (40x)
```

`[]` stands for all items of a list, and for all entries of an object with many entries that are alike. The paths are in the language of yq. But yq reads `*` and `?` in a key as wildcards, also in quotes, so such a path can give more than one value there. In `jq`, a key with a hyphen needs quotes, as in `.["api-key"]`, and `kind`, which stands in some paths of a list with mixed items, does not exist.

JSON cannot hold both of a repeated key, or a list as a key. If a YAML file of up to 100 kB has such keys, the `advisory` names the first five and counts the rest. They can be outside the part at the `key_path`.

An outline has less than 10,000 characters. If it would be longer, it leaves out the deepest parts. The `advisory` then says so, and gives a `key_path` for a second call that shows one of those parts. If the object itself is too wide, or if its entries are alike and the `key_path` leads to it, the outline has as many of its keys as fit. Of other objects whose entries are alike, it names 10 keys.

### Key paths

The same rules apply to JSON, YAML, and TOML:

| Key path              | Part of the file                                        |
| --------------------- | ------------------------------------------------------- |
| `project.name`        | The key `name` in `project`. A leading `.` is optional. |
| `servers[0].name`     | An item of a list. `[-1]` is the last one.              |
| `servers.0.name`      | The same item, or the key `0` if `servers` is a mapping |
| `files["a.txt"].size` | The key `a.txt`. Single quotes also work.               |
| `.` or empty text     | The whole file                                          |

- Quote a key that has spaces, dots, or other special characters. In quotes, `*` and `?` match only themselves.
- For a path that matches nothing in a file, `result` is `null`. In a schema, it gives an error.
- A negative index before the start of a list gives an error. So does `[-1]` on an empty list or on a key that does not exist.
- A key path is not a yq or `jq` expression.

### Reply

| Field               | Meaning                                                                   |
| ------------------- | ------------------------------------------------------------------------- |
| `result`            | The outline, or `null` if there is nothing to describe                    |
| `structure_summary` | Why `result` is `null`                                                    |
| `file`              | The absolute path of the file                                             |
| `advisory`          | What to know about the outline, such as parts or lines that were left out |
| `schema_info`       | The [schema that the file has](#schema_info)                              |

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

## `data_schema`

Checks a file against its schema, and manages which schema a file has.

### Actions

| `action`                        | What it does                                                           | Needs                                          |
| ------------------------------- | ---------------------------------------------------------------------- | ---------------------------------------------- |
| [`validate`](#validate)         | Checks that a file parses and fits its schema                          | `file_path`                                    |
| [`find`](#find)                 | Lists the schemas that fit a file, or searches the known ones          | `file_path`, `schema_name`, or both            |
| [`associate`](#associate)       | Saves the schema of a file, a user schema association                  | `file_path`, and `schema_url` or `schema_name` |
| [`disassociate`](#disassociate) | Removes the user schema association of a file                          | `file_path`                                    |
| [`add_catalog`](#add_catalog)   | Adds a catalog of schemas                                              | `name`, `uri`                                  |
| [`add_dir`](#add_dir)           | Adds a directory with schemas                                          | `path`                                         |
| [`scan`](#scan)                 | Searches directories for schemas, and saves those with some            | `search_paths`                                 |
| [`refresh`](#refresh)           | Fetches new versions of all schemas and schema catalogs that are saved | Nothing                                        |
| [`list`](#list)                 | Shows the saved settings                                               | Nothing                                        |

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

The server downloads a catalog again if its copy is more than 24 hours old. It asks for a URL that failed again after one minute. To load all catalogs and schemas again at once, use [`refresh`](#refresh). To load only this one, add it again under the same name. The address that `list` shows is enough for that, and the saved copy counts until the new one is there. If that fails, `message` says so.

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

### `refresh`

```json
{
  "action": "refresh"
}
```

`refresh` fetches new versions of all schemas, schema catalogs, and shared catalogs that the server saved on this computer with their addresses. [Get new versions now](schema-choice.md#get-new-versions-now) says what it leaves out, and has the command that does the same.

```json
{
  "success": false,
  "action": "refresh",
  "new": {
    "git+https://git.example.com/orders.git#v2": "commit f4341d8ca5f471bcc68849ce5745354de879c472, before commit ff3ee540ceb0195ef9377d9b60243f9b37b862ac"
  },
  "unchanged": 1,
  "not_fetched": {
    "https://schemas.example.com/order.json": "the server answered HTTP 404. This one stays: /home/me/.cache/mcp-json-yaml-toml/schemas/order-de4bf5b92036d76e.json"
  },
  "message": "To end the requests for an address until a check needs it again, delete the file that stays, and the .url file beside it if there is one. Files that need it can then stay unchecked until it can be fetched."
}
```

`success` is `false` if an address could not be fetched. What is in `new` is saved all the same. An address is shown without a password or a query. A token in its path is shown.

The call ends after 50 seconds at most. `not_fetched` then also names each address whose server did not answer in that time, or was not asked yet. The next `refresh` starts with the oldest copies.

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

- The outline of `data` describes all lines together, such as `.type  string, 50000x`.
- If some lines are not JSON, such as a last line that is cut off, `data` uses the others. The `advisory` names the lines that it left out.
- `document_index` does not work with these files.

`validate` checks each line against the one schema of the file:

- It says how many lines do not fit. For up to 8 kinds of errors, it shows the first line that has it.
- It counts lines from 1, and it counts blank lines.
- If some lines are not JSON, `parses` is `false` and `parse_error` names them. The server still checks the other lines.
- After 40 seconds, or earlier if the schema took long to arrive, it stops and says how many lines it checked. The command `check` always takes the 40 seconds.
- A `$schema` key in a line belongs to the data of that line, and does not choose the schema of the file. A [project schema association](schema-choice.md#project-schema-associations) with the pattern `logs/*.jsonl` does.

If the lines have several shapes, give each shape a constant in its option of `oneOf`, such as `"type": {"const": "user"}`. An error then names the wrong value in the option that the line is meant for.

## Long integers

yq rounds an integer above 2^53 in a JSON file, such as an ID with 19 digits. The server reads JSON and JSON Lines without yq where it can, so such an integer stays exact in an outline and in `validate`. These are the exceptions:

- yq reads a file that has the same key twice in one object, or half of a surrogate pair. It also reads the file if the `key_path` has a quoted key with `*` or `?`. `data` then names the first integer above 2^53 in the `advisory`. If a schema file is like that, its integers are rounded, and nothing says so.
- A number with a fraction or an exponent is a 64-bit float, which is exact to about 16 digits. The `advisory` does not name it.

In YAML, yq reads an integer that needs more than 64 bits as a float, and refuses one from 2^63 to 2^64-1. An outline shows the first as a float, such as `1.2345678901234568e+29`, and gives an error for the second.

## Prompts and skills

Two prompts set up a project. In both, the agent recommends, asks you, and writes only what you choose:

| Prompt          | What it sets up                                                                                                                                                | When to run it                                            |
| --------------- | -------------------------------------------------------------------------------------------------------------------------------------------------------------- | --------------------------------------------------------- |
| `setup_jyt`     | Schemas, files to leave out, the [check before a commit](commit-hook.md), the [check in CI](ci-check.md), and the [check after each edit](after-edit-check.md) | Once for each project                                     |
| `setup_schemas` | Only the schemas: the agent looks for one for each data file that has none, and writes the schema associations                                                 | After you add data files, or when a schema no longer fits |

Each prompt gives the agent the text of a skill. `setup_jyt` gives both. Clients can read the skills as resources, such as `skill://setup-jyt/SKILL.md` and `skill://setup-schemas/SKILL.md`. The resource `_manifest` in the same place lists the files of a skill, with the size and hash of each.

Clients that support the Skills extension of MCP can also find them with `skills/list`.

Three more prompts take a `file_path`: `explain_config`, `suggest_improvements`, and `convert_to_schema`, which asks for a JSON schema that fits the file.
