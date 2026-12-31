# Why we removed five tools

The server no longer has `data_merge`, `data_convert`, `constraint_validate`, `constraint_list`, and `data_diff`. This page explains why. The first four went first, and `data_diff` went later.

## The question

Each tool takes room in an agent's context, and each has code to maintain. A tool earns its place when agents do the job better with it than with `yq`, `jq`, or Python.

## The options

Keep a tool as it is, repair it, or remove it. We wrote the jobs and the rules for the decision before the first run.

## The choice

| Tool                                                              | Choice                                     | How sure                     |
| ----------------------------------------------------------------- | ------------------------------------------ | ---------------------------- |
| `constraint_validate`, `constraint_list`, the `lmql://` resources | Remove                                     | High                         |
| `data_merge`                                                      | Remove                                     | High for agents with a shell |
| `data_convert`                                                    | Remove. `data_query` did the same job then | Medium                       |
| `data_diff`                                                       | Keep and repair at first, then remove      | Low to medium                |

Each removal was a breaking change. `data_query` went too. [Another test](query-language.md) has the reasons.

## The evidence

12 agents of one small model did the same 15 jobs each. Four had only the programs `yq` 4.55.1, `jq`, and Python. Four were told to use the server's tool. Four could choose.

| Jobs done right                       | Programs only | Told to use the tool | Free to choose |
| ------------------------------------- | ------------- | -------------------- | -------------- |
| All 15 jobs                           | 58 of 60      | 52 of 60             | 59 of 60       |
| Merge a file with comments and `"NO"` | 4 of 4        | 1 of 4               | 4 of 4         |
| Merge a CloudFormation file           | 4 of 4        | 3 of 4               | 4 of 4         |
| JSON to YAML with `"NO"` and `"on"`   | 2 of 4        | 0 of 4               | 3 of 4         |
| The other 12 jobs                     | 48 of 48      | 48 of 48             | 48 of 48       |

The table counts final results. Agents often noticed a wrong answer from the server and repaired it with their own program.

The score for JSON to YAML is strict. It counts the git hash `12e4567` as wrong without quotes, because YAML 1.2 reads it as a number and PyYAML does not.

- **Agents did not choose merge or the constraint tools.** With a free choice, they used `data_merge` in 0 of 20 jobs and the constraint tools in 0 of 8. They used `data_convert` in 0 of 16 and `data_diff` in 5 of 16.
- **The constraint check gives wrong answers.** `yq`'s own documentation has 349 expressions that run without an input file. The check accepts 38 of them. It also accepts 9 of 15 that we broke on purpose. Only a run of the expression gives the real answer.
- **`data_diff` was wrong in two of the four comparison jobs.** In all 4 runs with 19-digit ids it missed 2 of 3 changes. In all 4 runs that ignored the order of a list, it said "Files are identical" for files that differ. The agents caught all 8 wrong answers with their own Python. A repair made it find all changes in long ids. Until it was removed, `ignore_order` still ignored how often an item occurs.
- **Merge loses comments.** `yq` keeps them. The server's tool was better in one job. It kept 19-digit ids in JSON, which `yq` rounds and `jq` 1.7 does not.
- **The tools cost text.** The five are 4,111 of the 10,001 characters in all tool definitions.

## What to use instead

| Job          | Command                                                                                                                                 |
| ------------ | --------------------------------------------------------------------------------------------------------------------------------------- |
| Merge YAML   | `yq --yaml-fix-merge-anchor-to-spec 'explode(.) *c (load("b.yaml") \| explode(.) \| (.. \| select(kind != "scalar")) style="")' a.yaml` |
| Merge JSON   | `jq -s '.[0] * .[1]' a b`                                                                                                               |
| YAML to JSON | `yq --yaml-fix-merge-anchor-to-spec -o=json . file`                                                                                     |
| TOML to JSON | `python3 -c 'import json, sys, tomllib; print(json.dumps(tomllib.load(sys.stdin.buffer), default=str, allow_nan=False))' < file`        |

Use `jq` 1.7 or newer. JSON has no infinity or NaN, so the command for TOML gives an error for them. In the command that merges YAML, values of `b.yaml` win, and its lists replace those of `a.yaml`. Compare tags such as `!Ref` and the comments with the first file afterward, because some can change or move.

The shorter `yq '. * load("b.yaml")' a.yaml` is not in the table. It can lose data, or write YAML that cannot be read, if the second file is JSON or sets a value that has an anchor. Do not read or write TOML with yq 4.55.1. It [loses values](../module-usage.md#why-yq-does-not-read-the-values-of-toml) of some files. When it writes, it drops a null, and it can put a new key into the wrong table.

### Compare two files

Write each file as JSON with sorted keys, and compare the text with `diff`. The files can have different formats:

```bash
diff <(yq --yaml-fix-merge-anchor-to-spec -o=json 'explode(.) | sort_keys(..)' a.yaml) <(jq -S . b.json)
```

For TOML, use this in place of one of the two:

```bash
python3 -c 'import json, sys, tomllib; print(json.dumps(tomllib.load(sys.stdin.buffer), default=str, allow_nan=False, ensure_ascii=False, indent=2, sort_keys=True))' < file
```

The commands need Bash.

`diff` prints nothing for these differences, so look for them in the files themselves:

- Tags in YAML, such as `!Ref` and `!GetAtt`.
- Integers in YAML of more than 64 bits, which yq rounds.
- Digits after the sixth in the seconds of a TOML time.
- The first value of a key that is in the same JSON object twice.

It also prints differences that may not matter to you:

- The numbers `1.0` and `1` differ.
- Lists with the same items in another order differ.
- Python writes the TOML date `2024-01-01T10:00:00Z` as `2024-01-01 10:00:00+00:00`, so it differs from the same date in JSON or YAML.

Ignore the result if a command prints an error, because `diff` then compares output that is empty or incomplete. yq gives one for infinity, NaN, and an integer from 2^63 to 2^64-1 in YAML.

## The limits

- The test used one model and small jobs. Nearly every job ended right, so small differences do not show.
- Agents called the server through a command-line wrapper and saw one line about it. That probably lowers how often they choose it. In two sessions with the real server that were stopped early, agents chose `data_convert` in 4 of 4 jobs and `data_diff` in 3 of 3.
- By the rule that we wrote down first, `data_convert` barely reached "keep and repair". That rests on the one git hash. We removed it because `data_query` did the same job.
- `data_diff` did not make the answers better. All 16 comparisons were right without it. We kept it at first because agents chose it, it could not damage a file, and the repair was small. It went when the maintainer decided that the server only shows what a file holds and checks it against its schema.
- No second reader reran these numbers.

## What would change the choice

Clients without a shell lose merging, comparing, and writing a conversion straight to a file. If people use the server in such a client, `data_merge`, `data_convert`, and `data_diff` have a use that this test did not cover.

The evidence is in [tools](https://github.com/bitflight-devops/mcp-json-yaml-toml/tree/0d9a4aea2d53f35858ed14f6b3aaafb06ae2f304/research-evidence/tools). `PLAN.md` has the rules that were written first, and `report.out.txt` has the scores.
