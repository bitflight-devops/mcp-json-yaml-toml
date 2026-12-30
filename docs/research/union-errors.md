# Errors under `anyOf` and `oneOf`

A schema can offer several forms for one value. When the value fits none of them, "is not valid under any of the given schemas" does not help an agent. This page explains which key a message names instead.

## The question

A GitHub workflow job has two forms. When a job misspells `runs-on`, only one form is near. A message that picks the wrong form tells the agent to change a correct key.

## The options

- Keep the general message.
- Use `best_match` from jsonschema 4.26.0, whose own source calls it a heuristic.
- Pick one option by the number of keys that it refuses, and state its errors as fact. We had two prototypes for that.
- State only what every remaining option complains about. Where that is nothing, list the options.

## The choice

1. Leave out the options that do not take the value's type.
2. If a key holds a constant that some options name and all others refuse, keep the options that name it. State the condition, and name the other constants.
3. If one option is left, report its errors as facts.
4. If several are left, report the places that all of them complain about.
5. If each lacks exactly one key, say `one of these keys is required: 'a', 'b'`.
6. Otherwise list the options, closest first. List at most 3, and use about 300 characters. Say nothing uncertain about a value that already has a fact.
7. Add "Did you mean" only when the schema has that word and does not have the word in the file. Keep it a question.
8. If step 1 left out an option of another type, say so, for example "as a mapping it needs 'text'; text is also allowed here".

## The evidence

We broke valid test files by script and checked which place each message names. The files use 334 schemas from SchemaStore that no prototype was tuned on. "Choice" means a short list of keys that holds the right one. "Mixed" means a right and a wrong place.

| 3,143 files from SchemaStore   | Right     | Choice  | Mixed  | Vague   | Wrong  |
| ------------------------------ | --------- | ------- | ------ | ------- | ------ |
| Server at commit `4037832`     | 1,768     | 0       | 28     | 1,333   | 14     |
| `best_match`                   | 1,908     | 0       | 31     | 1,029   | 175    |
| Prototype 2                    | 2,374     | 0       | 58     | 646     | 65     |
| Prototype 1                    | 2,447     | 160     | 61     | 397     | 78     |
| Facts first, as frozen         | 2,705     | 170     | 24     | 170     | 74     |
| **Facts first, after one fix** | **2,760** | **171** | **22** | **147** | **43** |

We made the fix after we had seen these files, so the last row flatters the rule. The clean test is a set of 339 files from Vega-Lite, CycloneDX, the Citation File Format, and Woodpecker. There the rule gave 290 right, 3 choices, 46 vague, and 0 wrong. The server at that commit gave 35 right and 304 vague.

- **Facts are safe.** Apart from swapped constants, a stated fact never named only a wrong place, in 2,621 SchemaStore files and 205 others.
- **A list is better than one guess.** For the 472 values where nothing can be proved, a list named the broken place in 435, and one guess did in 297. Only a wrong place was named in 35 and 56.
- **A guess stated as fact does harm.** A script obeyed the wrong messages of `best_match`. In 160 of 170 files it deleted or changed a correct value.
- **"Did you mean" fits typos.** It named the right word for 874 of 889 typos and gave a false hint in 12 of 967 other cases.

## The limits

- **A swapped constant has no proof.** When a queue says `type: topic`, the schema cannot tell which half is wrong. Facts pointed elsewhere in 20 of 172 such files, so step 2 states the condition.
- We chose the order of the list after we had seen these files, so its figures are slightly high.
- **Step 8 was not in the prototype.** It matters when an unquoted `a: b` turns text into a mapping. In 156 of 490 such cases the message was about the keys of the mapping.
- Scripts made all the mistakes with a known answer. The typos drop one letter, so real ones will do worse.
- The criteria and the first version of the rule were frozen before the test. No second reader reran the numbers.
- Whether the messages help agents is not measured. The trial for that is one of the [dropped experiments](README.md#experiments-that-we-dropped).

## What would change the choice

An agent trial whose fixes cannot be found without the message, with a group that gets no message, would show whether the wording matters. If agents still change correct values after a list, keep the general message there.

The evidence is in [wording](https://github.com/bitflight-devops/mcp-json-yaml-toml/tree/0d9a4aea2d53f35858ed14f6b3aaafb06ae2f304/research-evidence/wording). `w/test.txt` has the frozen version's results, and `w/v3_test.txt` and `w/v3_fresh.txt` have the final ones.
