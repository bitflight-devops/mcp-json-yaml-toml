# MCP JSON/YAML/TOML

The server reads data files and checks them against JSON schemas. These words keep apart
the things that decide which schema a file has, and what a check of it found.

## Language

**Data file**:
A `.json`, `.jsonc`, `.jsonl`, `.ndjson`, `.yaml`, `.yml` or `.toml` file: content,
records, test data and settings alike.

**Project**:
The Git repository that a data file is in. A submodule is a project of its own. Without a repository, it is all folders above the data file, except the home folder.

**Schema association**:
A rule that says which schema a data file has.
_Avoid_: schema map, map, assignment, saved choice

**Project schema association**:
A schema association in the project's `.schemas/catalog.json`, which everyone who works on
the project shares.
_Avoid_: the project's map, schema map

**Shared catalog**:
A schema catalog that the project's side file extends, usually one in another Git repository. It can extend further ones.
_Avoid_: schema repository, central catalog

**User schema association**:
A schema association that is saved on one machine, with the `data_schema` action
`associate`. It counts only where neither the data file nor the project names a schema.
_Avoid_: saved choice, user assignment

**Explicit**:
What a schema is if somebody assigned it to the data file: in the call, in the file, in a user schema association, or in an entry of any catalog but SchemaStore.org.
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

### The shape of a data file

**Outline**:
A summary of a data file: each label path with its types, its count, and a few of its values. For a log, it has a real record of each form in place of the paths. It describes what the file holds, not what a schema allows.
_Avoid_: map, collection, keys

**Key path**:
The way to one value in a data file, such as `users[0].role`.

**Label path**:
The way to all values that share it, such as `.users[].role`.

**Dictionary**:
An object whose keys are data, such as IDs, and whose entries are alike. An outline describes its entries together.
_Avoid_: map, collection

**Kind**:
The records of a data file that have the same value in one field, such as all lines of a log with `"type": "user"`. An outline describes each kind separately.
_Avoid_: shape, variant

**Form**:
The records of one kind that have the same fields, of which the same ones hold an object or a list. One or two fields that some of them lack make no form of their own. An outline shows a real record of each form.
_Avoid_: shape, variant, layout

### Where a schema comes from

**Schema catalog**:
A file with a list of schema associations, in the format of SchemaStore.org. It is not an
association itself.

**Side file**:
The file beside a schema catalog with what the format of SchemaStore.org has no place for:
which catalogs it extends, where its schemas are, whether it is a root, and for which data
files the public fallback does not count.

**Extends**:
What a catalog does when it names another one whose associations count where its own do not
fit. Two schemas are never merged.
_Avoid_: lead, include, delegate

**Source**:
Where a schema or a catalog is fetched from: a path, a Git repository at a version, or a
web address. An association says which schema, and its source says where that is. The
field `source` in a reply is something else: the kind of layer, such as `project`, `added`, or
`schemastore`.
_Avoid_: registry, index

**Layer**:
One place that can answer which schema a data file has, such as the file itself, the
project, or this computer.

**This computer**:
The layer outside the project, which somebody else with the same project need not have: the user schema associations, the catalogs in folders above the repository, the home catalog, and then the catalogs that the user added. It counts after the project and before the public fallback, and the command `check` leaves it out.
_Avoid_: local, user layer

**Local copy**:
A file on this computer that has the content of a schema's address. It links no file to the schema, so it is no layer.

**Precedence**:
The order in which the layers count. The first one that answers wins.
_Avoid_: priority

**Scope**:
Whom a layer applies to: one call, one computer, one project, every project that extends
it, or everybody.

**Root**:
A side file with `"root": true`, which ends the search in folders further up and in the home folder. What it extends still counts.

**Home catalog**:
The catalog in `.schemas` in the home folder of a user. It applies to all projects on that computer that have no root, and counts after every other folder.

**Public fallback**:
The layer that counts last and holds only implied schemas: from SchemaStore.org, and from the
extensions of an editor on this computer.
_Avoid_: default index

**Provenance**:
Which layer, catalog, and version a schema came from, and why the other layers did not
apply.
_Avoid_: origin

### Words for ideas that are not built

**Explicit source**:
A source that counts only for the files that name it, and never for an implied schema.

**Lockfile**:
A committed list of the exact version of each source, so that everyone on a project checks
with the same schemas.
