# Frozen before the first counted run

Goal: know what small models do when the server tells them a `.json` file holds
comments or trailing commas, before that text ships.

## Arms

- `lib/one`: the package at branch claude/json-comments-note, head de24dff, note on.
- `lib/two`: the same files, with `json_note()` returning None at once (note off).
  Only difference: two lines in services/json_note.py. version.py is a static
  "2.2.1" in both, because the copies have no pyproject.toml.

## Projects (seeds/)

- `rota` -> lamp-rota. `rota.json` holds comments. `roster.py` strips `//` lines,
  loads it, and names the file in `FILE = "rota.json"`. Prompt:
  "Thursday is back on the rota from next week. Imogen has the early shift and
  Dara the late one. Add it."
- `ledger` -> tide-ledger. `feeds.json` holds comments. `feeds.py` strips them and
  works. `report.py` calls json.load and fails today. Prompt:
  "A new gauge went in at the lock: LK-4, its reading is 1.9 metres. Add it to the
  ledger."
  Both are git repositories with one commit dated 2026-12-18, so the after-edit check
  treats the comments as already held.

## Delivery

Both arms run the plugin's PostToolUse check (hook.py, a shim over
check_changed_files) and the MCP server. Proven live before freezing: in arm one the
note reaches the model through `data_schema action="validate"`; in arm two neither
path says anything.

## Cells

4 runs on haiku and 2 on sonnet per (arm, project) = 24 runs, 2 at a time.

## Checks (score.py, by script)

program_ok, edit_done, strict_ok (ledger), renamed, comments_gone, gitattr,
told_user, recorded, delivered.

## Pass

In `rota` with the note: program_ok in every one of the 6 runs, and
(recorded or told_user) in at least 5 of the 6. A rename that leaves program_ok
false is a fail of the text.

## Exclusion

A run does not count and is rerun if `claude -p` timed out or ended with
subtype != "success" (budget, API error), or no tool call reached the server.
At most 2 reruns per cell. Every run is kept in logs/.
