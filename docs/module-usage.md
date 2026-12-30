# Why the server has these dependencies

Each dependency does something that yq and the standard library of Python do not do, or do wrong. [`pyproject.toml`](../pyproject.toml) has the versions.

| Dependency           | Why the server has it                                                                                                                    |
| -------------------- | ---------------------------------------------------------------------------------------------------------------------------------------- |
| `yq`                 | Runs the expressions of `data_query`, converts between formats, and reads and writes all YAML. It is a program and not a Python package. |
| `fastmcp`            | Speaks the Model Context Protocol with the client.                                                                                       |
| `jsonschema`         | Checks data against a JSON schema. `referencing`, which comes with it, finds the schemas that a schema links to.                         |
| `httpx`              | Downloads schemas, schema catalogs, and yq.                                                                                              |
| `tomlkit`            | Writes TOML. It also reads TOML for the schema check, because it knows TOML 1.1 and the `tomllib` module of Python before 3.15 does not. |
| `deepdiff`           | Compares two files for `data_diff`.                                                                                                      |
| `json-strong-typing` | Turns a schema catalog and the saved settings into Python objects, and refuses data with another shape.                                  |
| `portalocker`        | Lets one server at a time download yq or save settings, when several servers share a home folder.                                        |
| `loguru`             | Writes the log file, one JSON object for each line.                                                                                      |

## TOML

yq reads TOML, but its writer has three faults. It drops nulls. It writes `1.0` as `1` when the data comes from JSON. It writes control characters in a form that TOML does not allow. So `tomlkit` writes TOML.

`tomlkit` accepts text that other programs refuse, such as a table that an earlier key already filled. So `tomllib` decides whether a file is TOML.

## YAML

The server has no YAML library. It used `ruamel.yaml` up to version 0.11.0. That library parses in Python, which was slow for large files, and it rejected some YAML that yq accepts.

We compared five compiled libraries with yq in December 2026. [Issue #92](https://github.com/bitflight-devops/mcp-json-yaml-toml/issues/92) has the test.

| Package            | Why we did not choose it                                                                                                                  |
| ------------------ | ----------------------------------------------------------------------------------------------------------------------------------------- |
| `py-yaml12` 0.2.1  | It does not resolve merge keys and dates, rounds large integers, and changes keys such as `01234`.                                        |
| `yaml-rs` 0.1.6    | It does not resolve merge keys, and it treats the keys `1` and `true` as the same key.                                                    |
| `ryaml` 0.6.0      | It rejects custom tags, `=`, and impossible dates. It also changes keys such as `01234`.                                                  |
| `pyyaml` 6.0.5     | By default, it has the same faults as `ryaml`. With its C parser and about 50 lines of our own rules for types, it reads YAML as yq does. |
| `rapidyaml` 0.15.2 | Its JSON output does not resolve aliases and merge keys. It has no build for Python 3.15.                                                 |

If yq no longer does what the server needs, `pyyaml` with those rules is the next choice.

yq has faults of its own when it turns YAML into JSON. It writes dates as text and fails on infinity. `yaml_utils.py` marks those values first and restores their types afterward. It also refuses four kinds of YAML that yq accepts:

- A list or a mapping as a key. yq writes such a key to JSON as an empty string.
- A value that contains itself. yq cuts it off after a few levels.
- Aliases that stand for more than 1,000,000 values. In a test, yq reached its limit of 30 seconds before it wrote that many.
- A repeated key. JSON readers use one of the values and drop the other.
