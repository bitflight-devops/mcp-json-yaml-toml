# Does the query language matter?

The evidence for `docs/research/query-language.md`.

- `PLAN.md`: the groups, the files, the scores, and the rules for the decision, written before the first counted session. `FROZEN.txt` has the hashes and the time.
- `make.py`: writes the files, `questions.json`, and `truth.json`. It reads the `uv.lock` of commit `71e5f2b` as `packages.toml`.
- `run.py`: runs the sessions. `python3 run.py full 6` runs 138 of them, six at a time.
- `server-b.patch.txt`: the change that makes `data_query` run `jq` in group B.
- `grade.py`: scores the transcripts. `report.out.txt` is its output.
- `sessions.jsonl`: one line for each session, with its answers, marks, calls, failed calls, cost, and seconds.
- `failed-queries.jsonl`: each failed call to the server. `jq_runs_it` says whether `jq` 1.7 runs the expression on the same data.
- `export.py`: wrote the two `.jsonl` files.
- `second-reader`: the scripts of the second reader, which did not use ours.

The transcripts are not here. `grade.py`, `export.py`, and the scripts of the second reader need them.

The added `.txt` endings keep the commit hooks from changing the files. The hook still removed a space at the end of a line in `grade.py`, so its hash no longer matches `FROZEN.txt`.
