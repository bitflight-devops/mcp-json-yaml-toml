# The check after each edit

After an agent edits a JSON, JSON Lines, YAML, or TOML file, the plugin checks it and tells the agent what is wrong. It never blocks or undoes an edit. To install the plugin, see [Add the server to your client](clients.md).

## Which files it checks

- A file that the agent changes with its edit tools
- A file that a shell command changes, if the command names the file

The check does not read a file over these limits. It says so once, and names the call that checks the file:

| Format                     | Limit |
| -------------------------- | ----- |
| JSON                       | 10 MB |
| JSON Lines, TOML, and YAML | 1 MB  |

## Broken files

A broken file cannot be parsed, or its text is not UTF-8. The check needs no schema for it. It compares the file with the last Git commit from before the edit:

| In the last commit       | When the check reports the file                                                                        |
| ------------------------ | ------------------------------------------------------------------------------------------------------ |
| The file could be parsed | It is broken now, unless it is a template in a template folder.                                        |
| The file did not exist   | It is broken, unless it is a template.                                                                 |
| The file was broken      | It is still broken, unless it is a template, or a YAML file in which a repeated key is the only fault. |
| The file had content     | It is empty now.                                                                                       |

These rules complete the table:

- A template has `{{`, `{%`, `<%`, or `<$` in its text. `${{ }}`, which GitHub uses, does not count.
- A template folder has the name `templates`, or its path or the name of the file has `{{` in it.
- In JSON Lines, each line counts on its own. The check leaves out a broken line that stands unchanged in the last commit.

Outside a Git repository, every file counts as new.

Comments and trailing commas do not break a JSON file. For TOML, the same rules apply as for [`validate`](tools.md#validate).

## Schema errors

If the file has a schema, the check reports what breaks it. It leaves out the errors that the last commit had too. [How a schema is chosen](tools.md#how-a-schema-is-chosen) describes how the server finds the schema.

| What the server knows about the schema                                          | What the check reports                        |
| ------------------------------------------------------------------------------- | --------------------------------------------- |
| Somebody chose it for the file                                                  | The errors                                    |
| Only the name of the file points to it                                          | The errors, with the words "guessed schema"   |
| Several schemas fit equally                                                     | The list of schemas. The file is not checked. |
| A chosen schema is a file on this machine that is missing or not a valid schema | The reason. The file is not checked.          |
| `.schemas/catalog.json` of the project cannot be used                           | The reason. The file is not checked.          |
| A schema cannot be downloaded                                                   | Nothing                                       |
| The check needs a link in the schema that cannot be resolved                    | Nothing                                       |
| No schema fits                                                                  | Nothing                                       |

## Repeated errors

The check reports everything that is wrong with a file once. After a later edit, it depends on what changed:

| After the edit                                     | What the check sends                                                                  |
| -------------------------------------------------- | ------------------------------------------------------------------------------------- |
| Something that is wrong with the file is different | The full report again                                                                 |
| Everything that is wrong is as before              | A reminder of up to 300 characters, with the first error and the number of the others |
| The errors come from a guessed schema              | Nothing, if they are as before                                                        |
| Nothing is wrong                                   | Nothing                                                                               |

The server process keeps what the check reported. A session that starts a new process, also when you resume it, gets the full report again.

## Time limits

| Client      | Limit                                                                                                             |
| ----------- | ----------------------------------------------------------------------------------------------------------------- |
| Claude Code | 30 seconds for each check                                                                                         |
| Codex       | 15 seconds for each check                                                                                         |
| OMP and Pi  | 12 seconds for each check. After a slower one, the check is off until the session ends, and the agent is told so. |

OMP and Pi start a server process of their own for the check. If it cannot start within 8 seconds, for example without a network, the agent works without the check.
