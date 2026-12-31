# Errors under `anyOf` and `oneOf`

A schema can offer several forms for one value. When the value fits none of them, "is not valid under any of the given schemas" does not help an agent. This page explains which key a message names instead.

## The question

A GitHub workflow job has two forms. When a job misspells `runs-on`, only one form is near. A message that picks the wrong form tells the agent to change a correct key.

## The options

- Keep the general message.
- Use `best_match` from jsonschema 4.26.0, whose own source calls it a heuristic.
- Pick one option by the number of keys that it refuses, and state its errors as fact. We had two prototypes for that.
- State only what every remaining option complains about. Where that is nothing, list the options.
- Report the errors of the option that describes most of the value, as [yaml-language-server](ecosystem.md#which-error-they-name) does.

## The choice

The server states what is proved as a fact. For the rest it uses the scores of yaml-language-server 2.0.0, and says that the result is the closest match:

1. Leave out the options that do not take the value's type.
2. If a key holds a constant that some options name and all others refuse, keep the options that name it. State the condition, as in `(given $.type = 'user')`.
3. If one option is left, report its errors as facts.
4. If several are left, report the places that all of them complain about.
5. If each lacks exactly one key, say `one of these keys is required: 'a', 'b'`.
6. Otherwise take the option that describes most of the value, and start the message with, for example, `closest match of 3 allowed forms:`. The number tells the reader how many options could be meant. These counts decide, in this order: whether the option lists the value itself, the keys whose value fits, the keys whose value it lists, and the keys that it knows.
7. If options are equal in step 6, take the one with the fewest errors. If they are still equal, list at most 3 of them in about 240 characters.
8. Say nothing uncertain about a value that already has a fact. Say each error once.

Before that, the server leaves out keys that jsonschema calls unexpected only because another part of the schema failed. This happens with `unevaluatedProperties`, which 26 of the 1,086 schemas use.

yaml-language-server has the MIT License. Its rule is in `genericComparison` and `mergeValidationMatches`. Step 7 is ours. On a tie, yaml-language-server takes the first option in the schema, so the order of the options changes what it says.

Two ideas are not in the server. One is to add "Did you mean" when the schema has a similar word. The other is to say that step 1 left out an option of another type, for example "as a mapping it needs 'text'; text is also allowed here".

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

Then we ran two editors' rules on the same files. VS Code's library could not read the schemas of 100 files, so this table leaves them out. The last row is the server itself, scored by the text of its messages. If a message quotes a key that breaks a rule for key names, it counts as naming that key. Without that, the server has 2,803 right and 44 wrong of the 3,043. [The result for each file](https://github.com/bitflight-devops/mcp-json-yaml-toml/tree/100e1f40254f0d38e03dc75a9db1fe98b9233d46/research-evidence/which-key/server) is saved. The other rows are from [an earlier run](https://github.com/bitflight-devops/mcp-json-yaml-toml/tree/6db56befa55bd1171cf0fa15e7ecc8a767f4d28b/research-evidence/which-key).

| 3,043 files from SchemaStore                      | Right     | Choice  | Mixed  | Vague | Wrong  |
| ------------------------------------------------- | --------- | ------- | ------ | ----- | ------ |
| Facts first, else a list                          | 2,680     | 159     | 22     | 140   | 42     |
| yaml-language-server 2.0.0                        | 2,866     | 0       | 58     | 5     | 114    |
| Our facts, else yaml-language-server, two results | 2,798     | 159     | 24     | 11    | 51     |
| **The server with the rule above**                | **2,813** | **158** | **23** | **8** | **41** |

| The 339 files                                     | Right   | Choice | Mixed | Vague | Wrong |
| ------------------------------------------------- | ------- | ------ | ----- | ----- | ----- |
| Facts first, else a list                          | 290     | 3      | 0     | 46    | 0     |
| yaml-language-server 2.0.0                        | 320     | 0      | 7     | 4     | 8     |
| Our facts, else yaml-language-server, two results | 324     | 2      | 2     | 4     | 7     |
| **The server with the rule above**                | **319** | **15** | **0** | **4** | **1** |

On the 339 files the server names the right key in 5 files fewer than the row above it, and lists it in 13 more. In 8 of the files, several options describe the value equally well. There yaml-language-server was right only because the option that we had broken comes first in the schema.

- **Facts are safe.** Apart from swapped constants, a stated fact never named only a wrong place, in 2,621 SchemaStore files and 205 others.
- **A list is better than the guess of our prototype.** For the 472 values where nothing can be proved, a list named the broken place in 435, and one guess did in 297. Only a wrong place was named in 35 and 56. The scores of yaml-language-server guess better, so the server lists options only when they are equal.
- **A guess stated as fact does harm.** A script obeyed the wrong messages of `best_match`. In 160 of 170 files it deleted or changed a correct value.
- **"Did you mean" fits typos.** It named the right word for 874 of 889 typos and gave a false hint in 12 of 967 other cases.

## The limits

- **The closest option is a guess.** The server does not look into `if`, `then`, and `else` when it counts, so it names the wrong key in some schemas that use them. yaml-language-server does look there.
- **Options in another file are not compared.** If one option is a link to another file, all count as equal in step 6, and the number of errors decides. 12 of 1,086 schemas from SchemaStore have such an option. A link inside a linked file is looked up in the main schema.
- **An option that jsonschema skipped counts as one that fits.** If a value inside fits an `anyOf`, the server does not know which of its options fit. In 4,515 broken files, checking them changed no message.
- **For a value that no option describes, the fewest errors decide.** An empty mapping is an example. We tried a list of all options there. 3 of the 3,043 files went from "right" to "choice", and no file got better. Our scripts break one thing at a time, which favors the option with the fewest errors, so real mistakes can differ.
- **We saw the 339 files once before the rule was final.** Step 7 and the wording of lists came later. We chose them on the SchemaStore files.
- **A swapped constant has no proof.** When a queue says `type: topic`, the schema cannot tell which half is wrong. Facts pointed elsewhere in 20 of 172 such files, so step 2 states the condition.
- **The server does not say that text is allowed too.** That matters when an unquoted `a: b` turns text into a mapping. In 156 of 490 such cases the message of the prototype was about the keys of the mapping.
- Scripts made all the mistakes with a known answer. The typos drop one letter, so real ones will do worse.
- The criteria and the first version of the rule were frozen before the test. No second reader reran the numbers.
- Whether the messages help agents is not measured. The trial for that is one of the [dropped experiments](README.md#experiments-that-we-dropped).

## What would change the choice

An agent trial whose fixes cannot be found without the message, with a group that gets no message, would show whether the wording matters. If agents still change correct values after a list, keep the general message there.

The evidence is in [wording](https://github.com/bitflight-devops/mcp-json-yaml-toml/tree/0d9a4aea2d53f35858ed14f6b3aaafb06ae2f304/research-evidence/wording). `w/test.txt` has the frozen version's results, and `w/v3_test.txt` and `w/v3_fresh.txt` have the final ones.
