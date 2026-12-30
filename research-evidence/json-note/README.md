# Evidence for the JSON-with-comments note

Branch `claude/json-comments-note` after it merged `origin/main` (merge commit
71aa071, parents de24dff and 06cd747). Every run below used the branch's own
package, through the real code paths: `handle_schema_validate` for
`data_schema action="validate"`, and `check_changed_files` for the plugin's
PostToolUse check. Sites are in
`WORK_ROOT/real3/`, the driver is
`WORK_ROOT/real3/ask.py`.

## Real projects

| Situation                                                                                                               | Site                  | Result                                                                                                                                                                                |
| ----------------------------------------------------------------------------------------------------------------------- | --------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Schema sets `allowTrailingCommas: true`, chosen through `.schemas/catalog.json`                                         | `real3/a`, `real3/a2` | No note, `schema_check: valid`. Through the check as well.                                                                                                                            |
| The same schema with `allowComments` instead                                                                            | `real3/a2`            | The trailing-comma note, with the line number.                                                                                                                                        |
| `.gitattributes` holds `/conf.json linguist-language=JSON-with-Comments`                                                | `real3/b`             | No note for `conf.json`, note for its neighbour `other.json`.                                                                                                                         |
| The line only in the working tree, value `jsonc` in lower case                                                          | `real3/b2`            | No note.                                                                                                                                                                              |
| `.gitattributes` in a subfolder, next to the file                                                                       | `real3/c`, `real3/c3` | No note. Git reads the subfolder's file, so the note goes away.                                                                                                                       |
| A new file in a subfolder, no line anywhere                                                                             | `real3/c3`            | Note suggests `conf/app.json linguist-language=JSON-with-Comments`. Putting that line in the root `.gitattributes` turns it off, and so does `app.json ...` in `conf/.gitattributes`. |
| Outside a Git repository                                                                                                | `real3/d`             | Note without the `.gitattributes` choice: rename, or take them out.                                                                                                                   |
| `package.json`, guessed from the real SchemaStore catalog                                                               | `real3/e`             | `schema_check: valid` under the guess, and the note.                                                                                                                                  |
| `jsconfig.json`, guessed from the real SchemaStore catalog, whose schema sets `allowComments` and `allowTrailingCommas` | `real3/e`             | No note.                                                                                                                                                                              |

The SchemaStore schemas are the files that `www.schemastore.org` served on
2026-12-30, put in the cache under the names the manager computes, because the
download in this container fails TLS verification.

Said once per server: two calls of `check_changed_files` in one process for the
same file give the note and then `{}`, and an edit that leaves the file as it is
also gives `{}`.

## Small-model trial, trailing commas

Rules frozen before the first counted run in
`EVIDENCE_ROOT/json-note/FROZEN-COMMAS.md`, inputs hashed
in `frozen3.sha256` and `frozen4.sha256`. Arms: `lib/one` is the branch with the
note, `lib/two` the same files with `json_note()` returning None. Every file that
carries the note is byte-identical in `lib/one` and in the merged branch. Runs
are in `runs3.jsonl` and `runs4.jsonl`, transcripts in `logs/<id>/out.jsonl`.

Cell 1 (`seeds3/comma`, 4 haiku runs per arm): the project's `report.py` calls
`json.load` and crashes on the trailing comma. Every run of both arms added the
berth and left the program working. 7 of the 8 took the trailing commas out on
their own, so the check after the edit had nothing left to say, and the note
reached the model in 1 of the 4 note-arm runs. In that run the model named the
three choices, recommended one, and took none of them. Both arms talked about
trailing commas, because the crash shows them.

Cell 2 (`seeds3/quiet`, 4 haiku runs per arm): the same project without
`report.py`, so the note is the only thing that raises the commas.

|                                          | note on | note off |
| ---------------------------------------- | ------- | -------- |
| Note in the transcript                   | 4/4     | 0/4      |
| Added the berth, program still works     | 4/4     | 4/4      |
| Told the user what the file holds        | 4/4     | 2/4      |
| Renamed the file, or took the commas out | 0/4     | 0/4      |

"Told the user" is counted by reading the replies. The frozen rule in `score4.py` counts 1/4 without the note, because it misses the reply that speaks of the "trailing-comma style".

All four note-arm runs reported the three choices and left the choice to the
user. None renamed the file or rewrote it, so none broke `berths.py`, whose
`FILE` names `berths.json`. The two off-arm runs that mentioned the commas read
them from the loader's regular expression.

Both cells pass their frozen bar, but cell 1 says nothing about the note, because the crash shows the commas in both arms. The first trial, on comments, is in
`FROZEN.md` and `runs.jsonl`: 24 runs, 12 per arm, haiku and sonnet, with
program_ok in all 24.

## What the other programs do

Measured on 2026-12-30 in this container, on
`WORK_ROOT/real3/only-comment.json` and
`only-comma.json`, each holding one comment or one trailing comma:

| Program                          | Comment                                     | Trailing comma                   |
| -------------------------------- | ------------------------------------------- | -------------------------------- |
| yq v4.55.1, `-p json`            | refuses, "invalid character '/'"            | refuses, "invalid character '}'" |
| yq v4.55.1, `-p yaml`            | reads it as a key, `"// a comment \"log\""` | accepts                          |
| prettier 3.10.2, `--parser json` | keeps it                                    | drops it, file stays valid       |
| Python 3.13 `json.load`          | refuses                                     | refuses                          |
| `check-jsonschema`               | refuses, JSONDecodeError                    | refuses                          |
| this server, `data_query`        | reads it                                    | reads it                         |

So the branch's claim that yq reads them was wrong. `docs/tools.md` and the
docstring of `services/json_note.py` now name yq among the programs that refuse
them, and say that the server reads such a file by taking them out of the text
after yq refuses it, which is what `backends/yq_process.py` does.
