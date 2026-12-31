# Which key do the editors' rules name?

This run gives the broken files of `../wording` to `vscode-json-languageservice` 6.0.0-next.3 and `yaml-language-server` 2.0.0, and scores the places that they name. The other three rows come from the earlier run in `../wording`, for the same files.

- `results.txt` has the figures. "Right" means that a message names the broken place. "Mixed" means that it also names a correct place. "Wrong" means that it names only correct places. "Vague" means that it gives no place inside the value. "Silent" means that no error came at all.
- `combinations.txt` has the scores of our planned rule and the rule of the YAML language server together. Our rule marks some of its findings as proved. The combination uses those, and the YAML language server for all other files. `combine.py.txt` makes it. No program does this yet: the score joins the results of two runs.
- `js2.mjs.txt` runs the two editors' libraries. `score.py.txt` and `compare.py.txt` score the places.

The limits are:

- 100 of the 3,143 files are missing, because the VS Code library ran out of memory or stack on their schemas.
- The score reads the places of the editors out of the position and the text of each message. No second person checked it.
- A deleted key can have several correct repairs. The score counts a message as wrong if it names another key than the deleted one.
- The run does not measure what an agent does with the messages.
