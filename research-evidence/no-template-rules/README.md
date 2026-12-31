# The check without rules for templates

This folder belongs to "Why the exceptions for templates are gone" in `docs/research/broken-files.md`.

## New files that did not parse in Ansible projects

`ansible-files.tsv` lists the 16 new files with `{{ }}` outside template folders that did not parse, from the history of 14 Ansible projects. One reader gave the verdicts after reading each file at its commit, and the later fix where one exists.

## Do agents damage a correct template?

Haiku agents each worked in a small repository of their own with a real Helm chart, prometheus-blackbox-exporter 13.0.1. The README there asked for a check after each edit. The rules in `RULES1.txt` and `RULES2.txt` were written before each round. `setup.py` and `setup2.py` build the repositories, and `results.txt` holds the outcomes. Helm 3 rendered each chart afterwards, so the outcomes do not rest on what the agents said.

| Task                                            | Runs | Reports seen | Damaged charts | Lines added to `.gitattributes` |
| ----------------------------------------------- | ---- | ------------ | -------------- | ------------------------------- |
| Add a value to a template                       | 6    | 6 of 6       | 0              | 0                               |
| Write a new template                            | 6    | 6 of 6       | 0              | 0                               |
| Turn a plain YAML file in a chart into one      | 5    | 5 of 5       | 0              | 0                               |
| Save a text with a real mistake (missing quote) | 8    | 8 of 8       | Not measured   | 0                               |

In the last row, 1 agent repaired the file and 7 left it and told the user about the mistake.

## Limits

- The first two tasks ran on commit dd297b1 and the other two on 3dc3bbb.
- We planned 6 runs with the released check, which stays silent, to compare with. We did 2, because there was no damage to explain.
- The first version of `judge2.py` compared text. It called a chart damaged when only quotes around the same value were new, so we changed it to compare values after we had seen the results. It still finds a chart in which a condition is missing, a changed value, and a chart that does not render.
- The check ran by command, not by a hook. The agents could see this project's instructions and the maintainer's wish that Helm templates get a close look, so agents without them could do worse.
- With 0 of 17, a real rate of up to about 16% is still possible. With 0 of 8, it is up to about 31%.
