# How the server finds the schema of a file

`validate`, the [check after each edit](after-edit-check.md), and `data` look for the schema of a file in the same way. This page has the rules. The prompt `setup_schemas` helps you give each file its schema.

## The order

The server uses the first of these that gives a schema:

| Where the schema comes from                                                                                     | Kind   |
| --------------------------------------------------------------------------------------------------------------- | ------ |
| 1. `schema_url` in the call                                                                                     | Chosen |
| 2. A user schema association, saved with [`associate`](tools.md#associate)                                      | Chosen |
| 3. The file: `# yaml-language-server: $schema=` or `# $schema:` in YAML, `#:schema` in TOML, or a `$schema` key | Chosen |
| 4. A [project schema association](#project-schema-associations), in a catalog in the `.schemas` folder          | Chosen |
| 5. A [catalog that you added](#catalogs-that-you-add), by the name of the file                                  | Chosen |
| 6. An extension of VS Code or Cursor, or SchemaStore.org, by the name of the file                               | Guess  |

Different products use the same file names, so a guess can be wrong. The message of `validate` names a guessed schema and says that it is a guess. `schema_info.guessed` is `true` for every guess, also when the file fits it.

A comment in row 3 counts only at the top of the file, before the first value. Further down, it can be part of a text, such as another file in a Kubernetes ConfigMap.

### Turn the schema of a YAML file off

With the comment `# yaml-language-server: $schema=none` or `# $schema: none`, the server does not use rows 4 to 6, and the file is `not checked`.

### Several schemas that fit

If several schemas in one of the rows 4 to 6 fit a file, one whose pattern also names the folder wins. For example, `**/custom_components/*/manifest.json` wins over `manifest.json`.

If several still fit equally, the server uses none. In row 4, this applies within one catalog, because [only one catalog counts](#which-catalog-counts). The message lists the name and URL of each one. To choose one:

- Pass its URL as `schema_url` to `validate`. It counts for that call only.
- Save it as a user schema association, with `associate`.

## Project schema associations

A project can give its files schemas in `.schemas/catalog.json`, in the format of SchemaStore.org:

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

- `url` is a web address, or a path that starts in the `.schemas` folder.
- `fileMatch` has [patterns](#patterns) that start in the folder that holds `.schemas`.

The file applies to the folder that holds `.schemas` and to the folders below it, but not to another Git repository there.

### Share schemas between repositories

Several projects can use the schemas of one repository, such as those of a department. That repository has a `catalog.json` in its top folder. Each project commits a copy of the repository in a folder of its `.schemas`, here `dept`:

```text
.schemas/
  catalog.json                 the project's own catalog, if it has one
  app.schema.json
  dept/
    catalog.json               the shared catalog
    types/order.schema.json
```

In the shared catalog, a `url` that is a path starts in the folder of that catalog, here `.schemas/dept`. The patterns in `fileMatch` start in the folder that holds `.schemas`, as in the project's own catalog.

With `git subtree`, the copy is a part of the project, and everyone who clones the project has it:

```bash
git subtree add --prefix=.schemas/dept https://git.example.com/dept/schemas.git v1.0.0 --squash
```

To move to another tag, replace the copy:

```bash
git rm -r .schemas/dept
git commit -m "Remove the shared schemas"
git subtree add --prefix=.schemas/dept https://git.example.com/dept/schemas.git v2.0.0 --squash
```

`git subtree pull` does this in one step, but it fails if the first copy came into the branch with a squash merge.

A Git submodule in `.schemas/dept` works too. In a clone where nobody checked it out, the server does not know the shared schemas, and does not say so ([#266](https://github.com/bitflight-devops/mcp-json-yaml-toml/issues/266)).

### Which catalog counts

If several catalogs fit a file, the nearest one counts. The server looks in this order:

1. `.schemas/catalog.json` in the folder of the file.
2. `.schemas/*/catalog.json` in that folder, in the order of the folder names. `dept` comes before `org`, and capital letters come before small ones.
3. The same two in each folder further up, to the top of the Git repository. Without Git, the search goes on to the root folder of the disk.

If a `.schemas/*/catalog.json` holds an object without the key `schemas`, it is not a catalog, and the server skips it. It can be a schema that has the same name.

If the server finds a catalog that it cannot read, it does not look further. `validate` then does not check the files that no nearer catalog fits, that name no schema themselves, and that have no user schema association. `schema_message` names the catalog.

## Catalogs that you add

A catalog that you add with [`add_catalog`](tools.md#add_catalog) applies to files in all folders. A pattern can start in any folder, so `deploy/*.json` also matches `services/deploy/app.json`. `associate` finds the schemas of the catalog by name.

If the catalog cannot be loaded, the reply of `add_catalog` says so. So does `validate` for a file without a schema. If a schema that the catalog names cannot be loaded, `validate` does not check the files that match it.

## Patterns

| Pattern            | Matches                                                                                                      |
| ------------------ | ------------------------------------------------------------------------------------------------------------ |
| `*`                | Any text within one name                                                                                     |
| `**`               | Any number of folders. It has to be a whole part of the path, as in `**/app.json` or `chart/**/values.yaml`. |
| `?`                | One character                                                                                                |
| `[1]`              | One of the characters in the brackets. `a[1].yaml` matches `a1.yaml`.                                        |
| `!(old\|new).json` | Every JSON file except `old.json` and `new.json`                                                             |

`**/app.json` matches in every folder.

## Links in a file

If a file names its schema by a path, the path starts in the folder of that file. For a symbolic link, that is the folder of the real file.

If there is no such schema file, the server does not check the file. There is one exception, for a name without a folder, such as `app.schema.json`. The server also looks for a file of that name in the directories from [`add_dir`](tools.md#add_dir) and [`MCP_SCHEMA_CACHE_DIRS`](environment-variables.md#formats-and-schemas). The exception does not apply to `schema.json`.

A path or URL must name a whole schema. If it names a part, such as `s.json#/$defs/port`, the file is not checked. [#202](https://github.com/bitflight-devops/mcp-json-yaml-toml/issues/202) is about such links.

## Local copies of schemas

If a schema has a URL, the server looks for a local copy before it downloads the schema. It looks at the files in these directories, and not in their subdirectories:

- The directories from [`add_dir`](tools.md#add_dir) and [`MCP_SCHEMA_CACHE_DIRS`](environment-variables.md#formats-and-schemas).
- The directories that the last [`scan`](tools.md#scan) found, except the cache of the server.
- The directory of each extension of VS Code, Cursor, and similar editors. These directories need no setup.

Many schemas share a file name, so the server uses a local copy only if one of these is true:

- The `$id` of the copy, or its `id` in Draft 4, is the URL or URN of the schema.
- VS Code or its YAML extension saved the copy for that URL. Their caches name each file with a hash of the URL. To use such a cache, add its directory with `add_dir`.

If several files in a directory have the `$id` of the schema, the server uses the one with the file name from the URL. If no file has that name, it uses the first one in the order of their names.

If several directories have a copy, the server chooses in this order:

1. A copy in a directory that you named. The directories from `add_dir` go before those from `MCP_SCHEMA_CACHE_DIRS`, and the first one with a copy counts.
2. Of all other copies, the one that changed last. A copy of an old version can therefore win if you cloned or restored it recently. To choose the copy yourself, add its directory with `add_dir`.

The server reads the directories that you named at every check. A copy that you add, edit, or delete there counts at once. The server uses any other copy, and a schema that it downloaded, for 24 hours before it looks again.

The server skips a copy that is not JSON, for example one that is half saved, and does not report it ([#236](https://github.com/bitflight-devops/mcp-json-yaml-toml/issues/236)). It then uses the next copy or the download. The `schema_file` in the result shows which file it used.

To use a copy that has another `$id` or none, `associate` the file with the `file://` URL of the copy.

A schema can link to other schemas with `http` or `https`. The server does not look for a local copy of those. It downloads them, and keeps them for 24 hours.
