# Set up schema checks for a project

The goal: `validate` finds the right schema for each config file by itself, so every later edit is checked.

## 1. Find the files without a schema

List the JSON, YAML and TOML files that git tracks. Leave out lock files and test data. Call `data_schema` with the action `validate` for each. A file still needs a schema if the reply says that none matches or that several fit, or if the schema is a guess for another tool.

## 2. Find the schema of each one

Look in the project for a schema file, then use the action `find` with the name of the tool that reads the file, then look in the documentation of the tool. Try a URL with `validate` and `schema_url`. If a file is the project's own format and has no schema, leave it.

## 3. Assign it

One file: name the schema in it.

- YAML, first line: `# yaml-language-server: $schema=<URL or path>`
- TOML, first line: `#:schema <URL or path>`
- JSON, first key: `"$schema": "<URL or path>"`. If `validate` then says that `$schema` is not allowed, use the map.

Several files of one kind: add them to a map, `.schemas/catalog.json`. `url` is a web address or a `file://` URL.

```json
{
  "schemas": [
    {
      "name": "CI templates",
      "url": "https://json.schemastore.org/github-workflow.json",
      "fileMatch": ["**/my-project/templates/*/checks.yaml"]
    }
  ]
}
```

Then call `data_schema` with the action `add_catalog`, a `name`, and the absolute path of the map as `uri`. This is saved on this machine only, so tell the user that each person does it once.

## 4. Check the result

`validate` each file again, without `schema_url`. You are done when each one is checked against its own schema, or is listed as having none. Tell the user which schema each file got, where you put it, and the mistakes that the checks found. Do not fix those unless you are asked to.
