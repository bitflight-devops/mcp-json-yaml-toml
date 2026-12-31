# Why the server has each dependency

Each dependency of the server does something that yq and the Python standard library do not do, or do wrong. [`pyproject.toml`](../pyproject.toml) has the versions of the Python packages. [The yq program that the server runs](yq-wrapper.md) has the version of yq.

| Dependency           | Why the server has it                                                                                                                                                                                                                  |
| -------------------- | -------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `yq`                 | Runs the expressions of `data_query`, converts between formats, and reads and writes all YAML. It is a program and not a Python package.                                                                                               |
| `fastmcp`            | Speaks the Model Context Protocol with the client.                                                                                                                                                                                     |
| `jsonschema`         | Checks data against a JSON schema. `referencing`, which comes with it, finds the schemas that a schema links to.                                                                                                                       |
| `attrs`              | Reads the fields of a `jsonschema` validator, so that the server can copy it with rules that can also answer "it depends on the value". The check of [dates in TOML and tags in YAML](research/uncertain-values.md) needs these rules. |
| `jsonschema-rs`      | Checks data against a JSON schema first, because it is much faster than `jsonschema`.                                                                                                                                                  |
| `httpx`              | Downloads schemas, schema catalogs, and yq.                                                                                                                                                                                            |
| `tomli`              | Reads TOML for queries. It is the library that Python's `tomllib` comes from, and it reads TOML 1.1 on every Python. `tomllib` does so only from Python 3.15 on.                                                                       |
| `tomlkit`            | Reads TOML for the schema check. It also writes TOML, so the server needs no second library, such as `tomli-w`.                                                                                                                        |
| `deepdiff`           | Compares two files for `data_diff`.                                                                                                                                                                                                    |
| `json-strong-typing` | Turns a schema catalog and the saved settings into Python objects, and refuses data with another shape.                                                                                                                                |
| `portalocker`        | Lets one server at a time download yq or save settings, when several servers share a home folder.                                                                                                                                      |
| `loguru`             | Writes the log file, one JSON object for each line.                                                                                                                                                                                    |

## Why two libraries check schemas

`jsonschema-rs` is written in Rust and checks the data first. If it says that the data fits, the check ends. `jsonschema` checks everything else and explains the errors.

The two libraries do not agree on every schema, so `services/first_check.py` keeps their results the same:

- For `pattern`, `jsonschema-rs` calls the code of `jsonschema`. For `multipleOf` and `uniqueItems`, it calls rules of our own.
- What the two may read differently goes only to `jsonschema`. Examples are a link to another file, `unevaluatedProperties`, dates, and data with more than 24 levels.

A new minor version of `jsonschema-rs` can change results. Before you allow one, run the [scripts that compare the results](https://github.com/bitflight-devops/mcp-json-yaml-toml/tree/b90f32f949d369d8e3eedb3767a72f51b108f81b/research-evidence/first-check).

## Why the server checks the TOML that yq writes

yq can change data when it writes TOML:

- It drops a null, or writes it as `""` in a list.
- It writes `1.0` as `1` when the data comes from JSON.
- It writes most control characters in a form such as `\x01`, which TOML has allowed only since version 1.1.
- It can write a new key into the wrong table. After a list such as `authors = [{ name = "A" }]`, a new top-level key `license` becomes a key of the author.

The expression `.` returns a TOML file unchanged. For any other result that is a table, the server also writes it with `tomlkit`. If the file is TOML and Python's `tomllib` reads the same data from both outputs, the server returns the one from yq, because it keeps the comments. Otherwise it returns the one from `tomlkit`. From Python 3.15 on, `tomllib` reads `\x01` too, so the output from yq can contain it.

TOML has no null. If the result of `data_query` is a table that holds one, a call with `output_format: "toml"` ends in an error. A call without an `output_format` returns JSON.

## Why yq does not read the values of TOML

yq v4.55.1 can lose values when it reads TOML, without an error:

- It reads a key with `*` or `?` as a pattern. In a table with `"tests/a.py" = 1` and then `"tests/*" = 2`, `tests/a.py` becomes 2 and `tests/*` is gone.
- Of the keys `a.b` and `a.c` in an inline table, such as `{ a.b = 1, a.c = 2 }`, only the last one stays.
- It drops a key that is `<<`.

It also refuses some valid files, such as one that has `0b11` or a date or time without a time zone.

So `tomli` reads the file, and yq gets its data as YAML from `toml_as_yaml` in `backends/yq.py`. That YAML has no comments. For a result in TOML, yq reads the file too, and the server uses that output only if it holds the same data, as described above.

`tomli` cuts a fraction of a second to six digits. If a file has a time with a fraction or with `+00:00`, `load_toml` therefore takes the text of its dates and times from the file.

For the schema check, `tomlkit` alone reads the data. It accepts some faults that other programs refuse, such as a table that an earlier key already filled. So the server also reads the file with `tomllib`, which finds them. Before Python 3.15, `tomllib` does not know TOML 1.1. There, the server uses only what `tomllib` says about repeated keys and about characters that TOML does not allow. For all other faults, it relies on `tomlkit`. `tomllib` stops at the first TOML 1.1 syntax, so the server misses a table that is filled twice after it.

## Why yq reads and writes YAML

The server has no YAML library. Version 0.11.0 of the server was the last one with `ruamel.yaml`. That library parses in Python, which was slow for large files, and it rejected some YAML that yq accepts.

We compared five compiled libraries with yq in December 2026. [Issue #92](https://github.com/bitflight-devops/mcp-json-yaml-toml/issues/92) has the test.

| Package            | Why we did not choose it                                                                                                                  |
| ------------------ | ----------------------------------------------------------------------------------------------------------------------------------------- |
| `py-yaml12` 0.2.1  | It does not resolve merge keys and dates, rounds large integers, and changes keys such as `01234`.                                        |
| `yaml-rs` 0.1.6    | It does not resolve merge keys, and it treats the keys `1` and `true` as the same key.                                                    |
| `ryaml` 0.6.0      | It rejects custom tags, `=`, and impossible dates. It also changes keys such as `01234`.                                                  |
| `pyyaml` 6.0.5     | By default, it has the same faults as `ryaml`. With its C parser and about 50 lines of our own rules for types, it reads YAML as yq does. |
| `rapidyaml` 0.15.2 | Its JSON output does not resolve aliases and merge keys. It has no build for Python 3.15.                                                 |

If yq no longer does what the server needs, `pyyaml` with those rules is the next choice.

yq has faults of its own when it turns YAML into JSON. It writes dates as text, and it fails on infinity and NaN. When the server itself needs the data, as for the schema check and for `data_diff`, `yaml_utils.py` marks those values first and restores their types afterward. `data_query` does not do that for JSON output, so there a date is text and infinity is an error.

When `yaml_utils.py` loads YAML, it also refuses six kinds that yq accepts:

- A list or a mapping as a key. yq writes such a key to JSON as an empty string.
- A value that contains itself. yq cuts it off after a few levels.
- An alias whose anchor is in an earlier document of the file. yq uses that anchor, although YAML does not allow it.
- Aliases that stand for more than 1,000,000 values. In a test, yq did not write that many within 30 seconds, the limit that the server sets.
- A repeated key. JSON readers use one of the values and drop the other.
- Two merge keys (`<<`) in one mapping. yq merges both.
