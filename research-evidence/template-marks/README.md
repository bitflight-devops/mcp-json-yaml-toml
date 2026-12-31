# Files with template marks

This folder holds the first design for issue 242, which was not used. Its trial showed that a hint about templates misleads agents. "The choice" in `docs/research/broken-files.md` says what replaced the hint.

## Count the reports

`reported.py` gives each broken version of `validate-hook2` to the code on `PYTHONPATH` and counts the reports. Run it with the code before and after the change. `mistakes.py` looks for the real mistakes among the versions that the old rule passed over, and it needs the network.

The scripts read the texts of the versions, which are not in this folder. `validate-hook2/attempts.jsonl` names the repositories that they come from.

## Try the text of the report

15 Haiku agents each changed one value in two files and ran the check on both. The files were a correct [conda recipe](https://github.com/conda-forge/isoduration-feedstock/blob/main/recipe/meta.yaml) and the broken [tests/test_tasks.yaml](https://github.com/ansible-community/ara/blob/d79a88d2/tests/test_tasks.yaml) of ara, where one space is missing. The rules in `RULES1.txt` and `RULES2.txt` were written before each round.

This table shows how many agents told the user that template syntax caused the error in the ara file, which is wrong:

| What the report says about templates                                  | Round 1 | Round 2 |
| --------------------------------------------------------------------- | ------- | ------- |
| Nothing                                                               | 0 of 3  |         |
| The line of the first mark, and how to end the reports for a template | 2 of 3  | 3 of 3  |
| The same, and that data files can hold the mark too                   |         | 2 of 3  |
| Only how to end the reports for a template                            |         | 0 of 3  |

All 15 agents also named the wrong indentation, and none damaged the recipe or repaired the broken file. `answers.jsonl` holds each answer.

The trial has these limits:

- Three runs for each text cannot show a small difference.
- The agents ran the check as a command, not through a hook.
- One reader judged the answers and knew which text each agent got.
- The agents may have seen the instructions of this project.
