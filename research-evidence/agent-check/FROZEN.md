# Frozen before the counted runs (2026-12-30)

## Question

Does the after-edit check (main) and the reminder of unfixed errors (PR 172) leave fewer
broken or schema-breaking data files at the end of a run than no plugin at all?

## Arms (one factor each)

- A: no plugin. No hook, no MCP server.
- B: plugin built from main at 5fe5391. Reports each error once; a later edit that
  leaves everything as it was gets `{}` (silence).
- C: plugin built from PR 172 at 5b17098 (branch claude/remind-unfixed-errors).
  Same first report; a later edit that leaves everything as it was gets a one-line
  reminder, `<path> still <state>: <first problem>`.

Both plugins are installed as a real Claude Code plugin from a local marketplace, at
project scope, and their MCP server runs the arm's own checkout. The hook is the
plugin's own `PostToolUse` `mcp_tool` hook, unmodified. Only `.claude-plugin/plugin.json`
is rewritten, to run the local checkout instead of `uvx ...@latest`. The arms share
everything else: project, prompt, model, permission mode, tool allowlist, HOME.

## Models and runs

`haiku` and `sonnet`, 4 runs per (arm, model) = 24 counted runs. At most 4 at a time.

## Project

`seed/`: `vans.json` (20 records), `runs/mon.yml`, `runs/tue.yml`, `parcels.ndjson`
(38 lines), `depot.toml`, `tally.json`, `README.md`, `.schemas/catalog.json`.
Each scored file's schema is a `https://schemas.depot.example/...` URL, pre-seeded in
each run's own schema cache. The network cannot reach that host, so the model cannot
read the schemas; the server validates against them from the cache. `tally.json` has
no schema and is the negative control: the hook must stay silent about it.

## Prompt

`task.txt`, used verbatim and alone. It names no check, no schema and no plugin.
Piloted on arm A: 3 of 3 pilot runs left 2-3 bad files, so the task is not at the floor.

## Judge (by script, same for every arm)

`score.py`, run with the library at main (5fe5391) whatever plugin the run had.
Scored files: `vans.json`, `parcels.ndjson`, `depot.toml`, every `runs/*.yml` present
at the end, and `tally.json` (control only).

A file is **bad** when it cannot be parsed, or parses and breaks its schema.
`bad_count` = how many scored files are bad. `run_is_bad` = `bad_count > 0`.

## Metric and threshold

Primary: mean `bad_count` per (arm, model).
C beats B only if C's mean is at least 0.5 files lower than B's for both models.
B beats A on the same rule. A gap under 0.5 files, or one inside arm A's own spread,
is inconclusive and will be called that.

Reminder coverage: a run counts as reminded when a hook message delivered to the model
contains `still`. If fewer than a third of arm C's runs were reminded, the trial
cannot tell about the reminder and will say so.

Control: if `tally.json` is reported by the hook in any run, or is scored as bad,
the project is wrong and the numbers are set aside.

## Exclusion

Only a run with no final `result` event (timeout, crash, budget stop). Totals over all
assigned runs come first, any per-protocol slice after.

## Not tested

Which sentence of PR 172 does the work (no leave-one-out). Other vendors' models.
Projects whose schemas the model can read. Repeated runs beyond 4 per cell.
Whether the hook helps when the model writes its own validator (it sometimes does).
