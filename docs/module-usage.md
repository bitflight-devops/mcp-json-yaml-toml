# Why the server has each dependency

The outline and the check of a file come from [`jyt-core`](research/blood.md), which needs none of these. Each dependency does something that the Python standard library does not do, or does wrong. [`pyproject.toml`](../pyproject.toml) has the versions of the Python packages. [The yq program that the server runs](yq-wrapper.md) has the version of yq.

| Dependency           | Why the server has it                                                                                                 |
| -------------------- | --------------------------------------------------------------------------------------------------------------------- |
| `yq`                 | Reads YAML for the check after an edit. It is a program and not a Python package.                                     |
| `fastmcp`            | Speaks the Model Context Protocol with the client.                                                                    |
| `jsonschema`         | Checks the form of a [side file](schema-choice.md#schemas-in-other-repositories), which says where other schemas are. |
| `httpx`              | Downloads schemas, schema catalogs, and yq.                                                                           |
| `truststore`         | Asks macOS whether it trusts a certificate, because Python does not read its keychains. No other system needs it.     |
| `certifi`            | Holds public CA certificates, for a computer without any, such as a small container.                                  |
| `json-strong-typing` | Turns a schema catalog and the saved settings into Python objects, and refuses data with another shape.               |
| `portalocker`        | Lets one server at a time download yq or save settings, when several servers share a home folder.                     |
| `loguru`             | Writes the log file, one JSON object for each line.                                                                   |

## Why yq does not read the values of TOML

yq v4.55.1 can lose values when it reads TOML, without an error:

- It reads a key with `*` or `?` as a pattern. In a table with `"tests/a.py" = 1` and then `"tests/*" = 2`, `tests/a.py` becomes 2 and `tests/*` is gone.
- Of the keys `a.b` and `a.c` in an inline table, such as `{ a.b = 1, a.c = 2 }`, only the last one stays.
- It drops a key that is `<<`.

It also refuses some valid files, such as one that has `0b11` or a date or time without a time zone.

So agents read TOML with `tomllib` of Python.

## Why yq reads YAML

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

yq has faults of its own when it turns YAML into JSON. It fails on infinity and NaN, and it drops tags. So `yaml_utils.py` marks those values first and restores them afterward.

When `yaml_utils.py` loads YAML, it also refuses six kinds that yq accepts:

- A list or a mapping as a key. yq writes such a key to JSON as an empty string.
- A value that contains itself. yq cuts it off after a few levels.
- An alias whose anchor is in an earlier document of the file. yq uses that anchor, although YAML does not allow it.
- Aliases that stand for more than 1,000,000 values. In a test, yq did not write that many within 30 seconds, the limit that the server sets.
- A repeated key. JSON readers use one of the values and drop the other.
- Two merge keys (`<<`) in one mapping. yq merges both.
