# Long whole numbers in JSON

`{"id": 1100000000000000001}` came back as `1100000000000000000`. This page explains how the server keeps such a number exact, and when it says that a number was rounded.

## The question

`yq` 4.55.1 reads every JSON number as a 64-bit float, in [`setScalarFromJson`](https://github.com/mikefarah/yq/blob/v4.55.1/pkg/yqlib/candidate_node_json.go). A float cannot hold every whole number above 2^53. A read then returns another id, a search for the id finds nothing, and two different ids compare as equal.

We counted 29,150 JSON files from 13 public repositories. 212 of the files hold 2,376 whole numbers above 2^53 that fit in a signed 64-bit integer. `yq` changes 1,925 of them. Another 29 numbers, in 16 files, are larger and fit only in an unsigned 64-bit integer. `yq` changes 27 of them.

## The options

| Option                            | Why it lost or won                                                                                                           |
| --------------------------------- | ---------------------------------------------------------------------------------------------------------------------------- |
| Use a newer `yq`                  | None helps. The function is unchanged on `yq`'s master branch (commit 1f9bbdd).                                              |
| Read JSON with `yq`'s YAML reader | It gave a different result in 1,301 of 5,185 comparisons on real files, and accepted 18 inputs that the JSON reader refuses. |
| Hide the numbers from `yq`        | It was exact in 56 of 61 test expressions. It needed marks in the text, a second run of `yq`, and three limits.              |
| **Read plain paths in Python**    | It is exact for a plain path, faster, and needs no marks. For any other expression, the reply says that `yq` may round.      |

We first chose to hide the numbers. [Other projects](other-projects.md#what-others-do-better) showed that most JSON readers keep them, and Python's is one of these. So the server has no need to send a plain path through `yq`.

The choice has a price. Of the same 61 expressions, it gives an exact result for 26, and 34 others come back rounded with a note. We took it because plain paths become faster, the text needs no marks, and in none of the 61 expressions was a number rounded in silence.

## The choice

This was the choice while `data_query` could run any expression. [The tool is gone](query-language.md#the-choice), so the server now reads only key paths, without `[]`.

It covers JSON and JSON Lines:

1. Answer a plain path, such as `.items[].id`, in Python. A plain path is `.`, or it has only keys, quoted keys, indexes, and `[]`. Brackets around the whole path are allowed too, as in `[.items[].id]`. A key with `*` or `?` is not plain, because `yq` reads it as a pattern.
2. Give any other expression to `yq`. If the file holds a whole number above 2^53, name the first one in the reply and say that `yq` may have rounded it.
3. Give a plain path to `yq` too, if `yq` would read the file in another way than Python. An example is an object that has the same key twice.

## The evidence

We froze 61 expressions and their exact results before the change. "In silence" means that the reply did not say that a number may be rounded.

| Result                | Before | Hide the numbers | Read in Python |
| --------------------- | ------ | ---------------- | -------------- |
| Exact, without a note | 11     | 55               | 18             |
| Exact, with a note    | 0      | 1                | 8              |
| Rounded, with a note  | 0      | 4                | 34             |
| Rounded in silence    | 49     | 0                | 0              |
| Error, as expected    | 1      | 1                | 1              |

We also compared the results, without the notes, before and after the change in 2,244 cases. Each of 17 files had 48 expressions in 2 output formats, and 6 expressions in 6 other formats. 35 cases differ. Each difference is a rounded number that is now exact.

Plain paths are also faster. The table has the medians of 3 runs on a file of 45 MB, on a machine with other work. Memory is the peak of Python and `yq` together.

| Expression         | Before         | Read in Python |
| ------------------ | -------------- | -------------- |
| `.items[1000].id`  | 2.6 s, 1.8 GB  | 0.8 s, 0.3 GB  |
| `.items[].id`      | 14.3 s, 2.8 GB | 3.8 s, 0.4 GB  |
| `.`                | 13.8 s, 3.4 GB | 2.2 s, 0.5 GB  |
| `keys`, not a path | 4.7 s, 1.8 GB  | 4.7 s, 1.9 GB  |

## The limits

- **Filters round.** `.items[] | select(.id == 1100000000000000001)` still compares rounded numbers, so it can find the wrong item or none. The reply has a note, and the agent has to read it.
- **The note can be a false alarm.** It depends on the file and not on the result. 8 of the 61 expressions have a note and an exact result.
- **Other expressions can still take too long.** The server stopped `yq` after 30 seconds.
- **Other output formats round.** Python answers only when the output is JSON too. For any other output, such as YAML or CSV, `yq` writes the result, and the reply has the note.
- **Fractions with more than 17 digits** come back as the nearest float. 54 of the 29,150 files have one, and 52 of those are in the test data of simdjson.
- We chose the 13 repositories for variety. The counts describe them and not JSON files in general.
- The author of the change also wrote the test expressions. Windows was not run.

## What would change the choice

If `yq` reads whole numbers exactly, the note can go, and filters are exact too.

The counts and the first choice are in [numbers](https://github.com/bitflight-devops/mcp-json-yaml-toml/tree/0d9a4aea2d53f35858ed14f6b3aaafb06ae2f304/research-evidence/numbers). The 61 expressions, the comparison, and the times are in [numbers-python](https://github.com/bitflight-devops/mcp-json-yaml-toml/tree/9d3253561058d92ac635be0ccfa5f44638d1d27c/research-evidence/numbers-python).
