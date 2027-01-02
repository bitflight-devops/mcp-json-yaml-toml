---
name: setup-schemas
description: Give each data file of this project its schema. Run it once per project, and again after you add data files.
disable-model-invocation: true
---

# Playbook `setup-schemas`: give each data file its schema

Data files are all `.json`, `.jsonc`, `.jsonl`, `.ndjson`, `.yaml`, `.yml` and `.toml` files: content, records, test data and settings alike. Schema files and the files in `.schemas/` are none. A data file is **covered** when `data_schema` with the action `validate`, given only its path, checks it against the right schema, also if it breaks that schema.

From `setup-jyt`, start only after the user said yes to exploring the schemas.

1. **Explore.** `validate` every data file that git tracks. List each one that is not covered: no schema matches, several fit, its schema cannot be used, or the implied one is for another tool. On a rerun, keep the schema associations that work.

2. **Find** a schema for each listed file: one in the project, one in another repository of the team, one from the action `find`, or one from the tool's documentation. `find` with only the file's path lists the schemas that fit it. With the name of a tool or format as `schema_name`, it searches all that the server knows. To read one, call `data` with `data_type` `schema` and its URL as `schema_url`. For files that the team's projects share, ask the user which repository has the schemas, and which tag or branch to follow. Try a schema with `validate` and `schema_url`, as a web address, an absolute path, or `git+https://<host>/<repository>.git#<tag or branch>:<path of the schema>`. If there is none, such as for a format of the project itself, offer to write one, as [this guide](https://json-schema.org/learn/getting-started-step-by-step) shows.

3. **Confirm.** Show the user a table of the listed files: the schema you recommend or would write, where it would go, and how many errors `validate` gives with one that exists. Ask whether to write it as shown or to change something, and wait for the answer.

4. **Give** each file its schema.

   Save a schema that you write in the `.schemas` folder of the project, such as `.schemas/product.schema.json`. If several projects need it, save it in the repository that holds their schemas, and add its entry to the `.schemas/catalog.json` there. Both have to be pushed to the tag or branch that the projects follow, so ask the user before you push. The server can take an hour to see the push. Until then, check the file with `validate` and a `schema_url` that has the full ID of the new commit in place of the tag or branch.

   **In the file**, as a web address or a path from the file's folder:
   - YAML, first line: `# yaml-language-server: $schema=<schema>`
   - TOML, first line: `#:schema <schema>`
   - JSON whose schema lists `$schema` as a property, a key: `"$schema": "<schema>"`

   **In the project's catalog**, for all other JSON, JSON Lines, and several files of one kind. The server finds the project schema associations at `.schemas/catalog.json` in the project's top folder. In it, `url` is a web address, or the `git+https://` address of a schema. For a schema file of the project, it is a path from the `.schemas` folder. `fileMatch` is a glob from the project's top folder. Let each file fit one entry. An entry has no effect on a file that names a schema itself, even one that cannot be used:

   ```json
   {
     "$schema": "https://www.schemastore.org/schema-catalog.json",
     "version": 1,
     "schemas": [
       {
         "name": "Product",
         "description": "A product of the shop",
         "url": "https://schemas.example.com/product.schema.json",
         "fileMatch": ["shop/*/product.json"]
       }
     ]
   }
   ```

   If another repository has a `.schemas/catalog.json` with the schemas, name that repository in `.schemas/config.json`, beside the catalog or without one, and leave its schemas and patterns there. `files` has globs like `fileMatch`. Name only the files that the other repository is for, because all of its entries count for them:

   ```json
   {
     "extends": [
       {
         "catalog": "git+https://git.example.com/orders.git#v2",
         "files": ["data/orders/**"]
       }
     ]
   }
   ```

   If files have no schema and get the implied one of another tool, turn implied schemas off for them in the same `.schemas/config.json`. `explicitOnly` has globs like `fileMatch`:

   ```json
   {
     "explicitOnly": ["data/logs/**"]
   }
   ```

   If a `.schemas` folder above the project or in the home folder gives files the schema of something else, end the search at the project, in the same `.schemas/config.json`. This holds for all files of the project:

   ```json
   {
     "root": true
   }
   ```

5. **Check.** `validate` every listed file again by its path alone. You are done when each one is covered, has no schema, or has one that cannot be loaded from here.

Leave the data as it is. Tell the user what you wrote and where, which files break their schema and how, which have no schema, which schemas could not be loaded and why, and to commit the changes.
