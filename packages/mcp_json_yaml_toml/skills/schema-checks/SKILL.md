---
name: schema-checks
description: Schema checks on every read and edit of a JSON, YAML or TOML file. Use before you first read or change one in a session, such as package.json, a CI workflow or pyproject.toml, and when a result says "The schema for this file could not be used".
---

# Schema checks

Make the schema check part of each read and edit of a JSON, YAML or TOML file. A file is **checked** only when a result shows it.

## Which call checks

- Change or remove a value → `data` with `set` or `delete`. It checks the whole file before it writes, and refuses a change that leaves the file invalid. You need no other call.
- Read a file → no read checks it, whichever tool you use. Send `data_schema` with the action `validate` in the same turn as the read.
- Write a file in any other way, such as your own edit tool, a script, `data_convert` or `data_merge` → `validate` the file you wrote.
- `data` refuses because of a value that you did not touch → the file had that error before. If you need several changes to make the file valid, make them together with your own edit tool, then `validate`.

## Is it checked?

- After `set` or `delete`: yes, if the result has `schema_info` and `message` does not say `Not validated`.
- After `validate`: yes, if `schema_validated` is `true`, or `schema_message` lists errors in the file. `overall_valid` is also `true` for a file that nothing checked.
- No schema found: if you know the file's schema, call `data_schema` with the action `associate` and its `schema_url`, then `validate`.

You are done when each file you read or changed is checked, or you have told the user which file is not, and why.

## Playbooks

Open a playbook only when its case comes up.

- A result says `The schema for this file could not be used` → [Unusable schema](playbooks/unusable-schema.md)
