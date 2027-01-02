# Why the server has each dependency

The outline and the check of a file come from [`jyt-core`](research/blood.md), which needs none of these. Each dependency does something that the Python standard library does not do, or does wrong. [`pyproject.toml`](../pyproject.toml) has their versions.

| Dependency           | Why the server has it                                                                                                                                                         |
| -------------------- | ----------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `fastmcp`            | Speaks the Model Context Protocol with the client.                                                                                                                            |
| `jsonschema`         | Checks the form of a [side file](schema-choice.md#schemas-in-other-repositories), which says where other schemas are.                                                         |
| `httpx`              | Downloads schemas and schema catalogs.                                                                                                                                        |
| `httpx2`             | Makes the downloads in `fetch.py`, a program for the service `Web` in `blood/`. To import it takes less time than `httpx`, and the caller waits for that. `mcp` needs it too. |
| `truststore`         | Lets `systems/macos.py` ask macOS whether it trusts a certificate, because Python does not read its keychains. No other system needs it.                                      |
| `certifi`            | Holds public CA certificates, for a computer without any, such as a small container.                                                                                          |
| `json-strong-typing` | Turns a schema catalog and the saved settings into Python objects, and refuses data with another shape.                                                                       |
| `portalocker`        | Lets one server at a time save settings or repair a copy of a Git repository, when several servers share a home folder.                                                       |
| `loguru`             | Writes the log file, one JSON object for each line.                                                                                                                           |

## Why yq does not read the values of TOML

yq v4.55.1 can lose values when it reads TOML, without an error:

- It reads a key with `*` or `?` as a pattern. In a table with `"tests/a.py" = 1` and then `"tests/*" = 2`, `tests/a.py` becomes 2 and `tests/*` is gone.
- Of the keys `a.b` and `a.c` in an inline table, such as `{ a.b = 1, a.c = 2 }`, only the last one stays.
- It drops a key that is `<<`.

It also refuses some valid files, such as one that has `0b11` or a date or time without a time zone.

So agents read TOML with `tomllib` of Python.
