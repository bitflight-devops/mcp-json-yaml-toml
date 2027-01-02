# The check after each edit

After an agent changes a JSON, JSON Lines, YAML, or TOML file with an edit tool, the plugin checks the file and tells the agent what is wrong. It never blocks or undoes an edit. To install the plugin, see [Add the server to your client](clients.md).

## Which files it checks

The check runs after these edit tools:

| Client      | Tools                                                                 |
| ----------- | --------------------------------------------------------------------- |
| Claude Code | `Edit` and `Write`                                                    |
| Codex       | `apply_patch`, also when the agent calls it as a command in the shell |
| OMP and Pi  | `edit` and `write`                                                    |

It does not see a file that a shell command or another program changes. The [check before a commit](commit-hook.md) covers such a file if you set it up and the file is part of the commit.

In OMP, the setting `edit.mode` has two gaps:

- With `hashline` or `patch`, the check does not see the new file when an edit moves a file.
- With `magic`, the check needs OMP 19.9.1 or newer. An older version does not say which files an edit changed.

In OMP and Pi, the plugin starts the check only if a name in the edit has one of the [known endings](tools.md#formats) in small letters. So it skips `App.JSON`, and a link `notes` that leads to `notes.json`.

A file that Git ignores, or that is outside a repository, is not part of a commit. If a shell command changes it, neither of the two checks reads it. The agent can still check it with [`validate`](tools.md#validate).

The check uses the same program as `validate`, and says the same about a file. If that program does not run on the computer, the check says so once for each file.

## How it finds what an edit changed

The check compares the file with the last Git commit from before the edit. Codex does not say how long an edit took. There, the check uses the last commit that is more than two minutes old.

Outside a Git repository, every file counts as new.

## Broken files

A broken file cannot be parsed. The check needs no schema for it:

| In the last commit       | When the check reports the file                                                                                          |
| ------------------------ | ------------------------------------------------------------------------------------------------------------------------ |
| The file could be parsed | It is broken now.                                                                                                        |
| The file did not exist   | It is broken.                                                                                                            |
| The file was broken      | It is still broken. A YAML file is left out if its only fault is repeated keys, and the last commit had as many or more. |
| The file had content     | It is empty now.                                                                                                         |

These rules complete the table:

- The text and the folder of a file make no difference. A template that does not parse is broken too.
- In JSON Lines, each line counts on its own. The check leaves out a broken line that stands unchanged in the last commit.
- A file with text that is not UTF-8 is broken too.

Comments and trailing commas do not break a JSON file, but they do break a line of JSON Lines.

If an edit brings the first comment or the first trailing comma into a `.json` file, the check sends a note about it once. [JSON with comments](tools.md#json-with-comments) describes the note. The check also sends a note once if an edit adds one of these, with which the file can still be read:

- a key that is there twice in one object of a JSON file
- a line of YAML that is not indented enough
- a list or an object as a key in YAML
- a `<<` in YAML whose value cannot be merged, because it is no object and no list of objects
- a form that TOML 1.1 allows and TOML 1.0 does not: a line break inside `{...}`, a comma before its `}`, the escapes `\e` and `\x`, or a time without seconds

Each of these is known by its kind and its key path, without the position in a list. So the note does not come again if you change the value there or move it. It comes again if there is one more than at the last check. A line that is not indented enough belongs to the last key before it. The note on a list or an object as a key names no key, so it comes only once.

## Schema errors

If the file has a schema, the check reports what breaks it. It does not list the errors that the last commit had too, and says how many it left out. If the file in the last commit named another schema or could not be read, the check lists all errors, and says that it does not know which are new. [How a schema is chosen](schema-choice.md) describes how the server finds the schema.

| What the server knows about the schema                                                                                                                  | What the check reports                                                                                            |
| ------------------------------------------------------------------------------------------------------------------------------------------------------- | ----------------------------------------------------------------------------------------------------------------- |
| It is explicit                                                                                                                                          | The errors                                                                                                        |
| It is implied                                                                                                                                           | The errors, and below them [lines about the schema](schema-choice.md#what-a-message-says-about-an-implied-schema) |
| Several schemas fit equally                                                                                                                             | The list of schemas. The file is not checked.                                                                     |
| An explicit schema is a file on this machine that is missing or not a valid schema                                                                      | The reason. The file is not checked.                                                                              |
| `.schemas/catalog.json` is broken                                                                                                                       | The reason. The file is not checked, unless it names its schema itself.                                           |
| `.schemas/config.json`, the [side file](schema-choice.md#schemas-in-other-repositories), is broken                                                      | The reason. The file is not checked, unless its schema needs no side file and has no web address.                 |
| The catalog or the schema is in [another repository](schema-choice.md#schemas-in-other-repositories) that cannot be reached, and the server has no copy | The reason. The file is not checked.                                                                              |
| That repository cannot be reached, and the server has saved what it needs from it                                                                       | The errors                                                                                                        |
| The side file has a key that the server does not know                                                                                                   | The errors, and the key. Nothing if there are no errors.                                                          |
| Something [outside the project](schema-choice.md#the-order) assigns it, such as a user schema association or a catalog in the home folder               | The errors, and that the commit check leaves the assignment out. Nothing if there are no errors.                  |
| Its content is from a [local copy](schema-choice.md#what-a-reply-says-about-a-copy)                                                                     | The errors, the copy, and whether the commit check leaves the copy out. Nothing if there are no errors.           |
| The file with the user schema associations is broken                                                                                                    | The reason. The file is not checked, unless the file itself or the project names its schema.                      |
| An implied schema, or one from the web, cannot be downloaded or is not a valid schema                                                                   | The reason. The file is not checked.                                                                              |
| The schema cannot check a part of the file, for example because a link in the schema cannot be resolved                                                 | The reason. The file is not fully checked.                                                                        |
| The schema [cannot decide](tools.md#validate) about a value, such as `!Ref x` in YAML or a TOML date without quotes                                     | Nothing if there are no errors. Otherwise, the value and the reason below the errors.                             |
| No schema fits, but a list of schemas could not be loaded, such as the one of SchemaStore                                                               | The reason. The file is not checked.                                                                              |
| No schema fits, and every list was searched                                                                                                             | Nothing                                                                                                           |
| No explicit schema fits, and a side file lets [no implied one](schema-choice.md#explicit-only-files-that-get-no-implied-schema) count                   | Nothing                                                                                                           |
| The file [turns its schema off](schema-choice.md#turn-the-schema-of-a-yaml-file-off), and no other one is explicit                                      | Nothing                                                                                                           |

A JSON file without a value is broken. If a YAML file is empty or holds only comments, it counts as `null`, and such a TOML file as a table without keys. So the check reports a required key that was commented out. If a JSON Lines file is empty, there is no value to compare with a schema.

The check does not compare the side file itself with the last commit, so it also reports what was wrong there before.

## Turn the check off for a file

A line in `.gitattributes` turns the whole check off for the files that it names:

| What to name                   | Line                                                                                  |
| ------------------------------ | ------------------------------------------------------------------------------------- |
| One file                       | `recipe/meta.yaml -check-data`                                                        |
| A folder and the folders in it | `chart/templates/** -check-data`                                                      |
| One file to check again        | `chart/templates/app.yaml check-data`, somewhere below the line that names the folder |

The full report on a file that cannot be parsed names the line for that file, and the `.gitattributes` to add it to. It leaves the line out if the file already has a `check-data` value in `.gitattributes`.

- `chart/templates/` without `**` matches nothing.
- Each pattern needs a line of its own. If `.gitattributes` does not end with a line break, the report says to start with one. Without it, the new text joins the last line, and can turn the check off for other files.
- The line works before you commit it. Another worktree gets the line only from a commit.
- The file has to be in a Git repository.
- For a symbolic link, name the file that it leads to.
- [`validate`](tools.md#validate) still checks the file. The [check before a commit](commit-hook.md) does not.

### Helm templates need a close look

A Helm template can be correct and still not parse, because it becomes YAML only when Helm fills it in. A report on one does not have to mean a mistake.

To turn the check off for all templates of a chart in the folder `chart`, add this line to the `.gitattributes` in the top folder of the repository:

```text
chart/templates/** -check-data
```

With this line, the check reports no real mistake in that folder either.

## Repeated reports

The first report on a file lists the faults as [`validate`](tools.md#validate) does: up to 3 of the same kind, in up to 20 sentences, and how many more there are. After a later edit of the same file, the check compares all faults of the file with those at its last check:

| New result                                                                                       | What the check sends                                    |
| ------------------------------------------------------------------------------------------------ | ------------------------------------------------------- |
| Other faults than before, or the same one with another value, or a broken line with another text | The full report again, without what the last commit had |
| The same faults in a broken file or from an explicit schema                                      | A reminder of one line, with the first fault            |
| The same errors from an implied schema, also if the number of other schemas changed              | Nothing                                                 |
| The same reason why the file was not checked                                                     | Nothing                                                 |
| Nothing is wrong                                                                                 | Nothing                                                 |

A fault is the same if the rule, the key path, and the value are the same. Its line does not count, and neither does its position in a list, because nobody can tell a moved item from a new mistake there. So `.ports[0]` and `.ports[1]` with the same wrong value are the same fault, but both together are one more than before. The check counts them, and reports again if there are more or fewer. In a broken file, the reason and the text of the line count.

If the last check said nothing about the file, because the last commit had the same faults, there is nothing to remind of. Then a fault that the commit has no longer, such as after a change of the branch, gets the full report.

The server process keeps what the check reported. A session that starts a new process, also when you resume it, gets the full report again.

## Limits of one check

A report lists up to 3,000 characters of faults for one file, and then says how many more there are. It has up to 9,000 characters for all files. If the report on a file no longer fits, the check gives only the name of the file. After 6 seconds, it begins no other file and names the files that are left, also one whose [check is off](#turn-the-check-off-for-a-file). The names come on top of the 9,000 characters. A check ends after 22 seconds. A file that is not finished by then is not checked, and the check says so. If only the comparison with the last commit is not finished, the check lists all faults of the file, and says that it does not know which are new.

Each client also stops a check that takes too long:

| Client      | Limit                                                                                                             |
| ----------- | ----------------------------------------------------------------------------------------------------------------- |
| Claude Code | 30 seconds for each check                                                                                         |
| Codex       | 25 seconds for each check                                                                                         |
| OMP and Pi  | 25 seconds for each check. After a slower one, the check is off until the session ends, and the agent is told so. |

OMP and Pi start a server process of their own for the check. An edit waits up to 8 seconds for that process. If the process takes longer to start, the check begins to work once it is up. If the process ends, for example because there is no network to download it, the agent works without the check.
