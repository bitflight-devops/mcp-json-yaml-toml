---
name: setup-schemas
description: Give each data file of this project its schema. Run it once per project, and again after you add data files.
disable-model-invocation: true
---

# Playbook `setup-schemas`: give each data file its schema

Data files are all `.json`, `.jsonc`, `.jsonl`, `.ndjson`, `.yaml`, `.yml` and `.toml` files: content, records, test data and settings alike. One is **covered** when `data_schema` with the action `validate`, given only its path, checks it against the right schema.

From `setup-jyt`, start only after the user said yes to exploring the schemas.

1. **Explore.** `validate` every data file that git tracks. List each one that is not covered: no schema matches, several fit, its schema cannot be used, or the guessed one is for another tool. On a rerun, keep the schema associations that work.

2. **Find** a schema for each listed file: one in the project, one from the action `find`, or one from the tool's documentation. Try it with `validate` and `schema_url`, as a web address or an absolute path. A format of the project itself can have none.

3. **Confirm.** Show the user a table of the listed files: the schema you recommend, where it would go, and how many errors `validate` gives with it. Ask whether to write it as shown or to change something, and wait for the answer.

4. **Give** each file its schema.

   **In the file**, as a web address or a path from the file's folder:
   - YAML, first line: `# yaml-language-server: $schema=<schema>`
   - TOML, first line: `#:schema <schema>`
   - JSON whose schema lists `$schema` as a property, a key: `"$schema": "<schema>"`

   **In the project's catalog**, for all other JSON, JSON Lines, and several files of one kind. The server finds the project schema associations at `.schemas/catalog.json` in the project's top folder. In it, `url` is a web address or a path from the `.schemas` folder, and `fileMatch` is a glob from the project's top folder. Let each file fit one entry. An entry has no effect on a file that names a schema itself, even one that cannot be used:

   ```json
   {
     "schemas": [
       {
         "name": "Product",
         "url": "../contracts/product.schema.json",
         "fileMatch": ["shop/*/product.json"]
       }
     ]
   }
   ```

   **In a shared catalog**, for schemas that several repositories use. The project commits a copy of the repository that holds them in a folder of `.schemas`, such as `.schemas/dept/`, with the shared `catalog.json` at its top: `git subtree add --prefix=.schemas/dept <repository> <tag> --squash`, and for a later tag, remove the folder, commit, and add it again, because `git subtree pull` fails after a squash merge. A Git submodule works only in clones that check it out, and the server does not say when it is missing. In the shared catalog, a `url` path starts in `.schemas/dept/`, and `fileMatch` still starts in the project's top folder. The project's own catalog comes first. Change a shared entry in the repository that it comes from, so that each project gets the change.

5. **Check.** `validate` every listed file again by its path alone. You are done when each one is covered, or has no published schema.

Tell the user what you wrote and where, which files have no schema, and to commit the changes.
