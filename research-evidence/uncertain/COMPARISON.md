# The three arms, counted by DEFINITIONS.md

Arms: `main` 28d48d2 (reads a tag as its text and a TOML date as a date object),
`branch` d4e8090 (rules with three outcomes), `new` (the plain validator and a walk
over its errors, the prototype in `design-b.diff`), `head` d2dd647 (the branch with the
tag marking of this run's commit).

## Random schema and data pairs, seed 7, the same pairs for every arm

| Arm    | Kind | Cases | False blame | Missed real error | Wrong valid |
| ------ | ---- | ----- | ----------- | ----------------- | ----------- |
| main   | tag  | 1179  | 195         | 0                 | 346         |
| branch | tag  | 1177  | 0           | 70                | 0           |
| head   | tag  | 1177  | 0           | 70                | 0           |
| new    | tag  | 1179  | 0           | 194               | 381         |
| main   | date | 1179  | 25          | 0                 | 52          |
| branch | date | 1178  | 0           | 16                | 0           |
| head   | date | 1178  | 0           | 16                | 0           |
| new    | date | 1179  | 42          | 125               | 15          |

Broken on purpose, to show the counts move: with the classification of errors in the
new arm removed, tag false blame goes 0 to 160 and date false blame 42 to 49; with the
grouping of `anyOf` options broken, tag missed goes 194 to 199. Putting the code back
reproduced 0, 194, 381 exactly.

## 263 real files with tags and their real schemas, 259 with a truth

| Arm    | Files | False blame | Missed real error | Wrong valid |
| ------ | ----- | ----------- | ----------------- | ----------- |
| main   | 259   | 31          | 0                 | 78          |
| branch | 259   | 0           | 17                | 0           |
| head   | 259   | 0           | 17                | 0           |
| new    | 259   | 0           | 17                | 0           |

`branch`, `head` and `new` gave the same verdict for every one of the 263 files. Only
the number of values that the message names differs. Kinds: CloudFormation 100, SAM
100, authentik 30, mkdocs 15, GitLab CI 11, Ansible 7.

## Lines of code added, against the merge base 398e59f

| Arm    | New modules | Added elsewhere | Total |
| ------ | ----------- | --------------- | ----- |
| main   | 0           | 0               | 0     |
| branch | 546         | 177             | 723   |
| new    | 303         | 199             | 502   |

## Time

One YAML file of 2 MB with a single tag, loaded twice per arm, nothing else running:
main 9.2 s and 11.3 s, branch 16.5 s and 17.0 s, new 10.4 s and 10.6 s. At 4 MB: main
20.6 s, branch over yq's limit of 30 s, new 26.9 s. The schema of a real CloudFormation
template takes 23 s to read once, and then 1.2 s a file to check.

## How to run it again

```bash
export S=WORK_ROOT
export PATH=$S/uvnew/v/bin:$PATH UV_SYSTEM_CERTS=1; unset UV_NATIVE_TLS
cd REPO_ROOT
git worktree add --detach $S/build/uncertain/arm-main 28d48d2
git worktree add --detach $S/build/uncertain/arm-branch d4e8090
cd REPO_ROOT/.claude/worktrees/agent-a90846014e97d6d77
# the real files, one arm at a time, then the truth, then the counts
PYTHONPATH=$S/build/uncertain/arm-main/packages uv run python $S/build/uncertain/run_arm.py main 0 1
uv run python $S/build/uncertain/truth.py 0 2
uv run python $S/build/uncertain/score.py
# random pairs
uv run python $S/build/uncertain/fuzz3.py head tag 7 1200
```

The results are in `out/*.jsonl` and `out/fuzz-*.json`. `pick.py` chooses the files,
at most 100 of each kind from the corpus of `$S/q/values/proto/corpus.py`.
