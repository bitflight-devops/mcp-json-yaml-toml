---
name: schema-checks
description: Schema checks on every read and edit of a JSON, YAML or TOML file. Use before you first read or change one in a session, such as package.json, a CI workflow or pyproject.toml, and when a result says "The schema for this file could not be used", "only a guess" or "schemas fit this file equally".
---

# Schema checks

Make the schema check part of each read and edit of a JSON, YAML or TOML file. A file is **checked** only when a result shows it.

## Which call checks

- Change or remove a value → `data` with `set` or `delete`. Change many values → `data` with `edit` and one yq `expression`. It checks the result before it writes, and refuses a change that breaks the schema. If the schema is only a guess, it makes the change and lists the errors. You need no other call, except in two cases: with `document_index` it checks only that document, and a change to `$schema` is checked against the old schema. `validate` after those.
- Read a file → no read checks it, whichever tool you use. Send `data_schema` with the action `validate` in the same turn as the read.
- Write a file in any other way, such as your own edit tool, a script, `data_convert` or `data_merge` → `validate` the file you wrote.
- `data` refuses because of a value that you did not touch → the file had that error before, or your change made that value wrong. If you need several changes to make the file valid, make them together in one `edit`, such as `.a = 1 | del(.b)`.

## Is it checked?

- After `set`, `delete` or `edit`: yes, if `schema_info` is not `null` and `message` does not say `Not validated`.
- After `validate`: yes, if `schema_validated` is `true`, or `schema_message` lists errors in the file. Fix those and `validate` again, since they can hide others. For several YAML documents, read each message in `document_results`. `overall_valid` is also `true` for a file that nothing checked.
- `message` or `schema_message` says that the schema is `only a guess`: decide whether it is right for this file, from its content and folder. If it is, fix the errors. If not, choose another one.
- `schemas fit this file equally`: nothing checked the file. If one of the listed schemas is right, choose it. If none is, say so to the user.
- No schema found: if you know the file's schema, call `data_schema` with the action `associate` and its `schema_url`, then `validate`.

To choose a schema, pass its URL as `schema_url` in the next `set`, `delete`, `edit` or `validate`. If you are sure of it, save it for the file with the action `associate`. A chosen schema refuses edits that break it, so do not choose one that you only suppose is right.

You are done when each file you read or changed is checked, or you have told the user which file is not, and why.

## Playbooks

Open a playbook only when its case comes up.

- A result says `The schema for this file could not be used` → [Unusable schema](playbooks/unusable-schema.md)
