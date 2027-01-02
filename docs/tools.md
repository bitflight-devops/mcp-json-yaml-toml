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

For a symbolic link, the ending of the file that it leads to decides, if it is one of these. Otherwise the ending of the link decides, as for `settings.json` that leads to `settings.json.local`.

[`MCP_CONFIG_FORMATS`](environment-variables.md#formats-and-schemas) can turn formats off.

### Several YAML documents

`document_index` picks one document of a YAML file, counted from 0. Without it, `data` describes all documents together.

A document without a value, or with only comments, is empty. If another document of the file has a value, an empty one is not checked against the schema, and the file can still be `valid`. `schema_message` then has a sentence such as `Of 3 documents, 1 is empty and was not checked.`

### Errors

A call that fails returns a tool error with a message, such as `File not found: /work/app.yaml`. A call of `data` can take up to 5 minutes, and one of `data_schema` up to 60 seconds.

If a file is not UTF-8 text, the result depends on the tool and the format:

| Tool          | Format              | Result                                                                  |
| ------------- | ------------------- | ----------------------------------------------------------------------- |
| `data`        | JSON Lines          | The lines with such a byte are left out, and the `advisory` names them. |
| `data`        | JSON, YAML and TOML | An error with the line                                                  |
| `data_schema` | JSON Lines          | The file does not parse, and the other lines are checked.               |
| `data_schema` | JSON, YAML and TOML | The file does not parse.                                                |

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

An outline shows each path once, with its type and how often it occurs. If a path has few different values, and short ones, the outline shows them with their counts. Otherwise it says how many different values there are, and shows one:

```json
{
  "file_path": "events.jsonl"
}
```

The `result` is text with one line for each path:

```text
.  object, 900x; 3 kinds by .type, which is a guess; described for all kinds together: .type .id
select(.type == "answer")  450x; holds: .message
select(.type == "user")  300x; holds: .text
select(.type == "tool")  150x; holds: .call .tool .ms .error
.type  string, 900x: "answer" 450x, "user" 300x, "tool" 150x
.id  number, 900x, all different, such as 0
select(.type == "answer").message  object, 450x; holds: .id .model .tokens
select(.type == "user").text  string, 300x, all different, such as "question 0"
select(.type == "tool").call  string, 150x, all different, such as "msg_0000"
select(.type == "tool").tool  string, 150x: "Read" 56x, "Bash" 49x, "Grep" 45x
select(.type == "tool").ms  number, 150x, 148 different, such as 4190
select(.type == "tool").error  null 128x or string 22x, 150x: null 128x, "timed out" 22x
select(.type == "answer").message.id  string, 450x, 300 different, such as "msg_0000"
select(.type == "answer").message.model  string, 450x: "small" 234x, "large" 216x
select(.type == "answer").message.tokens  number, 450x, all different, such as 6
```

The outline covers the whole file and not a sample. A log of 1 GB takes about 7 seconds and 14 MB of memory. YAML and TOML files are read as a whole, which takes more memory, so the limit for them is 256 MB, and for YAML also 40 million keys and values.

Numbers stand as they are in the file, also an ID with 19 digits or `1e-7`. A text stands as JSON, so `"\u00e9"` in the file is `"é"` in the outline.

The paths are in the language of `jq` and yq. `[]` stands for all items of a list. Nine things differ there:

- A step into values of several types carries a `?`, as in `.items[]?.name?`. Without it, `jq` 1.7 ends with an error wherever the step does not fit the type, and yq 4.55.1 where a name or a `select(...)` goes into a list. A step into a null carries none, because both give null there, and a `select(...)` carries it on its field, as in `select(.type? == "user")`, because yq reads none behind `select(...)`. If the field has several names and one before the last holds a list, the path still ends with an error, in `jq` also if it holds a plain value.
- `[]` carries a `?` as well where both tools give a null of their own, which they do for a name that an object has not, and for an item behind the end of a list. `jq` iterates no null. If one object has a key twice and another lacks it, a `[]` behind that key carries no `?` where the key is part of the `key_path`. An item counted from the end, such as `.a[-2]`, ends with an error in yq 4.55.1 if the list is too short, also with a `?`. So does a name such as `.a["-1"]`, which yq reads as such an item.
- yq reads a number in quotes, as in `.a["2"]`, also as the place of an item if `.a` is a list. Every step behind it carries a `?` if lists stand there.
- yq reads `*` and `?` in a key as wildcards, also in quotes, so such a path can give more than one value there. Every step behind it carries a `?`.
- yq compares the value in `select(...)` with how a value is written, whatever its type, and reads `*` and `?` in it as wildcards too. So `select(.t == 1)` also finds the text `"1"` there, and every step behind it carries a `?` if the file has both. `select(.t == true)` does not find `True`, but `select(.t == "True")` does, and no step behind that carries a `?` for it. Only `null` finds a null.
- In yq 4.55.1, `select(.t == 17)` does not find a record whose `t` is an alias of 17, such as `*v`. The outline counts it.
- In yq, `select(.type? == null)` also finds the lists and plain values beside the objects. The outline counts only the objects.
- yq names other types than `jq`: `select(.type | type == "object")` needs `"!!map"` there, and `"array"` is `"!!seq"`.
- If a list and an object stand at the same path, or an object has both fields and names that are data, `[]` gives more in `jq` and yq than the outline counts. The line then says so, and every step behind that `[]` carries a `?`, because the outline does not count there what the fields hold.

#### Kinds

Records of a log often have a field that says what they are, such as `type`. If one splits them into groups with different fields, the outline describes each group, a kind, separately. Records without the field are the kind `null`. If the value takes more than 256 bytes in the file, the outline counts the record but does not describe it. It says that its choice of the field is a guess. To choose another field, name it in `kinds_by`. With a `key_path`, `kinds_by` counts for the objects at that path.

In JSON and TOML, the numbers `1`, `1.0`, and `1e0` are one kind, as in `jq`. Another notation in TOML, such as `0x1F`, stays a kind of its own. In YAML, `1`, `1.0`, and `1e0` are three kinds, as in yq. The path of a YAML number has quotes if yq may refuse it without them, as in `select(.mode == "0o644")`. yq finds the number with them.

If the records with the same ID repeat other fields, such as the cost of one request on several lines, the outline says so, because a sum over the records counts them more than once.

#### Names that are data

Some objects have names that are data, such as IDs or the versions of a package. The outline then describes all their values together, at the path with `[]`, and says how many names there are. With the path of such an object as `key_path`, it lists them all.

#### Pages

A page has less than 10,000 characters. `pages` says how many there are, and no path is left out. Instead of the next page, you can ask for a part: each path at the start of a line is also a `key_path`.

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
- A `?` behind a step, as the outline writes it, is read and says nothing about which values fit, so every path of an outline is a key path.

### Faults in a file

| What the file has                                             | What `data` does                                                        |
| ------------------------------------------------------------- | ----------------------------------------------------------------------- |
| A line in JSON Lines that cannot be read                      | Leaves it out, and names it in the `advisory`                           |
| One JSON value on each line, in a file that ends in `.json`   | Reads it as JSON Lines, and says so in the `advisory`                   |
| A key that is twice in one object                             | Describes both values, and names the key and the line in the `advisory` |
| A list or an object as a key in YAML, such as `{{ name }}: 1` | Describes the rest, and says so in the `advisory`                       |
| YAML that is not indented enough for YAML 1.2                 | Reads it, and names the lines in the `advisory`                         |
| A `<<` in YAML whose value is no object and no list of them   | Describes it as a key, and names the lines in the `advisory`            |
| A form that TOML 1.1 allows and TOML 1.0 does not             | Reads it, and names the form and the lines in the `advisory`            |
| An alias in YAML without its anchor, or inside its own value  | Gives an error that names the alias                                     |
| Anything else that its format does not allow                  | Gives an error with the line and the column                             |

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

### Systems with the program

`jyt-core` reads the files and checks them. The packages contain it for a 64-bit Python on Linux and macOS 15 or newer, both for x86_64 and ARM, and on Windows for x86_64. A package that you build from the repository has it only at the commit of a release, or after `scripts/build_core.sh`. Without the program, a call that has to read a file ends with an error that says that it is missing.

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

| Parameter        | Type    | Meaning                                                                                                                                                                           |
| ---------------- | ------- | --------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `schema_url`     | string  | Checks against this schema, for this call only. Not together with a path.                                                                                                         |
| `schema_path`    | string  | Checks against this schema file, for this call only                                                                                                                               |
| `document_index` | integer | Checks one YAML document, from 0. If the file has several, the result for the file is then `not checked` at best. With `schema_path`, each document can have a schema of its own. |

Without a schema in the call, the server [finds the schema of the file](schema-choice.md).

A JSON Lines file is checked line by line and can have any size. Other files are checked as a whole, up to 256 MB. Above that, a file is `not checked`, and a YAML or TOML file is not read either. Then `note` says so, and the reply has no `parses`.

The reply keeps two results apart:

| Field                          | Meaning                                                                                                                                                                                                                                                                                    |
| ------------------------------ | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------ |
| `parses`                       | `true` or `false`. It is not there if nobody read the whole file, because of its size or the time                                                                                                                                                                                          |
| `parse_error`                  | Why the file does not parse. It names the line and the column of a mistake in the form, and the line of most keys that are there twice in one object                                                                                                                                       |
| `schema_check`                 | `valid`, `invalid`, or `not checked`                                                                                                                                                                                                                                                       |
| `note`                         | What is odd about the file, although it parses: [comments or trailing commas](#json-with-comments) in a `.json` file, a key that is twice in one JSON object, or YAML or TOML that other programs can refuse. It does not change the two results.                                          |
| `schema_message`               | What is wrong, and what was not checked, with the reason. For an implied schema, also [what links it to the file](schema-choice.md#what-a-message-says-about-an-implied-schema)                                                                                                            |
| `schema_info`                  | The [schema that was used](#schema_info)                                                                                                                                                                                                                                                   |
| `not_searched`                 | Only for an implied schema: the lists of schemas that could not be loaded, each with the reason. They can have another schema for the file.                                                                                                                                                |
| `unknown_keys`                 | The keys that this server does not know, for each [side file](schema-choice.md#schemas-in-other-repositories) that has some. Only if there is one                                                                                                                                          |
| `catalogs_not_trusted`         | The catalogs of [other users of the computer](schema-choice.md#project-schema-associations) that do not count unless a side file names them, each with the reason. Only if there is one                                                                                                    |
| `catalogs_not_read`            | Shared catalogs that could [say where the schema is](schema-choice.md#sources-where-the-schemas-with-an-address-are), and folders of shared catalogs that could have it, if they could not be read, each with the reason. Only if there is one                                             |
| `outside_the_project`          | The address of the schema, if [something outside the project](schema-choice.md#the-order) assigns it to the file, with what that is: `saved for this file` for a user schema association, or else the catalog that has it. The command [`check`](commit-hook.md) leaves the assignment out |
| `copies_only_on_this_computer` | The [local copy](schema-choice.md#what-a-reply-says-about-a-copy) that gave the schema its content, with the address of the schema, if only this computer has the copy. The command [`check`](commit-hook.md) leaves the copy out                                                          |
| `copies_from_cache_dirs`       | The same for a copy in a directory from [`MCP_SCHEMA_CACHE_DIRS`](environment-variables.md#formats-and-schemas), which `check` uses too                                                                                                                                                    |
| `schema_file`                  | The file with the schema                                                                                                                                                                                                                                                                   |
| `schemas_found`                | Only if no single schema fits: how many do, `0` or more than one                                                                                                                                                                                                                           |

- `valid` means that the file fits its schema. If a part of the file was not checked, and the rest is right, the result is `not checked`.
- If a shared catalog cannot be used, `schema_info` has its address, and `named_by` is the side file that names it.
- If a side file lets [no implied schema](schema-choice.md#explicit-only-files-that-get-no-implied-schema) count for the file, and the file has no explicit one, `schema_message` names the side file and the pattern.
- For the [side file](schema-choice.md#schemas-in-other-repositories) itself, `schema_info` has the schema of the server, and `schema_message` lists the catalogs and folders that it names and that could not be read.
- A file with several documents is `invalid` if one document is. An [empty document](#several-yaml-documents) is counted, and not checked.
- `schema_message` has one sentence for each fault: the line, the key path, what stands there, and what the schema takes there, such as `Line 4: .server.port is "80", and the schema takes a whole number.` It shows up to 3 faults of the same kind and up to 20 sentences, with 3,000 characters in all, and then says how many more there are. If more than 20 would be needed, each rule that the file breaks has one sentence there before another rule has its second one.
- Names that an object has and the schema does not allow come in one sentence, such as `Line 2: .server has "prot" and "hots", which the schema does not allow: it takes only "port" and "host".` Names that the schema requires and that are missing do, too.
- If the schema allows several forms for a value (`anyOf` or `oneOf`) and the value fits none, the message says what is wrong with the form that is closest. `the closest of 3 forms in the schema` marks this as a guess: with a name added, removed, or changed inside the value, another form could fit it. Without these words, each other form asks for the same, or takes no value of this kind, such as a form for another type. If the value itself is wrong, and not a part of it, the message names what the forms for other types take too, such as `.build.jobs is "4", and the schema takes "default" or a whole number.` If all forms ask for the same kind of thing, the message says so once, such as `.steps[0] has none of "uses" and "run", and the schema requires one of them.`
- The check follows the version of JSON Schema that the schema names in `$schema`: draft 4, draft 6, draft 7, 2019-09, or 2020-12. Without a name, it is 2020-12. If `$schema` names another schema for schemas, the server downloads that one too, and takes the version from its `$vocabulary`. If it cannot be downloaded, has no `$vocabulary`, or asks for a vocabulary that the server does not know, the file is `not checked`, and the message has the reason.
- The check ignores `format`, except for [dates in TOML](#dates-without-quotes).
- If the schema links to others on the web, the server first downloads them all, with those that they link to. Only then does it open the file to check it. If a schema cannot be downloaded or breaks the rules of JSON Schema, and the file needs it, that part of the file is `not checked`, and the message has the reason. A link to a file on the computer is not followed.
- A check uses at most 5,000 linked schemas. If the schema leads to more, what needs the others is `not checked`.
- A call ends after about 50 seconds. If the linked schemas are not all there by then, the message says so, and the next call goes on with the rest. If the program needs longer for the file, the file is `not checked`. If the check of a file takes too many steps, such as with forms inside forms of the schema, the message has the faults that were found until then, and says what was not checked.

#### Dates without quotes

TOML has a date type, and JSON Schema has none. The result depends on what the schema wants for a value such as `released = 2024-01-02`:

| File | The schema wants                                      | `schema_check`                                                    |
| ---- | ----------------------------------------------------- | ----------------------------------------------------------------- |
| TOML | Text                                                  | `not checked`                                                     |
| TOML | Text with the `format` `date`, `date-time`, or `time` | `valid` if the value is of that kind, and otherwise `not checked` |
| YAML | Text                                                  | The check of the text as it is in the file                        |
| Both | A number, object, list, or boolean                    | `invalid`                                                         |

#### YAML tags

A value with a tag that YAML does not define, such as `!Ref Name` or `!include x.yaml`, can stand for anything, so `validate` does not judge it:

- The file is `valid` if it fits whatever these values stand for. Otherwise, it is `not checked`, and the message names a value with each tag.
- If the rest of the file has an error, the file is `invalid`. The message also names the values that were not checked.
- A mistake in a tagged value is not found, such as `!Ref` where the schema wants an object.
- A value with a tag that YAML defines, such as `!!binary` or `!!set`, is checked.
- A tag on a key is dropped.

#### Keys that are an object or a list

A key in YAML can itself be an object or a list. The `{{ name }}: 1` of a template is one if it has no quotes. JSON has no such keys, and programs that read such a file give them different names or refuse it, so `validate` does not judge what depends on that name:

- The file is `not checked` if a rule needs the name, such as `properties` for the value behind this key, or `required` for a name that no other key has. The message names the object with the key.
- Rules that do not need the name are checked, such as those for the values behind the other keys, for the type of the object, and for the number of its keys.
- In quotes, as in `"{{ name }}": 1`, the key is the text that stands in the file, and every rule is checked.

#### Keys that are there twice

- In JSON, both values are checked, and `note` names the key and the line. So the file is also `invalid` if only the first value does not fit, although many programs read only the last one.
- In YAML, the file does not parse, and both values are still checked. A second `<<` in one object counts too. `1` and `"1"` are two keys, and so are `{{ a }}` and `{{ b }}`.
- In TOML, the file does not parse, and nothing of it is checked.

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

With a file alone, `find` reads the [other Git repositories](schema-choice.md#schemas-in-other-repositories) that count for that file. With a folder, or with a `file_path` and words, it reads all that the side files bring in, in the project and [outside it](schema-choice.md#folders-outside-the-project). So does `associate` with a name. With words alone, it reads what the side file in your home folder brings in. If an entry names a schema in a repository by a tag or a branch, `find` does not ask for it unless the file has that schema. Its `url` then keeps the tag or branch in place of a commit, and an association with that `url` follows new versions.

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

The server downloads a catalog again if its copy is more than 24 hours old. To load all catalogs and schemas again at once, use [`refresh`](#refresh). To load only this one, add it again under the same name. The address that `list` shows is enough for that, and the saved copy counts until the new one is there. If that fails, `message` says so.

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

`refresh` fetches new versions of all schemas, schema catalogs, and shared catalogs that the server saved on this computer with their addresses. [Get new versions now](schema-choice.md#get-new-versions-now) says what it leaves out, and has a command that fetches the same versions.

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

If a check could not fetch an address, a running server waits up to a minute before it asks for that address again. `refresh` ends this wait in the server that gets the call, also for an address of which nothing is saved.

### `list`

```json
{
  "action": "list"
}
```

The reply has the settings in `config`. To see schemas, use [`find`](#find). The web address of a catalog is shown without its login and query, which can hold a token. The server keeps the whole address.

## JSON with comments

The server reads comments and trailing commas in every JSON file. Other programs differ. Python's `json` module, `check-jsonschema`, and yq refuse them.

If a file whose name ends in `.json` has them, `validate` adds a `note`. The note names the line of the first comment and the line of the first trailing comma. It lists these choices and recommends none of them:

- Record in `.gitattributes` that they are intended. The note says what to add or change there, and that turns the note off for this file. Outside a Git repository, the note leaves this choice out.
- Rename the file to `.jsonc`.
- Take them out.

`validate` adds no `note` in these cases:

- `git check-attr linguist-language` prints `JSON-with-Comments` or `jsonc` for the file, in capital or small letters. You do not have to commit `.gitattributes` first.
- The schema of the file allows them, at its top or in its `allOf`. `allowComments: true` allows comments. `allowTrailingCommas: true` and `allowsTrailingCommas: true` allow trailing commas.
- The file does not parse. `parse_error` gives the reason.

The [check after each edit](after-edit-check.md) sends the same note once, when an edit brings the first comment or the first trailing comma into a file. It leaves out what the file already had at its last check, or in the last Git commit if the file could be parsed there.

## JSON Lines

A `.jsonl` or `.ndjson` file, such as a log, has one JSON value on each line. Blank lines are allowed.

- The outline of `data` describes the [kinds](#kinds) of lines.
- If some lines are not JSON, such as a last line that is cut off, `data` uses the others. The `advisory` names the first five that it left out, and counts the rest.
- `document_index` does not work with these files.

`validate` checks each line against the one schema of the file:

- It says how many lines do not fit, and shows up to 3 lines with the same kind of fault.
- It counts lines from 1, and it counts blank lines.
- If some lines are not JSON, `parses` is `false` and `parse_error` names them. The other lines are still checked.
- A `$schema` key in a line belongs to the data of that line, and does not choose the schema of the file. A [project schema association](schema-choice.md#project-schema-associations) with the pattern `logs/*.jsonl` does.

If the lines have several shapes, give each shape a constant in its option of `oneOf`, such as `"type": {"const": "user"}`. An error then names the wrong value in the option that the line is meant for.

## Long numbers

The server never rounds a number. An outline shows it as it is in the file, and `validate` compares an ID with 19 digits, or `0.1` with `multipleOf: 0.01`, as it is written.

A TOML file with an integer that needs more than 64 bits does not parse.

## Prompts and skills

Two prompts set up a project. In both, the agent recommends, asks you, and writes only what you choose. A third one is for a single file without a schema:

| Prompt              | What it sets up                                                                                                                                                | When to run it                                            |
| ------------------- | -------------------------------------------------------------------------------------------------------------------------------------------------------------- | --------------------------------------------------------- |
| `setup_jyt`         | Schemas, files to leave out, the [check before a commit](commit-hook.md), the [check in CI](ci-check.md), and the [check after each edit](after-edit-check.md) | Once for each project                                     |
| `setup_schemas`     | Only the schemas: the agent looks for one for each data file that has none, or offers to write it if none exists, and writes the schema associations           | After you add data files, or when a schema no longer fits |
| `convert_to_schema` | A schema that the agent writes for the file in `file_path`, connected so that `validate` checks the file with it                                               | When no schema exists, such as for a format of your own   |

Each prompt gives the agent the text of a skill. `setup_jyt` gives both skills, and `convert_to_schema` gives `setup-schemas`. Clients can read the skills as resources, such as `skill://setup-jyt/SKILL.md` and `skill://setup-schemas/SKILL.md`. The resource `_manifest` in the same place lists the files of a skill, with the size and hash of each.

Clients that support the Skills extension of MCP can also find them with `skills/list`.

Two more prompts take a `file_path`: `explain_config` and `suggest_improvements`.
