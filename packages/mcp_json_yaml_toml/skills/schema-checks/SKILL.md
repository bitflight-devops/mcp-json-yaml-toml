---
name: schema-checks
description: Schema checks on every read and edit of a JSON, YAML or TOML file. Use before you first read or change one in a session, such as package.json, a CI workflow or pyproject.toml, and when a result says "The schema for this file could not be used", "No schema matches", "only a guess" or "schemas fit this file equally".
---

# Schema checks

Make the schema check part of each read and edit of a JSON, YAML or TOML file. A file is **checked** only when a result shows it.

## Which call checks

- Read a file → no read checks it, whichever tool you use. Send `data_schema` with the action `validate` in the same turn as the read.
- Change a file, with your own edit tool, a script, `data_convert` or `data_merge` → send `data_schema` with the action `validate` for the file you wrote.

## Is it checked?

- After `validate`: yes, if `schema_validated` is `true`, or `schema_message` lists errors in the file. Fix those and `validate` again, since they can hide others. For several YAML documents, read each message in `document_results`. `overall_valid` is also `true` for a file that nothing checked.
- `message` or `schema_message` says that the schema is `only a guess`: decide whether it is right for this file, from its content and folder. If it is, fix the errors. If not, choose another one.
- `schemas fit this file equally`: nothing checked the file. If one of the listed schemas is right, choose it. If none is, say so to the user.
- `No schema matches this file's name`: decide from its content which tool or format it is for. If that is a published one, call `data_schema` with the action `find` and its name as `schema_name`, and choose the schema that is for this kind of file. If it is the project's own format, or `find` lists no schema for it, tell the user that the file is not checked.

To choose a schema, pass its URL as `schema_url` in the next `validate`. If you are sure of it, save it for the file with the action `associate`. Its errors no longer say that it is a guess, so do not choose one that you only suppose is right.

You are done when each file you read or changed is checked, or you have told the user which file is not, and why.

## Playbooks

Open a playbook only when its case comes up.

- A result says `The schema for this file could not be used` → [Unusable schema](playbooks/unusable-schema.md)
