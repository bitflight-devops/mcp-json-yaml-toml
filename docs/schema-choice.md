# How the server finds the schema of a file

`validate`, the [check after each edit](after-edit-check.md), and `data` look for the schema of a file in the same way. This page has the rules. The prompt `setup_schemas` helps you give each file its schema.

## The order

The server uses the first of these that gives a schema:

| Where the schema comes from                                                                                                                                                        | Kind     |
| ---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | -------- |
| 1. `schema_url` in the call                                                                                                                                                        | Explicit |
| 2. The file: `# yaml-language-server: $schema=` or `# $schema:` in YAML, `#:schema` in TOML, or a `$schema` key                                                                    | Explicit |
| 3. A [project schema association](#project-schema-associations), in `.schemas/catalog.json` or in a catalog that `.schemas/config.json` names                                      | Explicit |
| 4. This computer: a [user schema association](tools.md#associate), then [folders outside the project](#folders-outside-the-project), then [added catalogs](#catalogs-that-you-add) | Explicit |
| 5. An extension of VS Code or Cursor, or SchemaStore.org, by the name of the file                                                                                                  | Implied  |

An explicit schema is one that somebody assigned to the file. An implied schema fits only because of a pattern in a public list or an extension. Different products use the same file names, so it can be the wrong one. [Each message about an implied schema](#what-a-message-says-about-an-implied-schema) says so. In the reply of `validate`, `schema_info.implied` is then `true`, also when the file fits the schema. A project or a whole team can [leave row 5 out](#explicit-only-files-that-get-no-implied-schema) for some files.

Row 4 is outside the project, so somebody else with the same project need not have it. The command [`check`](commit-hook.md#schemas-from-outside-the-project) does not use it, and names what it left out. If the schema of a file is assigned there, `validate` says so in `outside_the_project`, and the check after an edit says so when the file breaks it.

For `.schemas/config.json`, only row 1 counts. Otherwise it has the schema of this server, because the server is what reads it.

A comment in row 2 counts only at the top of the file, before the first value. Further down, it can be part of a text, such as another file in a Kubernetes ConfigMap.

### Where the link to a schema is written

Each reply that names a schema says in `source` what links the file to it, and in `named_by` where that is written:

| `source`      | `named_by`                                                                                                                     | To give the file another schema                                                                       |
| ------------- | ------------------------------------------------------------------------------------------------------------------------------ | ----------------------------------------------------------------------------------------------------- |
| `call`        | Nothing                                                                                                                        | Leave `schema_url` out, or name another one                                                           |
| `user`        | Nothing                                                                                                                        | Add an entry to the project's catalog, which counts first, `associate` it again, or `disassociate` it |
| `content`     | The path of the data file                                                                                                      | Edit the comment or the `$schema` key                                                                 |
| `project`     | The path of the project's catalog                                                                                              | Edit the entry                                                                                        |
| `shared`      | The address of the [shared catalog](#schemas-in-other-repositories), with commit. `extended_by` is the side file that names it | Edit the entry in that repository, or add one to the project's own catalog, which counts first        |
| `computer`    | The path of the catalog, or the address of a shared one. `extended_by` is the side file that names it, if one does             | Edit the entry, or add one to the project's own catalog, which counts first                           |
| `added`       | The path of the catalog, or its web address without a login or query                                                           | Edit the entry if the catalog is a file here, or add one to the project's catalog, which counts first |
| `schemastore` | The web address of the list                                                                                                    | Add an entry to the project's catalog, name the schema in the file, or `associate` one                |
| `ide`         | The ID of the extension                                                                                                        | The same as for `schemastore`                                                                         |
| `server`      | Nothing                                                                                                                        | The server has the schema of a [side file](#schemas-in-other-repositories), and no other one counts   |

An entry in the project's catalog has no effect while the file names a schema itself. A user schema association has none while the file or the project names a schema for the file. The reply of `associate` then says what counts first.

### What a message says about an implied schema

The [check after each edit](after-edit-check.md), [`validate`](tools.md#validate), and the [command `check`](commit-hook.md) use the same lines:

```text
The file /work/shop/data/version.json associated schema version.json is implied by the pattern version.json. There are 0 other possible schema it matches.
"A project version descriptor file used by Nerdbank.GitVersioning", from the public list https://www.schemastore.org/api/json/catalog.json: https://raw.githubusercontent.com/dotnet/Nerdbank.GitVersioning/master/src/NerdBank.GitVersioning/version.schema.json
To list, view, search for, or assign a schema: data_schema action="find", file_path="/work/shop/data/version.json"
```

- The number counts the other schemas that [`find`](tools.md#find) lists for the file.
- The second line has the description from the list, the place where the link is written, and the address of the schema. For an extension, it starts with `From the editor extension` and has no description.
- If SchemaStore.org or a catalog that you added cannot be loaded, the number is a minimum, such as `at least 0`, and the file can have an explicit schema that was not found. The check after an edit then names the list and the reason in one more line, and `validate` in `not_searched`. `check` uses only SchemaStore.org, and names it once for all files.

### Turn the schema of a YAML file off

With the comment `# yaml-language-server: $schema=none` or `# $schema: none`, the server does not use rows 3 to 5, and the file is `not checked`.

### Several schemas that fit

If several schemas at the same step of rows 3 to 5 fit a file, one whose pattern also names the folder wins. For example, `**/custom_components/*/manifest.json` wins over `manifest.json`.

If several still fit equally, the server uses none. The message lists the name and URL of each one, and [`find`](tools.md#find) shows all schemas that fit the file. To choose one:

- Pass its URL as `schema_url` to `validate`. It counts for that call only.
- Save it as a user schema association, with `associate`. It counts on this computer only, and only if the schemas that fit equally are not from the project, because those count first.
- Give the file an entry in the project's catalog. `find` has the entry for the file and the path of the catalog.

For a schema in [another repository](#schemas-in-other-repositories), the URL has a commit ID, and an address with that ID stays at that commit. To follow a tag or a branch, write its name in place of the ID.

## Project schema associations

A project can give its files schemas in `.schemas/catalog.json`, in the [format of SchemaStore.org](https://www.schemastore.org/schema-catalog.json):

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

- `url` is the address of a schema, such as a web address or a URN. If a [file of the project](#schema-files-of-a-project) has it, or a [source](#sources-where-the-schemas-with-an-address-are) leads to its file, the address need not exist on the web.
- `url` can also be a path that starts in the `.schemas` folder, such as `../contracts/product.schema.json`, or the address of [a schema in another Git repository](#one-schema-in-another-repository). SchemaStore.org allows no paths, so other tools can refuse a catalog with one.
- `fileMatch` has [patterns](#patterns) that start in the folder that holds `.schemas`.

The file applies to the folder that holds `.schemas` and to the folders below it. For another Git repository there, it is [outside the project](#folders-outside-the-project). If several folders above a file have one, the closest that fits the file is used.

In a folder such as `/tmp`, where everyone can add files but not change those of others, another user of the computer could choose the schemas for your files. So a `.schemas` folder there counts only if it belongs to you or to an administrator. `validate` names each of the others in `catalogs_not_trusted`. To use one of them, name it in `extends` of your own [side file](#schemas-in-other-repositories). If that leads to a catalog in the shared folder itself, schema files that other users added beside it do not count. On Windows, the server cannot tell such folders apart, and uses each one.

If `.schemas/catalog.json` cannot be read, `validate` does not check the files that rely on it. These are the files of the project that name no schema themselves. `schema_message` says so. A user schema association does not take its place.

#### Schema files of a project

An address leads to a file if the schema in it has the address as its `$id`, or as its `id` in Draft 4, and if the file is beside a catalog that counts for the data file. That is the project's own catalog, or one that its [side file](#schemas-in-other-repositories) brings in, also from another repository. There, the files in the commit of the catalog count. For schema files in other folders, the key [`sources`](#sources-where-the-schemas-with-an-address-are) of the side file says where they are. If no file has the address, the server gets the schema from the web. This holds for each address of a schema, whether the catalog, the file itself, or `schema_url` has it. `file` in `schema_info` then names the file. Only a link from one schema to another still leads to the web.

- Files that end in `.json`, `.jsonc`, or `.jsonschema` count, but not those in folders below `.schemas`. Name other files by their path.
- If several files have the address, the one that is named like it counts, or else the first in the order of their names, where capital letters come first.
- If several folders above the data file have a catalog, the closest one with the address counts.
- If a file cannot be read, such as JSON with an error, the server cannot know its address. Then its name counts: with the address `https://schemas.example.com/product.json`, a broken `product.json` makes the data file `not checked`, and `schema_message` names the file to correct. Only the name `schema.json` says nothing, because many schemas have it. In another repository, a symbolic link cannot be read either.

### Schemas in other repositories

`.schemas/config.json` is the side file of the catalog. Its key `extends` names the catalogs of other repositories, the shared catalogs. A schema and the patterns of its files are then written once, and a change reaches every project that names the catalog. The other repository needs no setup of its own, only a `.schemas/catalog.json` like any other project.

Here, a product has a component `shop`. Its side file names the repository `product`:

```json
{
  "extends": ["git+https://git.example.com/product.git#v4"]
}
```

The side file of `product` says which component has the schemas for which files:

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

For `data/orders/a.json` in `shop`, the server goes from `product` to `orders`, and uses the schema that fits in the catalog there. If another component joins the product, only the side file of `product` changes.

A project can have a catalog, a side file, or both.

#### The address of a catalog

| Text in `extends`                                                | The catalog                                                               |
| ---------------------------------------------------------------- | ------------------------------------------------------------------------- |
| `git+https://git.example.com/orders.git`                         | `.schemas/catalog.json` on the default branch                             |
| `git+https://git.example.com/orders.git#v2`                      | `.schemas/catalog.json` at the tag or branch `v2`, or at a full commit ID |
| `git+https://git.example.com/orders.git#v2:parts/returns`        | `parts/returns/.schemas/catalog.json` there                               |
| `git+https://git.example.com/orders.git#v2:.schemas/public.json` | `.schemas/public.json` there                                              |
| `git+ssh://git@git.example.com/orders.git#v2`                    | The same as in the second row, with SSH                                   |
| `../contracts`                                                   | `contracts/.schemas/catalog.json` in the same repository                  |

- A path that ends in `.json` leads to a catalog, and any other path to the folder that holds `.schemas`.
- A path without an address starts in the folder of the side file. In the side file of another repository, it leads to the same commit. It cannot lead out of the repository.
- The server uses the Git program of the computer and the [login that Git has there](#logins-for-git-addresses). It asks nobody for one. An address that holds a password, or a user name with `https`, is refused, because messages repeat the address.

If a side file is not valid JSON, or a value in it has another form, the files that no entry of the project's own catalog fits are `not checked`. So are the files whose schema has a web address, because the side file could say where that schema is. `schema_message` says where the mistake is, and which forms the server takes. A key that the server does not know has no effect, and `validate` names it in `unknown_keys`.

#### Which files a catalog is for

`files` says for which files the server looks into the other catalog. Without it, the server does so for all files. The patterns start in the folder that holds `.schemas` in the project whose file is checked. So do the patterns of a shared catalog and of its side file.

All entries of the shared catalog count for these files, also those that its owner wrote for the settings of that repository. Without `files` for each of several components, the `settings/app.json` of one component can get the schema of another one. A pattern such as `data/orders/**` prevents that.

To share only a part, a repository can keep a second catalog, such as `.schemas/public.json` above. What `.schemas/config.json` says in `extends` and [`explicitOnly`](#explicit-only-files-that-get-no-implied-schema) counts only for `.schemas/catalog.json`, so the second catalog brings in no others. What it says in `sources` counts for both.

#### Which schema counts

1. The nearest folder above the file that has a `.schemas/catalog.json` or a `.schemas/config.json`.
2. There, the entries of the project's own catalog come first.
3. If none of them fits, all catalogs that the side file names count, in any order, then the catalogs that their side files name. Repositories can name each other.
4. If nothing fits there either, the next folder further up counts, until the top folder of the repository or a [root](#root-the-end-of-the-search).

If two schemas fit at the same step, the [rules for several schemas](#several-schemas-that-fit) apply. An example is a file for which two components name a schema.

Each check of the side file itself, such as the one after an edit, also looks for the catalogs and the folders that it names. If one cannot be read, for example because of a wrong tag or a folder that is not there, the side file is `not checked`, and the message names the catalog or the folder, and the reason.

If the server cannot read a shared catalog that it needs for a file, the file is `not checked`, and `schema_message` gives the reason and the side file that names the catalog. No catalog further away takes its place.

If a catalog names a schema that cannot be used, or several schemas that fit, the message also names that catalog, so that somebody can correct the entry there. For a shared catalog, it has the commit too.

#### One schema in another repository

An address can also lead to one schema, such as `git+https://git.example.com/orders.git#v2:contracts/order.schema.json`. It works as the `url` of an entry, in a file, as `schema_url`, and with `associate`. An entry names a schema and never a catalog.

In a shared catalog, `url` can also be a path. It starts in the folder of that catalog, and leads to a schema in the same commit. A web address or a URN means the same as in the [project's own catalog](#schema-files-of-a-project). A `file://` address is refused, because it leads to a file on the computer of the reader.

#### Sources: where the schemas with an address are

The key `sources` of a side file names the folder of all schemas whose web addresses start alike. Here is the side file of the repository `product`, which keeps its schemas in `contracts`, beside `.schemas`:

```json
{
  "sources": {
    "https://schemas.example.com/product/contracts/": "../contracts/"
  }
}
```

The address `https://schemas.example.com/product/contracts/order.json` then leads to `contracts/order.json` in `product`. This holds for the files of `product`, and for the files of each project for which its catalog counts. So the catalog can have addresses only, as the format of SchemaStore.org wants it, and the schemas need not be on the web.

- **The path of the folder** starts in the folder of the side file, like a path in `extends`. So `../contracts/` is beside `.schemas`. The patterns in `files` start one folder further up, in the folder that holds `.schemas`. In the side file of another repository, the path leads to the same commit. It cannot lead out of the repository, and neither can a link on the way.
- **The start of the addresses** ends with a whole part. With or without a slash at its end, `https://schemas.example.com/product/contracts` does not fit `https://schemas.example.com/product/contracts-old/order.json`. If several starts fit, the longest counts. `http` and `https` are the same, and so are capital and small letters in the name of the host. A side file that has the same start twice breaks its schema.
- **Put the name of the repository into the start**, like `product` above. With `https://schemas.example.com/` alone, a repository also takes the addresses of all other schemas of the company. A file that names one of those is then `not checked`, because the folder does not have that schema, unless another catalog at the same step has it.

If the folder does not have the schema, a file that another catalog at the same step has for the address counts, so two shared repositories can have the same start. Without one, the data file is `not checked`, and `schema_message` names the path. No catalog further away and no copy on the web takes its place, because then nobody would see that the path is wrong. If a catalog further away has the address, the message names its file. An address with a `?` is not looked up in a folder that its start fits, because what follows can name a version.

The catalogs count for an address in the [same order](#which-schema-counts) as for a file, and only those that count for the file. For some addresses, those [outside the project](#folders-outside-the-project) do not count. At each step, a source counts before a file with the address as its `$id`, also if the two are beside different catalogs. If the sources of two catalogs at the same step have a file for the address, the server uses none, and the message names both. Without such a source, the same holds for two files with the address as their `$id` that are beside different catalogs. If a shared catalog cannot be read, or the files beside it cannot be fetched, the search goes on, and `validate` names the catalog or its folder in `catalogs_not_read`. The schema can then come from the web, although the other repository has a file for its address.

#### Explicit only: files that get no implied schema

The key `explicitOnly` of a side file names the files for which no schema from SchemaStore.org or an editor extension counts:

```json
{
  "explicitOnly": ["data/**"]
}
```

With it, `data/version.json` no longer gets the schema of another tool because of its name. Rows 1 to 4 of [the order](#the-order) still count, so `data/orders/a.json` keeps the schema that it names itself or that an entry of a catalog gives it.

- **The [patterns](#patterns)** start where those of `fileMatch` do, in the folder that holds `.schemas` in the project whose file is checked. This holds also for the side file of another repository. So they differ from the paths in `sources`, which stay in the repository of their side file.
- **The lists are joined.** In the side file of `product`, the list counts for each project that extends `product`, next to the list of the project itself and those of the folders further up, until a [root](#root-the-end-of-the-search). None replaces another. `files` in `extends` limits the list of the other repository together with its catalog.

If such a file has no explicit schema, it is `not checked`, and `schema_message` names the side file and the pattern. The check after an edit says nothing about it, and `check` counts it as `without a schema`. [`find`](tools.md#find) still lists the public schemas that fit the file, and says in `message` why they do not count.

#### Versions

A project follows the tag or branch that it names. The server saves the commit that it finds there. If a check needs it more than an hour later, the server looks for a new one. To get a release from the last minutes, [ask for it](#get-new-versions-now).

- **To get changes that keep old data valid**, name a tag that the owner moves with each release, such as `v2`, or a branch.
- **To get no changes**, name a tag that never moves, such as `v2.1.0`, or a full commit ID.
- **To pin a whole product**, tag the repository that names the components. Its side file at `v4` names the versions of the components that belong to release 4.

A release can need something that the data of a project does not have yet. The check after an edit names only the errors that the edit brought in, so it leaves these out. To find them, run [`check`](ci-check.md) on all files of the project.

If the server cannot reach a repository, it uses the saved commit. No reply says so, because nobody knows whether there is a newer one. If a file that the server needs was never read before, it is not saved, and the file to check is `not checked`. An example is a schema that a new release has at another path, if the connection ends before the server has it.

For up to an hour after a release, two people can have different commits, and for longer if the computer of one cannot reach the repository. Each message that names a schema of another repository also names the commit, so they can compare it. `validate` does so for a valid file too, in `schema_info`. `check` names no commit for a valid file, and no message does if no schema fits.

All repositories on the way to a schema share 30 seconds. After an edit they share 8, also if the edit changes several files. If a commit of a repository is saved, the server waits at most 8 seconds for a new one. After a failure, a running server waits a minute before it tries again. If the server was only too slow, `validate` tries again at once after an edit, because it has more time. Each `check`, such as the one in a commit hook, tries again.

The server asks for only the files that it needs. To find the file that has an address as its `$id`, it needs all JSON files beside the shared catalog, once for each commit. A Git server without the setting `uploadpack.allowFilter` sends all files of the commit each time it is asked for the newest one. If your team runs its own Git server and its repositories hold large files, turn that setting on.

An older release of this server does not read the side file. A file that only a shared catalog fits then has no schema there, or an implied one. It cannot read a Git address in `url` either. It says so, and does not check the files that the entry fits. A release that reads the side file but not the key `sources` names that key in `unknown_keys`, and gets the schemas from the web. One that does not know `explicitOnly` names it there too, and still uses implied schemas. A release that reads only the schema files beside the project's own catalog gets those beside a shared catalog from the web too, unless `sources` names their folder, and does not say so.

## Folders outside the project

A project ends at the top folder of its Git repository. A submodule or a linked worktree is a project of its own, and a repository around it is outside. A `.schemas` folder outside the project counts too, if it is further up or in your home folder. It can hold the same two files as one in the project.

Here, the folder `work` holds the repositories `shop` and `billing`. The `.schemas` folder beside them has one schema for both:

```text
/home/me/work/.schemas/catalog.json
/home/me/work/.schemas/order.json
/home/me/work/billing/data/orders/a.json
/home/me/work/shop/data/orders/a.json
```

This is its `catalog.json`. As [in a project](#schema-files-of-a-project), `order.json` has the address as its `$id`:

```json
{
  "$schema": "https://www.schemastore.org/schema-catalog.json",
  "version": 1,
  "schemas": [
    {
      "name": "Order",
      "description": "An order of a customer",
      "url": "https://schemas.example.com/order.json",
      "fileMatch": ["*/data/orders/*.json"]
    }
  ]
}
```

In [the order](#the-order), these folders come after a user schema association. The nearest one above the repository counts first, [with what it extends](#which-schema-counts), and then the next one further up. The home folder comes last, wherever it is, so `/home/.schemas` counts before `/home/me/.schemas`.

The patterns in `fileMatch`, `files`, and `explicitOnly` do not all start in the same place:

| Where `.schemas` is  | The file                                | Where the patterns start             |
| -------------------- | --------------------------------------- | ------------------------------------ |
| Above the repository | Each file                               | In the folder that holds `.schemas`  |
| In the home folder   | In a repository                         | In the top folder of that repository |
| In the home folder   | In no repository, below the home folder | In the home folder                   |
| In the home folder   | In no repository, somewhere else        | At the top of the disk               |

So in `/home/me/.schemas/catalog.json`, the pattern `data/orders/*.json` fits the two files above, and the same file in each other repository. For a catalog that one of these folders extends, the patterns start where those of the folder do.

- **A `.schemas` folder above the repository** counts only if it belongs to you or to an administrator. `validate` names each other one in [`catalogs_not_trusted`](tools.md#validate). To use the one of a colleague, name it in `extends` of `~/.schemas/config.json`. A path there starts in `~/.schemas`, so in `/home/me/.schemas/config.json`, `../../team` leads to `/home/team`. An absolute path does not work. The patterns of that catalog then start where those of the home folder do. On Windows, the server cannot tell owners apart, and uses each folder.
- **A file in no repository** has all folders above it as its project, except the home folder.
- **A home folder in the repository of the file**, such as a repository for dotfiles, is a folder of the project like the others.
- **An address** that the call, the file, the project, or a public list names is never looked up in these folders, so they do not change what it means. An address that one of them, a user schema association, or a catalog that you added names is looked up in the project first, and then in these folders.
- **`explicitOnly`** in one of these folders counts for `validate` and the check after an edit, and not for `check`.
- **A path in a side file** that is in no repository can lead to any folder.

### Root: the end of the search

The key `root` in `.schemas/config.json` ends the search at the folder that holds `.schemas`:

```json
{
  "root": true
}
```

Then no `.schemas` folder further up counts, and not the one in the home folder. Their `explicitOnly` has no effect, and no address is looked up there. The default is `false`.

- What the side file names in `extends` still counts. The `root` of a side file there has no effect.
- In the side file of the home folder, `root` has an effect only if that folder is in the repository of the file. Otherwise the home folder comes last, and a `/home/.schemas` still counts before it.
- A user schema association, a catalog that you added, and an implied schema still count, because `root` is only about folders.
- A side file that cannot be read ends the search too, because it could have the key. A file without a schema up to there is `not checked`.

If the file has no schema, and `root` keeps a `.schemas` folder away, `validate` and [`find`](tools.md#find) name the side file and the folder:

```text
root in /home/me/work/shop/.schemas/config.json ends the search there, so what is further away does not count: /home/me/work/.schemas
```

## Catalogs that you add

A catalog that you add with [`add_catalog`](tools.md#add_catalog) applies to files in all folders. A pattern can start in any folder, so `deploy/*.json` also matches `services/deploy/app.json`. `find` searches the schemas of the catalog, and `associate` takes one by its name.

It is saved on your computer only. It is the last part of row 4 in [the order](#the-order).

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

A pattern that ends in a slash fits no file, and a side file with one is not valid. `data/**` stands for all files in the folder `data` and in the folders below it.

## Links in a file

If a file names its schema by a path, the path starts in the folder of that file. For a symbolic link, that is the folder of the real file.

If there is no such schema file, the server does not check the file. There is one exception, for a name without a folder, such as `app.schema.json`. The server also looks for a file of that name in the directories from [`add_dir`](tools.md#add_dir) and [`MCP_SCHEMA_CACHE_DIRS`](environment-variables.md#formats-and-schemas). The exception does not apply to `schema.json`. The command [`check`](commit-hook.md) looks only in the directories from `MCP_SCHEMA_CACHE_DIRS`.

A path or URL must name a whole schema. If it names a part, such as `s.json#/$defs/port`, the file is not checked. [#202](https://github.com/bitflight-devops/mcp-json-yaml-toml/issues/202) is about such links.

## Schemas that need a login

The host of a schema or a catalog can ask for a name and a password. The configuration that your team shares then holds only the address, and each computer brings its own login. Put no login into a file that you commit. The server fills in no variables there either, such as `${TOKEN}`: a repository that nobody checked could otherwise have secrets of your computer sent to a host that it names.

Write the login into the file `.netrc` in your home folder. Git and curl read the same file:

```text
machine schemas.example.com
login ann
password the-token
```

Write each value on the line of its keyword. Put a password with a space, a backslash, or a quotation mark in quotes, and write a backslash before each backslash and each quotation mark in it.

For a web address, these rules apply:

- The server first asks without a login. If a host answers HTTP 401, 403, or 404, the server asks that host again with the login that the file has for it.
- It sends a login from the file only to an `https` address. If a host redirects to another one, that one gets its own login or none.
- It does not use the entry `default`. Any file can name a host, and that host would get the login.
- If an address holds a login, its host gets that one, and not the one from the file.
- If there is no `.netrc`, the server reads `_netrc`. The variable [`NETRC`](environment-variables.md#formats-and-schemas) names another file.

Artifactory, Nexus, and the generic packages of GitLab take such a login. For a private file in a Git repository, use its [`git+https` address](#schemas-in-other-repositories).

### Logins for Git addresses

For a `git+https` address, your Git program makes the request and finds the login. Each of these works:

- **The entry in `.netrc`** for the host, as above.
- **A credential helper** that knows the login. For GitHub, `gh auth setup-git` sets one up.
- **A program that the variable `GIT_ASKPASS` names.** Git starts it with a question for the user name and then with one for the password, and the program prints the answer. [Change the settings of the server](clients.md#change-the-settings-of-the-server) says where to set the variable.
- **Settings of Git in variables**, for a [CI job](ci-check.md#schemas-in-private-repositories).

Git also uses the entry `default` of `.netrc`, for each host that has no entry of its own. The server cannot turn that off. A side file in a repository that you cloned can name such a host, and that host would get the login if it asks for one.

## Local copies of schemas

If a schema has a URL, the server looks for a local copy before it downloads the schema. A [file of the project](#schema-files-of-a-project) and the file of a [source](#sources-where-the-schemas-with-an-address-are) count before these copies, so that all who work on the project get the same result. The server looks at the files in these directories, and not in their subdirectories:

- The directories from [`add_dir`](tools.md#add_dir) and [`MCP_SCHEMA_CACHE_DIRS`](environment-variables.md#formats-and-schemas).
- The directories that the last [`scan`](tools.md#scan) found, except the cache of the server.
- The directory of each extension of VS Code, Cursor, and similar editors. These directories need no setup.

Many schemas share a file name, so the server uses a local copy only if one of these is true:

- The `$id` of the copy, or its `id` in Draft 4, is the URL or URN of the schema.
- VS Code or its YAML extension saved the copy for that URL. Their caches name each file with a hash of the URL. To use such a cache, add its directory with `add_dir`.

If several files in a directory have the `$id` of the schema, the server uses the one with the file name from the URL. If no file has that name, it uses the first one in the order of their names.

The server uses the first of these that there is:

1. A copy in a directory that you named. The directories from `add_dir` go before those from `MCP_SCHEMA_CACHE_DIRS`, and the first one with a copy counts.
2. The schema as the server downloaded it, if that was less than 24 hours ago.
3. Of all other copies, the one that changed last. A copy of an old version can therefore win if you cloned or restored it recently. To choose the copy yourself, add its directory with `add_dir`.
4. A new download. If it fails, the last one, however old it is. To download without the wait for the 24 hours, [ask for new versions](#get-new-versions-now).

The server looks for copies at every check. A copy that you add, edit, or delete counts at once, unless something before it in this order counts.

### What a reply says about a copy

Somebody else can have another copy, or none. So `validate`, `data`, `find`, and the check after an edit name the copy that gave a schema its content. They also say who has the copy:

- Only this computer has a copy in a directory from `add_dir` or `scan`, or in an extension, unless `MCP_SCHEMA_CACHE_DIRS` names the directory too. The command [`check`](commit-hook.md) leaves such a copy out, because somebody else with the same files does not have it. `validate` names it in `copies_only_on_this_computer`.
- A directory from `MCP_SCHEMA_CACHE_DIRS` can be the same for everybody, because a CI job can set the variable in a file that is committed. `check` uses these copies, and names each one. `validate` names it in `copies_from_cache_dirs`.

The check after an edit says so only if it has something to report about the schema.

The server skips a copy that is not JSON, for example one that is half saved, and does not report it ([#236](https://github.com/bitflight-devops/mcp-json-yaml-toml/issues/236)). It then uses the next copy or the download. The `schema_file` in the result shows which file it used.

To use a copy that has another `$id` or none, `associate` the file with the `file://` URL of the copy. That has no effect while the file or the project names a schema for the file.

A schema can link to other schemas with `http` or `https`. The server does not look for a local copy of those. It downloads them, and keeps them for 24 hours. [A refresh](#get-new-versions-now) fetches new versions of them too.

## Get new versions now

If somebody released a schema a minute ago, you do not have to wait until the server looks for it. Run this command:

```bash
mcp-json-yaml-toml refresh
```

It asks for each copy that this computer has saved with its address, from the web and from other Git repositories, for all your projects:

```text
New: git+https://git.example.com/orders.git#v2: commit ff3ee540ceb0195ef9377d9b60243f9b37b862ac, before commit 042524b570263fbf51f5eb74faa8384c46f2708d
New: https://schemas.example.com/order.json: /home/me/.cache/mcp-json-yaml-toml/schemas/order-de4bf5b92036d76e.json
3 saved addresses: 2 new, 1 unchanged.
```

If you have no such command, because your client starts the server with `uvx`, put `uvx mcp-json-yaml-toml@latest` in place of `mcp-json-yaml-toml`. An agent can do the same with the action [`refresh`](tools.md#refresh). A running server uses the new versions from its next check on.

An address counts as new if the server there sends another schema, catalog, or commit than the saved one. If an address cannot be fetched, the saved copy stays, and the command ends with exit code 1. That is also so if the server sends JSON that can be no schema, such as a text or `null`. The other addresses are fetched all the same:

```text
Could not be fetched: https://schemas.example.com/order.json: the server answered HTTP 404. This one stays: /home/me/.cache/mcp-json-yaml-toml/schemas/order-de4bf5b92036d76e.json
To end the requests for an address until a check needs it again, delete the file that stays, and the .url file beside it if there is one. Files that need it can then stay unchecked until it can be fetched.
3 saved addresses: 2 unchanged, 1 not fetched.
```

The line for a Git repository ends with the saved commit and one file. Deleting that file is enough.

A refresh does not ask for these:

- A schema, a schema catalog, or a shared catalog that this computer never used. The first check that needs it fetches it.
- A Git address with a full commit ID, because it always leads to the same files.
- The copies in the directories from `add_dir`, `scan`, and `MCP_SCHEMA_CACHE_DIRS`, and in extensions. A copy in a directory that you named still counts before what the server downloads, as [the order above](#local-copies-of-schemas) says.
