# Long whole numbers in JSON

`{"id": 1100000000000000001}` came back as `1100000000000000000`. This page explains how the server keeps such numbers exact.

## The question

`yq` 4.55.1 reads every JSON number as a 64-bit float, in [`setScalarFromJson`](https://github.com/mikefarah/yq/blob/v4.55.1/pkg/yqlib/candidate_node_json.go). A float cannot hold every whole number above 2^53. A read then returns another id, a search for the id finds nothing, and two different ids compare as equal.

We counted 29,150 JSON files from 13 public repositories. 212 of them hold whole numbers between 2^53 and 2^63 - 1, the limit of a signed 64-bit number. Those files hold 2,376 such numbers, and `yq` changes 1,925 of them. Another 29 numbers, in 16 files, lie between 2^63 and 2^64, and `yq` changes 27 of them.

## The options

| Option                                | Why it lost or won                                                                                                           |
| ------------------------------------- | ---------------------------------------------------------------------------------------------------------------------------- |
| Use a newer `yq`                      | None helps. The function is unchanged on `yq`'s master branch (commit 1f9bbdd).                                              |
| Read JSON with `yq`'s YAML reader     | It gave a different result in 1,301 of 5,185 comparisons on real files, and accepted 18 inputs that the JSON reader refuses. |
| Only warn                             | A search for the id still finds nothing.                                                                                     |
| Read key paths and outlines in Python | It does not cover `data_query`.                                                                                              |
| **Hide the numbers from `yq`**        | It is exact and changes nothing else.                                                                                        |

## The choice

At the one place where the server runs `yq`:

1. Look for 16 digits in a row. If there are none, change nothing.
2. Turn each whole number of 16 digits or more into a marked text. Leave strings, comments, and keys alone.
3. If the expression is a plain path such as `.items[].id`, run it as it is and take the marks out of the output.
4. For any other expression, first turn the marks back into numbers. `yq` holds whole numbers up to 2^63 - 1 there.

This covers JSON and JSON Lines.

## The evidence

| Test                                                           | Result                                           |
| -------------------------------------------------------------- | ------------------------------------------------ |
| Output equal to plain `yq`, byte for byte, on 3,977 real files | 8,703 equal, 0 different                         |
| The same on 4,000 made files                                   | 10,244 equal, 0 different                        |
| Exact results on 6,000 made files with long numbers            | 7,230 exact, 0 wrong. Plain `yq` got 5,307 wrong |
| Key paths to long numbers in real files                        | 217 of 217 exact, against 62 of 217 before       |
| `select(. == N)` finds the number in real files                | 217 of 217, against 77 of 217 before             |

The "before" column for real files comes from an earlier run on 141 files. The run with the change used 161.

We also broke the prototype in eight ways, and the tests caught each one. The first version of the tests missed one of them, a version that starts at 17 digits, so we added numbers of 16 digits and ran the tests again. Two other correct versions passed, one of them a patched `yq`.

The cost is time. These are medians of 5 runs on a machine with other work.

| File                                   | Plain path       | Other expression  |
| -------------------------------------- | ---------------- | ----------------- |
| 10 MB, no long digits                  | 0.72 s to 0.84 s | 1.01 s to 1.15 s  |
| 10 MB, two long numbers in each record | 0.60 s to 1.08 s | 0.98 s to 3.86 s  |
| 50 MB, two long numbers in each record | 2.98 s to 5.34 s | 5.26 s to 19.62 s |

## The limits

- **Above 2^63 - 1**, only a plain path is exact, for numbers of up to 1,000 digits. Any other expression rounds such a number. The reply should say so.
- **Division, or a mix with a fraction**, still gives a float. jq 1.7 rounds there too.
- **Fractions with more than 17 digits** come back as the nearest float, as in Python. 54 of the 29,150 files have one, and 52 of those are in the test data of simdjson.
- **Large files can time out.** The server stops `yq` after 30 seconds. By extrapolation, an expression on a file of more than about 75 MB with long numbers would hit that limit.
- We chose the 13 repositories for variety. The counts describe them and not JSON files in general.
- No rule was frozen before the data, and nobody else has checked these tests. Other `yq` versions and Windows were not run.

## What would change the choice

If `yq` reads whole numbers exactly, steps 2 to 4 can go for numbers up to 2^63 - 1. A 6-line patch to its reader was enough in our test.

The evidence is in [numbers](https://github.com/bitflight-devops/mcp-json-yaml-toml/tree/0d9a4aea2d53f35858ed14f6b3aaafb06ae2f304/research-evidence/numbers).
