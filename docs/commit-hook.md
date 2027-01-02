# Check data files before each commit

The command `mcp-json-yaml-toml check` checks JSON, JSON Lines, YAML, and TOML files as [`validate`](tools.md#validate) does, but without [the schemas from outside the project](#schemas-from-outside-the-project). As a commit hook, it stops a commit that has a broken file or an error against an explicit schema. It needs no MCP client, so it covers each edit, whichever tool or person made it. You can set it up by hand as on this page, or let an agent do it with the [prompt `setup_jyt`](tools.md#prompts-and-skills).

## Set up the hook with prek or pre-commit

[prek](https://prek.j178.dev/) and [pre-commit](https://pre-commit.com/) read the same configuration.

1. Add this to `.pre-commit-config.yaml` in the top folder of your repository:

   ```yaml
   repos:
     - repo: https://github.com/bitflight-devops/mcp-json-yaml-toml
       rev: v0.0.0 # Replace it with the newest release
       hooks:
         - id: check-data
   ```

2. Replace `v0.0.0` with the tag of the [newest release](https://github.com/bitflight-devops/mcp-json-yaml-toml/releases/latest). Older releases have no hook, and both runners stop with an error if you name one. With a commit that is no release, the hook stops every commit that has a data file, because the program that reads the files is missing.
3. If pre-commit itself runs on Python 3.10 or older, add `language_version: python3.11` below `id: check-data`, or name a newer version that you have. The hook needs Python 3.11 or newer.
4. Run `prek install` or `pre-commit install`.
5. To check the files that you already have, run `prek run check-data --all-files` or `pre-commit run check-data --all-files`.

To move to a newer release later, run the command of your runner:

```bash
prek update --repo https://github.com/bitflight-devops/mcp-json-yaml-toml
pre-commit autoupdate --repo https://github.com/bitflight-devops/mcp-json-yaml-toml
```

Both runners build the package from its source. The source does not have [`jyt-core`](research/blood.md), the program that reads the files, so the build asks for it with Git, first in the repository that `repo` names, and then in this repository on GitHub. Each has 30 seconds to name its programs, and then 10 minutes to send the one for your system. If neither repository sends the program, the build stops with an error, unless GitHub answers that it has none. After an error, the runner builds the hook again at the next commit. Whoever can write to the repository that `jyt-core` comes from can replace it there, also if your `rev` is a commit ID.

If your network blocks github.com, `repo` can name a copy of this repository. The copy has `jyt-core` if you made it with `git clone --mirror`. A plain `git clone` leaves it out. Depending on its server, the copy sends only the program for your system, or the programs for all systems in the first 30 seconds. Those are about 6 MB.

The Git address of this repository for uv or pip needs the tag of a release too, because a package from any other commit has no `jyt-core`.

The build asks the package index of your `uv` or `pip` only for other packages. So a setting that holds back new packages, such as `exclude-newer` of uv, does not hold back a new release of the hook. For that, prek has the setting [`update.cooldown_days`](https://github.com/j178/prek/blob/v0.6.2/docs/reference/configuration.md).

## Set up the hook with husky

Install [uv](https://docs.astral.sh/uv/getting-started/installation/) and [husky](https://typicode.github.io/husky/get-started.html) first. Then add this line to `.husky/pre-commit`:

```bash
git diff --cached --name-only --diff-filter=d -z -- ':(icase)*.json' ':(icase)*.jsonc' ':(icase)*.jsonl' ':(icase)*.ndjson' ':(icase)*.yaml' ':(icase)*.yml' ':(icase)*.toml' | xargs -0 uvx mcp-json-yaml-toml@latest check --
```

Keep `@latest`. Without it, `uvx` can run an older release that it has in its cache. An older release does not know `check`. It starts the server and ends without an error, so the commit passes unchecked.

This line checks the files on the disk. If you add only a part of a file to a commit, an error in that part gets through if the file on the disk is right. prek and pre-commit put the other changes aside first.

## Run the check by hand

```bash
uvx mcp-json-yaml-toml@latest check config.yaml package.json
```

The output has a line for each problem, one for each `valid` YAML file that has an [empty document](tools.md#several-yaml-documents), and a last line that counts the files:

```text
config.yaml: breaks its schema (file:///home/me/shop/.schemas/app.schema.json): Line 1: .port is "eighty", and the schema takes a whole number.
2 files: 1 invalid, 1 valid for an implied schema.
```

If a file breaks an implied schema, indented lines below the problem say [what links the two, and how to find another schema](schema-choice.md#what-a-message-says-about-an-implied-schema).

The exit code is `1` if a result in the next table stops a commit, `2` if the command does not know an argument, and `0` otherwise.

## What stops a commit

| Result                                                                                                                             | Stops the commit                   | Output                         |
| ---------------------------------------------------------------------------------------------------------------------------------- | ---------------------------------- | ------------------------------ |
| The file cannot be parsed, or a YAML file has a key twice in one object                                                            | Yes                                | The reason                     |
| The file breaks an explicit schema                                                                                                 | Yes                                | The errors                     |
| The file is missing, is a folder, or has an unknown ending, or the package has no program that reads files                         | Yes                                | The reason                     |
| The file breaks an implied schema                                                                                                  | No                                 | The errors                     |
| Several schemas fit equally                                                                                                        | No                                 | The list of schemas            |
| The explicit schema is missing, such as a file in `node_modules`, or cannot be used                                                | No                                 | The reason                     |
| The file is `not checked`, or only a part of it, for example because a schema cannot be downloaded or a date in TOML has no quotes | No                                 | The reason                     |
| `.schemas/catalog.json` can be parsed, but is not a schema catalog                                                                 | No                                 | The reason                     |
| `.schemas/config.json` has a mistake, and the schema of the file depends on it                                                     | No                                 | The reason                     |
| A catalog or schema in [another repository](schema-choice.md#schemas-in-other-repositories) cannot be read                         | No                                 | The reason, once               |
| `.schemas/config.json` names a catalog or a folder that cannot be read                                                             | No                                 | The reason                     |
| `.schemas/config.json` has a key that the server does not know                                                                     | Only if the file breaks the schema | The key, once                  |
| Only something [outside the project](#schemas-from-outside-the-project) assigns a schema to the file                               | No                                 | The schema, once for each file |
| A [copy of a schema](#copies-of-schemas) from `MCP_SCHEMA_CACHE_DIRS` was used                                                     | Only if the file breaks the schema | The copy, once                 |
| The list of SchemaStore.org cannot be downloaded, so the schema of a file may be unknown                                           | No                                 | The reason, once               |
| A `.json` file has [comments or trailing commas](tools.md#json-with-comments)                                                      | No                                 | A note                         |
| The file fits its schema, or has none                                                                                              | No                                 | Counted in the last line       |
| The file has a key twice in one object of JSON, or YAML or TOML that other programs can refuse                                     | No                                 | A note                         |
| The check is [turned off](#turn-the-check-off-for-a-file) for the file                                                             | No                                 | Counted in the last line       |

[How a schema is chosen](schema-choice.md) says which schemas are implied. An implied schema can be the wrong one, so it never stops a commit.

A file that is `not checked` does not stop the commit either, and nobody knows whether it is right. The hook prints its output also when it passes, so look there for these files.

The server has a schema for [`.schemas/config.json`](schema-choice.md#schemas-in-other-repositories) itself, so a mistake or an unknown key in that file stops a commit that has it.

The hook reports all errors of a file, also those that an earlier commit already has. The [check after each edit](after-edit-check.md) reports only the new ones.

### Schemas from outside the project

A user schema association, a catalog that you added, and the `.schemas` folders [above the repository and in your home folder](schema-choice.md#folders-outside-the-project) are not in the project. Somebody else with the same files need not have them, so the command does not use them. If [the schema of the file](schema-choice.md#the-order) for `validate` is from one of them, the output names it, and the file is checked without that assignment:

```text
What assigns a schema to this file is not in its project, and the check leaves that out: /home/me/work/shop/data/orders/a.json: https://schemas.example.com/order.json, named by /home/me/work/.schemas/catalog.json
1 file: 1 without a schema.
```

If a public list or an extension has a schema for the file, `check` uses that one as an [implied schema](schema-choice.md#the-order), even if it is the schema that you saved.

The command asks no Git server for what it leaves out. If it needs a shared catalog for that, and this computer has never read the catalog, the output names nothing.

For a file in no Git repository, the folders above it [are the project](schema-choice.md#folders-outside-the-project). The command then uses their `.schemas`, but not the one in the home folder.

To give everyone this check, name the schema in the file or in a [project schema association](schema-choice.md#project-schema-associations).

### Copies of schemas

If a schema has a web address, `validate` can use a [local copy](schema-choice.md#local-copies-of-schemas) of it. `check` leaves out the copies that only your computer has: those from `add_dir`, `scan`, and editor extensions, unless `MCP_SCHEMA_CACHE_DIRS` names their directory too. It uses the schema at the address, and keeps a download for 24 hours. So for up to a day after the schema there changes, two people can get different results, unless both [get the new version](schema-choice.md#get-new-versions-now). If the schema cannot be downloaded again, the last download counts. Without one, the file is `not checked`, and the reason names the copy that was left out:

```text
The check leaves out /home/me/copies/person.json, a copy that only this computer has.
```

To check files without access to the address, everybody needs the schema. The project can have it [beside its catalog](schema-choice.md#schema-files-of-a-project) or in a [source](schema-choice.md#sources-where-the-schemas-with-an-address-are). `check` also uses the copies in the directories of [`MCP_SCHEMA_CACHE_DIRS`](environment-variables.md#formats-and-schemas), and names each one that it used. The first directory there that has a copy counts, also if `add_dir` saved another one:

```text
A copy from MCP_SCHEMA_CACHE_DIRS gives a schema its content: /srv/schemas/person.json: https://acme.example/person.json
1 file: 1 valid.
```

## Turn the check off for a file

Add a line with `-check-data` to `.gitattributes`, such as `chart/templates/** -check-data`. The same line turns off the check after each edit. [Turn the check off for a file](after-edit-check.md#turn-the-check-off-for-a-file) has the rules for the pattern.

If [`MCP_CONFIG_FORMATS`](environment-variables.md#formats-and-schemas) turns a format off, the command does not check files of that format.
