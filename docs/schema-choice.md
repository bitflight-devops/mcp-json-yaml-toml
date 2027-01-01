# How the server finds the schema of a file

`validate`, the [check after each edit](after-edit-check.md), and `data` look for the schema of a file in the same way. This page has the rules. The prompt `setup_schemas` helps you give each file its schema.

## The order

The server uses the first of these that gives a schema:

| Where the schema comes from                                                                                     | Kind     |
| --------------------------------------------------------------------------------------------------------------- | -------- |
| 1. `schema_url` in the call                                                                                     | Explicit |
| 2. A user schema association, saved with [`associate`](tools.md#associate)                                      | Explicit |
| 3. The file: `# yaml-language-server: $schema=` or `# $schema:` in YAML, `#:schema` in TOML, or a `$schema` key | Explicit |
| 4. A [project schema association](#project-schema-associations), in `.schemas/catalog.json`                     | Explicit |
| 5. A [catalog that you added](#catalogs-that-you-add), by the name of the file                                  | Explicit |
| 6. An extension of VS Code or Cursor, or SchemaStore.org, by the name of the file                               | Implied  |

An explicit schema is one that somebody assigned to the file. An implied schema fits only because of a pattern in a public list or an extension. Different products use the same file names, so it can be the wrong one. The message of `validate` names an implied schema and says that it is implied. `schema_info.implied` is then `true`, also when the file fits the schema.

A comment in row 3 counts only at the top of the file, before the first value. Further down, it can be part of a text, such as another file in a Kubernetes ConfigMap.

### Where the link to a schema is written

Each reply that names a schema says in `source` what links the file to it, and in `named_by` where that is written:

| `source`      | `named_by`                                                                       | To give the file another schema                                                                       |
| ------------- | -------------------------------------------------------------------------------- | ----------------------------------------------------------------------------------------------------- |
| `call`        | Nothing                                                                          | Leave `schema_url` out, or name another one                                                           |
| `user`        | Nothing                                                                          | `associate` it again, or `disassociate` it. The association counts on this computer only              |
| `content`     | The path of the data file                                                        | Edit the comment or the `$schema` key                                                                 |
| `project`     | The path of the project's catalog                                                | Edit the entry                                                                                        |
| `shared`      | The address of the [shared catalog](#schemas-in-other-repositories), with commit | Edit the entry in that repository, or add one to the project's own catalog, which counts first        |
| `added`       | The path of the catalog, or its web address without a login or query             | Edit the entry if the catalog is a file here, or add one to the project's catalog, which counts first |
| `schemastore` | The web address of the list                                                      | Add an entry to the project's catalog, name the schema in the file, or `associate` one                |
| `ide`         | The ID of the extension                                                          | The same as for `schemastore`                                                                         |

An entry in the project's catalog has no effect while the file names a schema itself or has a user schema association.

### Turn the schema of a YAML file off

With the comment `# yaml-language-server: $schema=none` or `# $schema: none`, the server does not use rows 4 to 6, and the file is `not checked`.

### Several schemas that fit

If several schemas in one of the rows 4 to 6 fit a file, one whose pattern also names the folder wins. For example, `**/custom_components/*/manifest.json` wins over `manifest.json`.

If several still fit equally, the server uses none. The message lists the name and URL of each one, and [`find`](tools.md#find) shows all schemas that fit the file. To choose one:

- Pass its URL as `schema_url` to `validate`. It counts for that call only.
- Save it as a user schema association, with `associate`. It counts on this computer only.
- Give the file an entry in the project's catalog. `find` has the entry for the file and the path of the catalog.

For a schema in [another repository](#schemas-in-other-repositories), the URL has a commit ID, and an address with that ID stays at that commit. To follow a tag or a branch, write its name in place of the ID.

## Project schema associations

A project can give its files schemas in `.schemas/catalog.json`, in the format of SchemaStore.org:

```json
{
  "$schema": "https://www.schemastore.org/schema-catalog.json",
  "version": 1,
  "schemas": [
    {
      "name": "Product",
      "description": "A product of the shop",
      "url": "https://schemas.example.com/product.json",
      "fileMatch": ["shop/*/product.json"]
    }
  ]
}
```

- `url` is the address of a schema, such as a web address or a URN. If a [file of the project](#schema-files-of-a-project) has it, the address need not exist on the web.
- `url` can also be a path that starts in the `.schemas` folder, such as `../contracts/product.schema.json`, or the address of [a file in another Git repository](#schemas-in-other-repositories). SchemaStore.org allows no paths, so other tools can refuse a catalog with one.
- `fileMatch` has [patterns](#patterns) that start in the folder that holds `.schemas`.

The file applies to the folder that holds `.schemas` and to the folders below it, but not to another Git repository there. If several folders above a file have one, the closest that fits the file is used.

Outside a Git repository, another user of the computer could put a `.schemas` folder above your files, for example in `/tmp`. The server does not use such a catalog. Your files are then `not checked`, and `schema_message` names the catalog. A file that names its own schema is checked as usual. The catalog counts if it belongs to you, to an administrator, or to the owner of the folder that holds `.schemas`.

If `.schemas/catalog.json` cannot be read, `validate` does not check the files that rely on it. These are the files of the project that name no schema themselves and have no user schema association. `schema_message` says so.

#### Schema files of a project

An address leads to a file beside the project's catalog if the schema in that file has the address as its `$id`, or as its `id` in Draft 4. Otherwise the server gets the schema from the web. This holds for each address of a schema, whether the catalog, the file itself, or `schema_url` has it. `file` in `schema_info` then names the file. Only a link from one schema to another still leads to the web.

- Files that end in `.json`, `.jsonc`, or `.jsonschema` count, but not those in folders below `.schemas`. Name other files by their path.
- If several files have the address, the one that is named like it counts, or else the first in the order of their names, where capital letters come first.
- If several folders above the data file have a catalog, the closest one with the address counts.
- If a file cannot be read, such as JSON with an error, the server cannot know its address. Then its name counts: with the address `https://schemas.example.com/product.json`, a broken `product.json` makes the data file `not checked`, and `schema_message` names the file to correct. Only the name `schema.json` says nothing, because many schemas have it.

### Schemas in other repositories

An entry can lead into another Git repository. That repository needs no setup of its own, only a `.schemas/catalog.json` like any other project. A schema and the patterns of its files are then written once, and a change reaches every project that refers to them.

Here, a product has a component `shop`. Its catalog has a schema of its own, and leads to the repository `product` for everything else:

```json
{
  "schemas": [
    {
      "name": "Shop settings",
      "url": "settings.schema.json",
      "fileMatch": ["settings/app.json"]
    },
    {
      "name": "Product",
      "url": "git+https://git.example.com/product.git#v4",
      "fileMatch": ["**"]
    }
  ]
}
```

The catalog of `product` says which component has the schemas for which files:

```json
{
  "schemas": [
    {
      "name": "Orders",
      "url": "git+https://git.example.com/orders.git#v2",
      "fileMatch": ["data/orders/**"]
    }
  ]
}
```

For `data/orders/a.json` in `shop`, the server reads the catalog of `product`, then the catalog of `orders`, and uses the schema that fits there. If another component joins the product, only the catalog of `product` changes.

#### The address

| Address                                                                 | Leads to                                           |
| ----------------------------------------------------------------------- | -------------------------------------------------- |
| `git+https://git.example.com/orders.git`                                | `.schemas/catalog.json` on the default branch      |
| `git+https://git.example.com/orders.git#v2`                             | `.schemas/catalog.json` at the tag or branch `v2`  |
| `git+https://git.example.com/orders.git#v2:contracts/catalog.json`      | Another catalog. Its name has to be `catalog.json` |
| `git+https://git.example.com/orders.git#v2:contracts/order.schema.json` | One schema                                         |
| `git+ssh://git@git.example.com/orders.git#v2`                           | The same with SSH                                  |

- The server uses the Git program of the computer and the login that Git has there. It asks nobody for one. Only a program that the variable `GIT_ASKPASS` names still runs, because it can know the answer. An address that holds a password, or a user name with `https`, is refused, because messages repeat the address.
- In a shared catalog, which is one that an entry leads to, `url` can be a path. It starts in the folder of that catalog, and leads to a schema in the same commit. A web address leads to the web or to a [file of the project](#schema-files-of-a-project), but not to a file beside the shared catalog that has the address as its `$id`. A `file://` address is refused, because it leads to a file on the computer of the reader.
- An address that leads to one schema also works in a file, as `schema_url`, and with `associate`.

#### Which files an entry is for

`fileMatch` says for which files the server looks into the other repository. An entry that leads to a catalog needs it. The patterns start in the folder that holds `.schemas` in the project whose file is checked, also for the patterns of a shared catalog.

All entries of the shared catalog count for these files, also those that its owner wrote for the settings of that repository. With `**` for each of several components, the `settings/app.json` of one component can get the schema of another one. A pattern such as `data/orders/**` prevents that.

#### Which schema counts

1. The nearest folder above the file that has a `.schemas/catalog.json`.
2. In that catalog, the entries that lead to a schema come first.
3. If none of them fits, the catalogs that it leads to count, then the catalogs that those lead to. Repositories can lead to each other.
4. If nothing fits there either, the next folder further up counts.

If two schemas fit at the same step, the [rules for several schemas](#several-schemas-that-fit) apply. An example is a file for which two components name a schema.

If the server cannot read a shared catalog that it needs for a file, the file is `not checked`, and `schema_message` gives the reason. No catalog further away takes its place.

If a catalog names a schema or catalog that cannot be used, or several schemas that fit, the message also names that catalog, so that somebody can correct the entry there. For a shared catalog, it has the commit too.

#### Versions

A project follows the tag or branch that it names. The server looks for a new commit if its copy is more than an hour old.

- **To get changes that keep old data valid**, name a tag that the owner moves with each release, such as `v2`, or a branch.
- **To get no changes**, name a tag that never moves, such as `v2.1.0`, or a full commit ID.
- **To pin a whole product**, tag the repository that leads to the components. Its catalog at `v4` names the versions of the components that belong to release 4.

If the server cannot reach a repository, it uses the last commit that it has. `validate` and `check` always say so. The check after each edit says so if it reports that a file breaks its schema or was not checked. If a file that the server needs was never read before, there is no copy of it, and the file to check is `not checked`. An example is a schema that a new release has at another path, if the connection ends before the server has it.

For up to an hour after a release, two people can have different commits. Each message that names a schema of another repository also names the commit, so they can compare it. `validate` does so for a valid file too, in `schema_info`. `check` names no commit for a valid file, and no message does if no schema fits, unless an old copy was used.

All repositories on the way to a schema share 8 seconds. So do those for all files that one edit changes. A `check` of several files can wait 8 seconds for each repository that does not answer. After a failure, a running server waits a minute before it tries again. Each `check`, such as the one in a commit hook, tries again. If a request had less than 4 seconds left, the next check tries again at once.

The server asks for only the files that it needs. A Git server without the setting `uploadpack.allowFilter` sends all files of the commit each time it is asked for the newest one. If your team runs its own Git server and its repositories hold large files, turn that setting on.

An older release of this server cannot read such an address. It says so, and does not check the files that the entry fits.

## Catalogs that you add

A catalog that you add with [`add_catalog`](tools.md#add_catalog) applies to files in all folders. A pattern can start in any folder, so `deploy/*.json` also matches `services/deploy/app.json`. `find` searches the schemas of the catalog, and `associate` takes one by its name.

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

If a schema has a URL, the server looks for a local copy before it downloads the schema. A [file of the project](#schema-files-of-a-project) counts before these copies, so that all who work on the project get the same result. The server looks at the files in these directories, and not in their subdirectories:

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
