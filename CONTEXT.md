# MCP JSON/YAML/TOML

The server reads data files and checks them against JSON schemas. These words keep apart
the things that decide which schema a file has, and what a check of it found.

## Language

**Data file**:
A `.json`, `.jsonc`, `.jsonl`, `.ndjson`, `.yaml`, `.yml` or `.toml` file: content,
records, test data and settings alike.

**Schema association**:
A rule that says which schema a data file has.
_Avoid_: schema map, map, assignment, saved choice

**Project schema association**:
An entry in the project's `.schemas/catalog.json` or in a shared catalog, which everyone who works on the project shares.
_Avoid_: the project's map, schema map

**Shared catalog**:
A `catalog.json` in a folder of the project's `.schemas`, copied from a repository whose schemas several projects use.
_Avoid_: department map, global catalog

**User schema association**:
A schema association that is saved on one machine, with the `data_schema` action
`associate`.
_Avoid_: saved choice, user assignment

**Guess**:
A schema that only a data file's name suggests, from an editor extension or
SchemaStore.org. It can belong to another tool.

**Valid**:
A schema checked the whole data file, and nothing in it breaks the schema.

**Invalid**:
A schema checked the data file, and something in it breaks the schema.

**Not checked**:
No schema checked the whole data file: it cannot be parsed, it has no schema, several fit
it equally, its schema could not be used, or only a part of it was checked.
