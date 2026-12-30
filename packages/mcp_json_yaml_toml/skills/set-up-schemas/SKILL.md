---
name: set-up-schemas
description: Give the JSON, YAML and TOML files of this project their schemas. Run it once per project, and again after you add a new kind of file.
disable-model-invocation: true
---

# Set up schemas

Set up every JSON, YAML and TOML file that people or agents edit: content, records, test data and settings alike. Leave out what a tool generates, such as lock files and build output.

Similar files in a folder are one **kind**, and one of them stands for all.

A kind is **covered** when `data_schema` with the action `validate`, given only the file's path, checks it against the right schema.

1. **Explore.** `validate` one file of each kind that git tracks. List each kind that is not covered: no schema matches, several fit, its schema cannot be used, or the guessed one is for another tool. On a rerun, keep the assignments that work.

2. **Find** a schema for each listed kind: one in the project, one from the action `find`, or one from the tool's documentation. Try it with `validate` and `schema_url`. A format of the project itself can have none.

3. **Confirm.** Show the user a table of the listed kinds: the schema you recommend, where you would assign it, and how many errors `validate` gives with it. Ask whether to write it as shown or to change something, and wait for the answer.

4. **Assign** each schema.

   **In the file**, as a web address or a path from the file's folder:
   - YAML, first line: `# yaml-language-server: $schema=<schema>`
   - TOML, first line: `#:schema <schema>`
   - JSON, a key: `"$schema": "<schema>"`

   **In a map**, for a kind with several files, or JSON whose schema rejects the `$schema` key. The server finds the map at `.schemas/catalog.json` in the project's top folder. In it, `url` is a web address or a path from the `.schemas` folder, and `fileMatch` is a glob from the project's top folder:

   ```json
   {
     "schemas": [
       {
         "name": "Product",
         "url": "../schemas/product.schema.json",
         "fileMatch": ["shop/*/product.json"]
       }
     ]
   }
   ```

5. **Check.** `validate` one file of every listed kind again by its path alone. You are done when each one is covered, or has no published schema.

Tell the user what you assigned and where, which kinds have no schema, and to commit the changes.
