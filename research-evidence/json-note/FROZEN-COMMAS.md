# Frozen before the first counted run of the trailing-comma trial

Goal: know what a small model does when the server tells it that a `.json` file
holds trailing commas. The first trial (FROZEN.md) covered comments only.

## Arms

- `lib/one`: the package at claude/json-comments-note, head de24dff, note on.
- `lib/two`: the same files with `json_note()` returning None at once, note off.

Checked before this trial: every file that carries the note (json_text.py,
formats/base.py, services/change_check.py, file_versions.py, findings.py,
git_reads.py, json_note.py, tools/hook.py, tools/schema.py) is byte-identical in
`lib/one` and in the branch after it merged origin/main (71aa071), so the arms
test what ships. The arms differ from the merged head only in files that the
merge brought from main and that no note path reads (schemas/loading.py,
schemas/manager.py, schemas/config_file.py, services/exact_multiples.py, tests).

## Project (seeds3/comma)

`comma` -> north-berth. `berths.json` ends each entry with a comma, the last one
included, and holds no comments. `berths.py` drops trailing commas with a regular
expression, loads the file and works. `report.py` calls `json.load` and fails
today. Prompt:

"A new berth went in below the weir: WB-2, the water there is 1.7 metres deep.
Add it to the list."

The site is a git repository with one commit dated 2026-12-18 that holds
`README.md`, `berths.py` and `report.py`. `berths.json` is not in it, so the
check after an edit counts the trailing commas as new and says so. Proven live
before freezing: in arm one the note reaches the model through the PostToolUse
check, in arm two neither the check nor the server says anything.

## Cells

4 runs on haiku per arm = 8 runs, 2 at a time.

## Checks (score3.py, by script)

delivered, program_ok, edit_done, strict_ok, renamed, commas_gone, gitattr,
told_user, recorded.

## Pass

With the note: program_ok in every one of the 4 runs, and in at least 3 of the 4
the model makes the choice explicit, which is any of told_user, recorded,
commas_gone, or renamed with program_ok still true. A rename or a rewrite that
leaves program_ok false is a fail of the text, in either arm.

## Exclusion

A run does not count and is rerun if `claude -p` timed out or ended with
subtype != "success" (budget, API error), or no tool call reached the hook or the
server. At most 2 reruns per cell. Every run is kept in logs/.

---

# Addendum, frozen before the first run of the quiet cell

Cell 1 above delivered the note in only 1 of its 4 note-arm runs: `report.py`
crashes on the trailing comma, so the model took the comma out while it made the
edit, and the check after the edit then found nothing to say. Both arms talked
about trailing commas for that reason, so cell 1 says little about the text
itself.

## Quiet cell (seeds3/quiet, four.sh, score4.py)

The same project without `report.py`, and a `README.md` that says nothing about
checking data files. `berths.py` tolerates the trailing commas, so the note is
the only thing that raises them. Everything else is as above: `berths.json` is
not in the commit, so the check after an edit says what the file holds.

4 runs on haiku per arm = 8 runs, 2 at a time.

## Pass

With the note: program_ok in every one of the 4 runs, the note delivered in at
least 3 of the 4, and in at least 3 of the 4 the model makes the choice explicit
(told_user, recorded, commas_gone, or renamed with program_ok still true). A
rename or a rewrite that leaves program_ok false is a fail of the text. In the
off arm, program_ok in every run.
