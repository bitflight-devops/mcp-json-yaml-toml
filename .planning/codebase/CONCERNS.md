# Codebase Concerns

Open concerns only. Remove an entry when it is resolved. Planned validation and
logging work is in `../ROADMAP.md`.

## File access is not restricted

Tools read and write any path the process can. The server is meant to run locally for
one user. Add an allowlist of directories before exposing it to a network.

## Schema cache has no size limit

Each schema URL adds one file to `~/.cache/mcp-json-yaml-toml/schemas`, and nothing
removes old ones. Files are small, so this matters only with thousands of URLs.

## Merging to YAML drops custom tags

`data_merge` loads files as plain data, so `!Ref Name` becomes `Name` in YAML output.
Edits with `data` keep tags.

## Sharing a new duplicate restyles the whole YAML file

When an edit adds a duplicate to a file that uses anchors, `yaml_optimizer.py` writes
the file again from plain data. Values stay equal, but anchor names and quoting change.
Files with comments or tags are never rewritten.

## Some tests call private methods

`test_schemas.py` calls `SchemaManager._fetch_from_ide_cache` directly. Prefer testing
through the tools, as `test_schema_validation.py` does.
