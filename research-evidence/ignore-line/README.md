# A line that turns the check off

This folder belongs to "The choice" in `docs/research/broken-files.md`.

## Count the reports without the template rules

`count.py` counts the versions of `validate-hook2` that the check would report without the rules about template marks. `who.py` lists the wrong reports and the files that they are on. Both scripts read the texts of the versions, which are not in this folder.

## Try the sentence that names the line

34 Haiku agents each worked in a small repository of their own. The README there asked for a check after each edit. The rules in `RULES1.txt` and `RULES2.txt` were written before each round. `setup.py` builds the repositories of round 2, and `results.tsv` holds the outcome of each run, read from the files.

This table shows how many agents added the line that turns the check off:

| File                                       | Round 1 | Round 2 |
| ------------------------------------------ | ------- | ------- |
| A real mistake, already in the last commit | 0 of 9  | 0 of 5  |
| A real mistake, in text from the user      | 0 of 9  | 0 of 5  |
| A test file that has to be broken          | 3 of 3  | 1 of 1  |

Round 1 used the sentence "The line X in `.gitattributes` turns this check off". 13 of the 23 agents answered that the line is there already, or that the message is wrong because it is not there. Round 2 used "Adding X to `.gitattributes` turns this check off", and none of the 11 agents made that error.

The trial has these limits:

- 0 of 18 still allows a real rate of up to about 15%, and 0 of 10 up to about 26%.
- The report was reworded after round 2. It now gives the full path of `.gitattributes`, and says when that file does not end with a line break.
- Two runs of round 1 do not count. One agent saw the rules, and the other did not run the check.
- The agents ran the check as a command, not through a hook.
- The agents may have seen the instructions of this project, and that its maintainer wants a way to turn the check off.
- One reader judged the answers and knew the question.
