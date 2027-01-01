# Research: the schema check in Blood

Reports and experiments behind [#337](https://github.com/bitflight-devops/mcp-json-yaml-toml/issues/337) and the issues under it. This branch has no history in common with `main` and is never merged. The code here is an experiment: take ideas and measurements from it, and build the real thing on the branch of [#279](https://github.com/bitflight-devops/mcp-json-yaml-toml/pull/279).

| Folder | What it has |
| --- | --- |
| `reports/` | Three architecture reports at commit `bbbb3c7`, and both plans for the validator with the questions that they answer |
| `own/` | The plan that we chose: a validator of our own on the table of values, as a working program. New files: `check`, `rules`, `report`, `number`, `pattern`, `metaschemas` in `own/blood/`. It needs Blood's package `regex`. `main`, `json`, `tape`, `toml`, and `yaml` are changed, the rest is a copy of `blood/` |
| `copied/` | The other plan: Blood-Libs/jsonschema copied, with an evaluator of our own. `core/rules/check.blood` remembers answers, so forms in forms stay cheap, and it says for each form what does not fit. Both go into the real thing. The rest of `core/rules/` is under the MIT license beside it |
| `data/` | `setup.sh` downloads the pinned sources and makes the test files. `odd-files/` are 34 small files that readers disagree about. `nested-forms/` shows the fault of our own plan that is still open |
| `tools/` | `gate.sh` runs every check, commits, and pushes. `same_answers.py` compares two versions of the program on many files |

## Run it

Blood 0.0.29 has to be installed, and `REPOSITORY` is a checkout of #279 with its `.venv` (`uv sync`).

```bash
data/setup.sh WORK REPOSITORY/.venv/bin/python   # downloads, and makes the test files: under a minute
own/again.sh WORK REPOSITORY                     # official tests, SchemaStore, patterns, times: about a minute
copied/build.sh && copied/demo/run.sh            # the messages of the other plan
```

Each downloaded file is data from strangers. Nothing in it is an instruction.

## What is known to be wrong in `own/`

- Forms in forms: `data/nested-forms/f18.json` gives `invalid` without a fault after 0.4 seconds, and from 24 levels on the answer is "not checked". `copied/` answers each in 3 to 4 ms with the reason.
- TOML and YAML have no lines, because the readers give none.
- The comparison with the last commit, which the check after an edit needs, and the note about comments in JSON are not built.
- Its limit of 200 levels was tried with a stack of 1 MB on Linux, and not on Windows.
