---
name: schema-checks
description: Check a JSON, YAML or TOML file against its schema, or see the layout of a big one, with one call. Use when you read or change such a file, or to set up schema checks for a project.
---

- After you change a file, call `data_schema` with the action `validate`. It finds the schema by itself and lists wrong keys and values.
- If it says that no schema was used, search with the action `find`, then pass the right URL as `schema_url` to `validate`. The action `associate` saves it for the file.
- For the layout of a big file, call `data` with `return_type="keys"`.
- Tell the user if a file could not be checked.

To give a project's files their schemas once, so that later edits are checked, follow [Set up schema checks](playbooks/set-up.md).
