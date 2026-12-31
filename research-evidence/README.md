# Research evidence

This folder holds what a person needs to check or repeat the measurements in `docs/research`. It lives on its own branch, so that a checkout of `main` stays small.

## Recount the published numbers

```bash
uv run python research-evidence/check_counts.py
```

The script recomputes the main counts from the files here and compares them with the documented ones. It needs no network and no clones.

## Find the script for a question

| Question                                                                      | Folder                        | Start with                                                                                | Results                                                              |
| ----------------------------------------------------------------------------- | ----------------------------- | ----------------------------------------------------------------------------------------- | -------------------------------------------------------------------- |
| Which files fail to parse in public repositories, and which edits break one?  | `hook`                        | `check_q1.py`, `scripts/scan_corpus.py`, `scripts/hist_scan.py`, `scripts/break_files.py` | `*.counts.tsv`, `hist.changes.jsonl`                                 |
| Does the first rule hold on other repositories?                               | `validate-hook`               | `SELECTION.txt`, `held.py`, `final.py`                                                    | `final.out.txt`, `held.reports.jsonl`                                |
| Which of four frozen rules is best on unseen repositories?                    | `validate-hook2`              | `RULES.txt`, `s/rules2.py`, `measure.py`, `final2.py`                                     | `result.txt`, `labels1.tsv`, `labels2.tsv`                           |
| Does a failed fix give the same message?                                      | `hook`                        | `scripts/same_message.py`                                                                 | printed                                                              |
| Does the check after an edit help agents?                                     | `agent-check`                 | `FROZEN.md`, `task.txt`, `run.sh`, `score.py`                                             | `RESULTS.md`, `HOOK-LIVE.md`                                         |
| Do repeats help agents? (dropped)                                             | `hook/trial`                  | `PROMPT.txt`, `kit/setup_trial.py`, `kit/score_trial.py`                                  | none kept                                                            |
| How do readers and programs treat an unquoted date?                           | `values`, `validate-values`   | `readers`, `proto/datecheck.py`, `p/fmt.py`                                               | `validate-values/r/*.out.txt`                                        |
| How many files with YAML tags are blamed, and which mistakes are found?       | `values`                      | `proto/run.py`, `proto/mut.py`, `proto/sum.py`                                            | `out/run.tsv`, `out/mut.counts.tsv`                                  |
| Were the numbers on tags right?                                               | `validate-values`             | `orig.py`, `md.py`, `lint.py`, `p/obj.py`                                                 | `*.out.txt`, `o/obj*.json`                                           |
| How common are long whole numbers, and does the change keep them exact?       | `numbers`, `validate-numbers` | `freq.py`, `big.py`, `eq2.py`, `realbig.py`, `perf2.py`                                   | `result_*.txt`, `real.txt`                                           |
| Does a lookup in Python give what `yq` gives, with exact numbers?             | `numbers-python`              | `freeze.py`, `run_table.py`, `diff_run.py`, `measure.py`                                  | `results.txt`, `expected.json`                                       |
| Which key does a message name under `anyOf` or `oneOf`?                       | `wording/w`                   | `corpus.py`, `facts.py`, `measure.py`, `texts.py`, `harm.py`                              | `test.txt` (frozen version), `v3_*.txt` (final), `rows_*.counts.tsv` |
| Which key does the server name now?                                           | `which-key/server`            | `measure.py`                                                                              | `results.tsv`                                                        |
| Does the server name a forbidden key?                                         | `which-key/forbidden`         | `forbid.py`, `random_forms.py`, `order.py`                                                | `README.md`                                                          |
| How is a value checked that only its program understands?                     | `uncertain`                   | `DEFINITIONS.md`, `fuzz3.py`, `run_arm.py`, `truth.py`                                    | `COMPARISON.md`, `out`                                               |
| Which tools earn their place?                                                 | `tools`, `validate-tools`     | `PLAN.md`, `tasks.py`, `report.py`, `mutate.py`                                           | `report.out.txt`, `jobs.out.txt`                                     |
| Does the note about comments and trailing commas reach the user?              | `json-note`                   | `one.sh`, `score.py`, `score3.py`, `score4.py`                                            | `README.md`, `runs*.jsonl`                                           |
| When is a broken file with template marks a mistake?                          | `template-marks`              | `reported.py`, `mistakes.py`                                                              | `README.md`, `answers.jsonl`                                         |
| Do agents turn the check off for a real mistake?                              | `ignore-line`                 | `setup.py`, `count.py`                                                                    | `README.md`, `results.tsv`                                           |
| Does the first check with `jsonschema-rs` change any result?                  | `first-check`                 | `direct.py`, `public.py`, `diff.py`, `bench.py`                                           | `README.md`                                                          |
| Does the query language matter to agents, and does `data_query` beat a shell? | `query-language`              | `PLAN.md`, `make.py`, `run.py`, `grade.py`                                                | `report.out.txt`, `sessions.jsonl`, `failed-queries.jsonl`           |
| How do other projects solve the hard parts?                                   | `other-projects`              | the commands in each file                                                                 | the output in each file                                              |

`wording/old_scripts` holds the first prototype and the helpers that the scripts in `wording/w` import.

## Run a script again

1. Copy the folder and remove the added `.txt` ending from each name such as `held.py.txt`. The commit hooks lint Python, and these one-off scripts are kept as they ran.
2. Replace the placeholders in the copies: `EVIDENCE_ROOT` is the copy, `REPO_ROOT` is a checkout of this repository, and `WORK_ROOT` is any scratch folder.
3. Fetch the repositories that the script reads. The lists are `hook/fetch.log.txt` with commits, `validate-hook/pick.*.log.txt`, `validate-hook2/attempts.jsonl`, and `values/repos.tsv`.

`values/proto/run.py` and `wording/w/measure.py` measured commit `4037832` of this repository.

## What is missing

- **Clones and copied files of other projects.** For `values/repos.tsv`, 10 of the 27 folders have a recorded commit. The owners and commits of the 13 repositories in `numbers` were not recorded. `numbers/result_freq.txt` has their names.
- **Large result files.** The files that end in `.counts.tsv` hold the same rows, grouped and counted. `values/out/run.tsv` holds the number of errors for each file instead of their texts. `check_q1.py`, `final.py`, and `sum.py` need the full files.
- **Logs and transcripts of the agent trials.** `first.py`, `jobs.py`, `report.py`, and `score_trial.py` need them.
- **The diffs that the labels were read from.** `validate-hook2/tolabel1.jsonl` and `validate-hook2/tolabel2.jsonl` name the commit and path of each one.
- **The cases for `anyOf` and `oneOf`.** `corpus.py` and `fresh.py` build them from SchemaStore and four other projects.
- **A helper of `numbers/sv.py`.** The script reads a file outside this folder.

## Frozen files

The rules, the label guide, the selections, and the labels in `validate-hook2` still match the hashes in its `*.sha256` files. Paths were replaced in all scripts, so `wording/w/facts_v1.py.txt` no longer matches `frozen.sha`, although its rules are unchanged.
