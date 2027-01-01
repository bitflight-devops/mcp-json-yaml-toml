# Does the query language matter, and does `data_query` beat a shell?

`data_query` takes expressions in the language of `yq`. That ties the server to `yq`. This page tests whether agents need that language, and whether they need the tool at all when they have a shell.

## The question

1. Do agents give better answers when `data_query` takes `yq` or when it takes `jq`?
2. Do agents give better answers with this server than with a shell alone?

## The test

138 new Claude Code sessions answered questions about data files. Each session got one file and all its questions. It belonged to one of three groups, and every group got the same files and questions:

- **yq**: the tools of this server at commit `71e5f2b`, and no shell.
- **jq**: the same server, but `data_query` runs `jq` 1.7 and its texts say "jq". No shell.
- **Shell**: no server. Only a shell, with `jq` 1.7, Python 3.13, and PyYAML.

The prompt was the same in all groups and named no tool. The files were a JSON export of 2.7 MB, a YAML file of 249 kB, a TOML file of 578 kB, and one small YAML file as a control. Each large file had six questions: look up, filter and count, sum, group, join, and list. The control had four.

We wrote down the questions, the scoring, and the rules for the decision before the first counted session, and saved their hashes.

## The results

**Every answer was right.** Each group gave 268 of 268 right answers. By our rules, the language does not matter for the answers, and the server gives no better answers than a shell. Cost and time do not settle the second question, because only one of the two models shows a clear difference.

The groups differ in the work they needed. The table covers the three large files. It shows the mean for each session, and the median for time.

| Model and group   | Sessions | Failed calls | All calls | Time | Cost   |
| ----------------- | -------- | ------------ | --------- | ---- | ------ |
| Haiku 5.5, yq     | 24       | 8.6          | 20.4      | 35 s | $0.009 |
| Haiku 5.5, jq     | 24       | 0.6          | 5.8       | 10 s | $0.003 |
| Haiku 5.5, shell  | 24       | 0.3          | 3.2       | 11 s | $0.003 |
| Sonnet 5.6, yq    | 18       | 0.0          | 4.1       | 11 s | $0.040 |
| Sonnet 5.6, jq    | 18       | 0.6          | 3.2       | 11 s | $0.038 |
| Sonnet 5.6, shell | 18       | 0.3          | 2.3       | 10 s | $0.035 |

- **The smaller model writes `jq` even when the tool asks for `yq`.** Haiku sent 201 expressions that `yq` rejected. We ran them with `jq` on the same data, and 180 of them ran. We did not check that those 180 give the right answer.
- **The larger model has the opposite habit, but less of it.** None of its `yq` expressions failed. When the tool asked for `jq`, 11 of its expressions failed, and all 11 used words that only `yq` has, such as `ireduce`. It recovered after one failure in each session.
- **Only the smaller model pays much for the server with `yq`.** Haiku with `yq` took about three times the time and the money of Haiku with a shell. For Sonnet the cost was 14 % higher and the time 10 % higher, below the 25 % that our rule asks for.

## What this supports

- The language of `yq` is not a requirement for right answers. Something else can replace it.
- No language suits both models. `jq` saves the smaller model many failed calls, and costs the larger one about one failure in every two sessions.
- Agents with only a shell answered all these questions right, and so did agents with only the server. We did not test an agent that has both, or neither.

## The choice

The maintainer decided on 31 December 2026 to remove `data_query`, and the part of `data` that returns values. Agents read, filter, and convert data with their own tools. The server keeps two jobs that this test did not cover. It shows the structure of a file, and it checks a file against its schema. `data_diff` was removed too. [Why we removed five tools](removed-tools.md) has the evidence for it.

The cost falls on clients without a shell or another way to run a program. An agent there can no longer read values through the server.

## The limits

- **The questions were too easy.** With every answer right, the test cannot rank the groups by their answers. It shows only that none of them is much worse on questions of this kind.
- The test covers reading. It does not cover edits, schema checks, or finding the way in a file of unknown structure.
- No group had both the server and a shell. The [test of the removed tools](removed-tools.md#the-evidence) had such a group, for other jobs.
- The groups count failures differently. In the shell group, a failure is a command that ended with an error, most often a Python script.
- The shell group had `jq` and PyYAML. A machine without them makes the job harder.
- Two models from one company took part, in one client.
- We made two of the three large files for this test. The third is a copy of the `uv.lock` of this project.

A second reader, another agent, worked out the answers and the scores again from the transcripts with its own scripts, before it opened ours. The numbers matched. It found the habit of the larger model, which we had missed. It found no session that read the right answers.

The evidence is in [query-language](https://github.com/bitflight-devops/mcp-json-yaml-toml/tree/e3d1854d2b44334c7ec825a5e7379fb13cf60a14/research-evidence/query-language). `PLAN.md` has the rules that were written first, and `report.out.txt` has the scores.
