# Does the query language of data_query matter, and does data_query itself?

Written before the first run. Change nothing below after the first scored run.

## Groups

- A: this server at main 71e5f2b, unchanged. Tools of the server only, no shell. data_query takes yq.
- B: the same server, but data_query runs jq 1.7 on the same data, and its texts say "jq". All else is the same.
- C: no server. Only a shell, with what this machine has: Python 3.13 with PyYAML, jq 1.7. This machine also has a Python program named yq, which we hide, because it is not the yq of the server.

All start as new Claude Code sessions without memory, settings, or project instructions. The prompt is the same in all groups and does not name a tool.

## Files and questions

Four files: orders.json (JSON, large), fleet.yaml (YAML, 240 kB, no anchors, because group B would resolve them and A not), packages.toml (TOML, 578 kB, a copy of the uv.lock of this project, because the server does not open the name uv.lock), compose.yaml (small, easy: the control).
Six questions for each file in one session (compose: four). Types: look up, filter and count, sum, group, join, list.
The right answers come from a Python program that reads the data that made the files, or from tomllib.

## Runs

Two models on each large file and group: haiku (claude-haiku-5-5) 8 times, sonnet (claude-sonnet-5-6) 6 times. On compose.yaml, 2 times each. That is 138 sessions.
Pilot sessions check the set-up and are not counted.
A session that ends without answers counts as all wrong. A session that fails because of the API is run again once.

## Scores

1. Main: share of right answers on the three large files. compose.yaml is reported beside it.
2. Failed tool calls for each session.
3. Tool calls, cost in dollars, and time for each session, and which tools were used.

The interval is a 95 % bootstrap over sessions, drawn within each file and model.

## Decision

- "The language does not matter": the whole interval of A minus B lies within -10 and +10 points.
- "yq is better" or "jq is better": the interval of A minus B excludes 0, and both models point the same way.
- "The server does better than a shell": the interval of A minus C lies above 0.
- "The server does worse than a shell": the interval of A minus C lies below 0.
- "The server is no better than a shell": the interval of A minus C lies within -10 and +10. Cost and time then decide, if they differ by 25 % or more in both models.
- Anything else is "not clear".

The trial compares the server instead of a shell. It does not show what an agent does that has both. The earlier trial did.

A fresh reviewer read this plan before the first scored run. Its points changed one question, the YAML file, the margins, and the folder of the sessions.
