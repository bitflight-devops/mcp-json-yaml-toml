---
name: set-up-schemas
description: Set up schema checks for a project. Assign a schema to each JSON, YAML and TOML config file that has none, so that `data_schema` checks every later edit.
---

# Set up schemas

A config file is **covered** when `data_schema` with the action `validate`, given only its path, checks it against the right schema.

1. `validate` every config file that git tracks. List each one that is not covered: no schema matches, several fit, or the guessed one is for another tool.

2. Find a schema for each listed file: one in the project, one from the action `find`, or one from the tool's documentation. Try it with `validate` and `schema_url`. A format of the project itself can have none.

3. Assign it.

   **In the file**, as a web address or a path from the file's folder:
   - YAML, first line: `# yaml-language-server: $schema=<schema>`
   - TOML, first line: `#:schema <schema>`
   - JSON, a key: `"$schema": "<schema>"`

   **In a map**, for several files of one kind, or JSON whose schema rejects the `$schema` key. The server finds the map at `.schemas/catalog.json` in the project's top folder. In it, `url` is a web address or a path from the `.schemas` folder, and `fileMatch` starts in the project's top folder:

   ```json
   {
     "schemas": [
       {
         "name": "Service settings",
         "url": "../contracts/settings.schema.json",
         "fileMatch": ["services/*/settings.json"]
       }
     ]
   }
   ```

4. `validate` every listed file again by its path alone. You are done when each one is covered, or has no published schema.

Report the schema of each listed file and where you assigned it, the files that have none, and the mistakes that the checks found, for the user to decide on.
