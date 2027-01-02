# Research behind the design

These pages say what we measured before we chose a behavior, what we chose, and what we still do not know. Each choice is written as the rule we chose. It is not a description of what the installed server does. [docs/tools.md](../tools.md) and [docs/clients.md](../clients.md) describe that.

AI agents ran the experiments, wrote the labels, and did the second readings. Where a page says "a reader", it means such an agent and not a person. A second reader is another agent, which did not run the first experiment. The maintainer agreed to the choices on the decision pages.

All measurements date from December 2026. Other tools change, so check a claim about a tool against the version that the page names.

## The choices

| Question                                                                                                     | Choice                                                                                                   | How far to trust it                                                                                               |
| ------------------------------------------------------------------------------------------------------------ | -------------------------------------------------------------------------------------------------------- | ----------------------------------------------------------------------------------------------------------------- |
| [How do other tools check data files, and does this server earn its place?](ecosystem.md)                    | Keep the server. Refuse to choose between equal schema matches.                                          | Medium. Several tools were run and others only read.                                                              |
| [When does the check after an edit report a file that no longer parses?](broken-files.md)                    | Report what the edit broke, also in a file that looks like a template.                                   | Medium. The large test covered rules with exceptions for templates. The choice without them rests on fewer cases. |
| [How often does it repeat an error?](broken-files.md#how-often-to-repeat-an-error)                           | In full when it is new or changed, then one short reminder for each edit.                                | The gap that it closes is proven. A trial could not show the effect on agents.                                    |
| [What does an unquoted date mean?](dates.md)                                                                 | YAML reads it as text. TOML answers "not checked" where the schema wants plain text.                     | High for TOML. Medium for YAML.                                                                                   |
| [What does a YAML tag such as `!Ref` mean?](yaml-tags.md)                                                    | Skip the tagged value and check the rest.                                                                | High that it blames fewer files. It misses mistakes at the tag itself.                                            |
| [How is a value checked that only its program understands?](uncertain-values.md)                             | Each rule of the schema can answer "it depends". Do not sort the errors afterwards.                      | High. The faults were defined before the code, and a broken version was measured.                                 |
| [How do long whole numbers in JSON stay exact?](long-numbers.md)                                             | Read plain paths in Python. For any other expression, say that `yq` may round.                           | High for plain paths. An agent has to read the note for the rest.                                                 |
| [Which key is wrong when a value fits no option?](union-errors.md)                                           | Report the errors of the closest form as they are, and call that a guess.                                | High for the choice of key. The effect on agents is not measured.                                                 |
| [Which tools earn their place?](removed-tools.md)                                                            | Remove merge, convert, compare, and the constraint tools.                                                | High for the constraint tools, medium for convert, low to medium for `data_diff`.                                 |
| [Does the query language matter, and does `data_query` beat a shell?](query-language.md)                     | Remove `data_query`, and the values from `data`. Agents read with their own tools.                       | Medium. Every answer was right in every group, so the questions were too easy to rank them.                       |
| [How do several repositories share their schemas?](ecosystem.md#how-tools-use-files-from-another-repository) | A catalog entry leads into another Git repository, and says for which files. No copies.                  | Medium. Four designs were compared, with a product that we made up.                                               |
| [Do other projects solve the hard parts better?](other-projects.md)                                          | Read JSON with Python for plain lookups, and use `jsonschema-rs` as a fast first check.                  | Medium. Most tools were run, but nobody froze rules or read a second time.                                        |
| [Should the server be a program in Blood?](blood.md)                                                         | Yes, all of it, one part at a time on a branch of its own. The Python package only delivers the program. | High for the speed of the outline. The rest is not built yet, and the language is young.                          |
| [How does the program in Blood find the schema of a file?](schema-search.md)                                 | The rules read nothing, and name the facts that they lack. A commit is a list of names.                  | Built for `.schemas` and Git, not used by the package yet                                                         |

## What is still open

This decision is not made:

- **AWS functions in their long form, without a tag.** `{"Ref": "Name"}` and `{"Fn::Sub": "..."}` are blamed by the public AWS schemas. A rule for them would serve one vendor. See [YAML tags](yaml-tags.md#what-stays-open).

Comments and trailing commas in `.json` files are decided. We chose to accept them, to say so in a note, and to leave the choice to the agent. See [broken files](broken-files.md#comments-and-trailing-commas).

Each page also lists what we do not know about its own choice.

## The method we hold experiments to

1. **Freeze the rules before you see the data.** Write down the rules, how you pick the files, and how you label them. Save their hashes.
2. **Use repositories that the rule has never seen.** A rule that was written after a look at the data describes that data.
3. **Break the thing on purpose.** A check that passes a broken version measures nothing. One check for long numbers passed a version that ignored 16-digit numbers, because our test files almost never had one. We added them and ran everything again. That was for the design with hidden numbers, which we later dropped.
4. **Let a second reader rerun the numbers.** The reader looks for what the number counts. That is how the last figure in the next section was caught.

No experiment here met all four. Each decision page says which steps are missing. The survey of [other tools](ecosystem.md) and the comparison with [other projects](other-projects.md) had no frozen rules and no second reader.

## Experiments that we dropped

These did not measure their question. Do not quote their results.

- **Agent trial on repeated errors.** 15 agents changed three files each, under three ways to repeat an error. Six of the 15 read the schemas in the test's own folder. All 15 identical reports followed an unrelated edit and none followed a failed fix, so the case in question never came up. The open errors needed values that the task did not give, so leaving them open was right.
- **Agent trial on error wording.** The agents could fix the files without the message. A script that reads no schema found the right fix for 14 of 14 files. The trial could not tell the wordings apart, and no result was counted.
- **The first rule for broken files.** It "caught 14 of 14" real breaks. The 14 were the rule's own reports, minus the two that a reader judged wrong. The rule had also been written after a look at the same data. On 20 other repositories, 5 of its 26 reports were real, and one more was a template with a real slip.
- **Mistakes found in files with YAML tags.** The figure was 1,039 found when tagged values are skipped, against 750 before. A mistake counted only where the file had passed before the mistake went in. Files that were already blamed could never count, so the figure measured the false blames a second time. On the same files, both ways find the same 750 mistakes.

## The evidence

The scripts, the frozen rules, the labels, and the small result files are in the [research-evidence folder at commit 0d9a4ae](https://github.com/bitflight-devops/mcp-json-yaml-toml/tree/0d9a4aea2d53f35858ed14f6b3aaafb06ae2f304/research-evidence) of the branch `claude/research-evidence`. Its README says which script answers which question. The script `check_counts.py` in that folder recomputes the main counts. It does not cover evidence that came later. A page that rests on later evidence links to it. Keep the branch, because the pages link to it.
