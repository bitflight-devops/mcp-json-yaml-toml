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
A schema association in the project's `.schemas/catalog.json`, which everyone who works on
the project shares.
_Avoid_: the project's map, schema map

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

### Where a schema comes from

**Schema catalog**:
A file with a list of schema associations and leads. It is not an association itself.

**Lead**:
An entry of a catalog that says in which other catalog to look for some data files. It
passes on the choice, and never merges two schemas.
_Avoid_: extends, include, delegate

**Source**:
Where a schema or a catalog is fetched from: a path, a Git repository at a version, or a
web address. An association says which schema, and its source says where that is. The
field `source` in a reply is something else: the kind of layer. There, `catalog` can be the
project, a catalog that a user added, or SchemaStore.org.
_Avoid_: registry, index

**Layer**:
One place that can answer which schema a data file has, such as the file itself, the
project, or this computer.

**Precedence**:
The order in which the layers count. The first one that answers wins.
_Avoid_: priority

**Scope**:
Whom a layer applies to: one call, one computer, one project, every project that leads to
it, or everybody.

**Root**:
The folder where the search for project catalogs ends: the top of the Git repository.

**Public fallback**:
The layer that counts last and holds only guesses: from SchemaStore.org, and from the
extensions of an editor on this computer.
_Avoid_: default index

**Provenance**:
Which layer, catalog, and version a schema came from, and why the other layers did not
apply.
_Avoid_: origin

### Words for ideas that are not built

**Explicit source**:
A source that counts only for the files that name it, and never through a guess.

**Lockfile**:
A committed list of the exact version of each source, so that everyone on a project checks
with the same schemas.
