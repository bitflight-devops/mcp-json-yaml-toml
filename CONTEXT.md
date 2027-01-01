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
An entry in the project's `.schemas/catalog.json`, which everyone who works on the
project shares.
_Avoid_: the project's map, schema map

**Shared catalog**:
A schema catalog in another Git repository that an entry of the project's catalog leads to. It can lead to further ones.
_Avoid_: schema repository, central catalog

**User schema association**:
A schema association that is saved on one machine, with the `data_schema` action
`associate`.
_Avoid_: saved choice, user assignment

**Explicit**:
What a schema is if somebody assigned it to the data file: in the call, in a user schema association, in the file, or in an entry of the project's catalog, a shared catalog, or a catalog that the user added.
_Avoid_: chosen

**Implied**:
What a schema is if only a pattern from SchemaStore.org or an editor extension links the data file to it. It can belong to another tool.
_Avoid_: guess, guessed

**Valid**:
A schema checked the whole data file, and nothing in it breaks the schema.

**Invalid**:
A schema checked the data file, and something in it breaks the schema.

**Not checked**:
No schema checked the whole data file: it cannot be parsed, it has no schema, several fit
it equally, its schema could not be used, or only a part of it was checked.
