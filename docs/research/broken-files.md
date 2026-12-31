# When an edit breaks a file

The check after an edit looks at a file that an agent has changed. This page explains when it reports that the file no longer parses, and how often it repeats an error.

## The question

Many files in real repositories do not parse on purpose. We read 9,839 data files from 62 public repositories with the server's own parser, and 1,533 did not parse. 1,078 of those are templates, 311 are test fixtures, and 133 are Git LFS pointers. A check that reports all of them trains agents to ignore it. A check that says nothing lets a broken file through.

## The options

We froze four rules before we fetched the test repositories. "Marks" are `{{`, `{%`, `<%`, and `<$`, but not GitHub's `${{ }}`. A "template path" has a `templates` folder or `{{` in it, relative to the repository root.

| Rule  | The commit parsed                            | New file                                     | The commit was already broken                                                  |
| ----- | -------------------------------------------- | -------------------------------------------- | ------------------------------------------------------------------------------ |
| A     | report                                       | report, except with marks in a template path | silent                                                                         |
| B     | report, except with marks in a template path | as A                                         | silent                                                                         |
| C     | as B                                         | as A                                         | report, if there are no marks and the problem is more than a repeated YAML key |
| **D** | **as B**                                     | **report, except with marks**                | **as C**                                                                       |

## The choice

We chose rule D, with one change and these additions. The change is that marks alone no longer keep the check silent. [Marks do not prove a template](#marks-do-not-prove-a-template) gives the new rule and the reason.

- Report a file that was emptied, or that is no longer UTF-8, when the commit had content.
- In JSON Lines, report the bad lines that the commit did not have, up to the existing 1 MB limit.
- Apply the rule to files without a schema too.
- When a reported file has marks, say how to record the file as a template.

## The evidence

The test used 67 repositories that no earlier study had used, with 22,870 versions of files. 1,992 versions did not parse, and at least one rule reported 117 of them. The first 33 repositories gave only 27 reports, so we added 34 more before anybody read a report. The order of the rules is the same in both groups. A reader labeled those 117 from the path, the diff, and the parser error.

| Rule  | Reports | Real mistakes | Wrong reports | Real mistakes missed |
| ----- | ------- | ------------- | ------------- | -------------------- |
| A     | 106     | 74            | 32            | 11                   |
| B     | 97      | 74            | 23            | 11                   |
| C     | 108     | 85            | 23            | 0                    |
| **D** | **99**  | **85**        | **14**        | **0**                |

The last column counts only the 117 versions that some rule reported. All four rules also stay silent on 104 versions that were already broken by a repeated key. A reader labeled 5 of those, and all 5 were real mistakes. Of the 1,771 silent versions with marks, 75 were read and all were templates.

The steps between the rules do not rest on equal evidence:

- **A to B is supported.** Nine wrong reports go away, in 6 repositories.
- **C to D is supported, but thinly.** Nine wrong reports go away, and 6 of them are conda recipes. We had included conda recipes because they are hard for these rules.
- **B to C is not settled.** All 11 extra reports are one mistake, `\'` inside a double-quoted YAML string, in 3 AppVeyor files. `yq` and PyYAML refuse it. Nobody checked whether AppVeyor does.

An earlier rule looked better on its own data and failed on other repositories. The [index](README.md#experiments-that-we-dropped) says why.

## Marks do not prove a template

Rule D is silent on a broken file with marks if the file is new or was already broken. That hid a real mistake. `tests/test_tasks.yaml` in `ansible-community/ara` is Ansible data with values such as `"{{ ara_api_settings }}"`. A lost space broke it on 2021-07-24. An edit on 2022-05-28 left it broken, and rule D says nothing about that edit. The file was repaired on 2022-08-17.

The new rule leaves out a broken file with marks only in these cases:

- The file is in a template path, as in rule B.
- Git gives it a `linguist-language` that is not JSON, JSON with Comments, YAML, or TOML. Somebody has recorded what the file is, so the check does not have to guess.

We gave the parse results of the same 22,870 versions to the code before and after this change. The reports go from 99 to 322, and none goes away:

| Broken versions with marks on which rule D is silent | Versions | Real mistakes found | The new rule |
| ---------------------------------------------------- | -------- | ------------------- | ------------ |
| Outside template paths, new or already broken        | 223      | 1                   | reports      |
| New files in template paths                          | 360      | 0                   | is silent    |

- **The price is 222 reports on templates.** 213 of them are versions of 6 conda recipes. The other 9 are versions of 3 helmfile files and 1 test fixture. For each file, one line in `.gitattributes` ends the reports.
- **Template paths stay silent**, because we found no mistake among the 360 new files there.
- **How we looked for mistakes.** We took each silent version of which another version parses and still holds marks. That gave 2 of the 223 and 3 of the 360, and a reader read these 5. One is the mistake in ara. In the other 4, only the marks do not parse. They are 1 helmfile file and 3 versions of Helm templates. This search misses a mistake that no commit repaired.
- **The report does not quote the mark.** In a trial, Haiku agents changed one value in a conda recipe and one in the broken ara file, and then ran the check. A first version of the report said "Line 13 holds `{{`". With that text, 5 of 6 agents told the user that template syntax caused the error in the ara file, which is wrong. Without that sentence, none of 3 did. The trial had 15 runs, and one reader who knew the texts judged them. None of the agents damaged the recipe. The [template-marks folder](https://github.com/bitflight-devops/mcp-json-yaml-toml/tree/d55f94783e95dd26d69c68e9fa64e6c715ec60ab/research-evidence/template-marks) has the answers and the scripts.
- **In a conda-forge feedstock, a line in the top `.gitattributes` can get lost.** By its source, [conda-smithy](https://github.com/conda-forge/conda-smithy/blob/main/conda_smithy/configure_feedstock.py) writes that file anew each time it renders the feedstock, unless `skip_render` names it. The check also accepts the line in `recipe/.gitattributes`, as `meta.yaml linguist-language=Jinja`.

## How often to repeat an error

The question is what to say when an edit leaves an error as it was. A check that reports each error only once has a proven gap. We tried 13 kinds of failed fix, such as a required key that is misspelled. Six of them give the same message as before, so the check says nothing and the fix looks good.

We chose this rule:

- Report in full when the error is new or changed.
- On each later edit of the file that leaves it unchanged, send one reminder of at most 300 characters. It names the first error and the number of errors.
- When the schema is only a guess, report once and then stay silent. Call it a "guessed schema".

The reminder names the error because the agent may never have seen the first report. Another agent may have received it, or it may have left the agent's memory. [One trial](#does-the-check-help-agents) could not show whether reminders help agents.

## Does the check help agents?

We ran 24 Claude Code sessions on a made-up project of a parcel depot. The rules were frozen after three pilot runs and before these 24. The request had ten changes and did not mention schemas or a check. After each run, a script counted the data files that did not parse or broke their schema. Each number is the mean of 4 runs:

| Model  | No plugin | Check that reports an error once | Check with reminders |
| ------ | --------- | -------------------------------- | -------------------- |
| Haiku  | 2.75      | 1.75                             | 1.50                 |
| Sonnet | 3.00      | 2.00                             | 2.50                 |

- **By its own rules, the trial does not settle whether the check helps.** The rules asked for a mean at least 0.5 lower than with no plugin, for both models. The gap also had to be wider than the spread of the runs without the plugin. The rules compare the check that reports once with no plugin, and reminders with that check. They do not compare reminders with no plugin, so we draw nothing from that gap. For the check that reports once, the gap is 1.00 for both models. For Sonnet that is enough, because it left 3 bad files in each run without the plugin. Haiku left 2 or 3, so its gap is only as wide as the spread.
- **Most of the difference is one file.** Without the check, `vans.json` was bad in 8 of 8 runs. It was bad in 0 of 8 with the check that reports once, and in 3 of 8 with reminders. The schemas were not in the project, but in a cache in the home folder of each run. We did not check whether an agent read them there.
- **The check did not cure everything.** `runs/wed.yml` and `parcels.ndjson` stayed bad in 28 of 32 cases with the check, and in 15 of 16 without it.
- **The trial says nothing about reminders.** Only 1 of these 8 runs got a reminder, and the rules asked for a third of them. It was about `parcels.ndjson`, and that file stayed bad.

The trial is small, and it covers one project and one client. The rules, the project, and the scripts are in the [agent-check folder](https://github.com/bitflight-devops/mcp-json-yaml-toml/tree/87f6d0da9fb430c76f7c7f9b9465300a84b70804/research-evidence/agent-check).

## Comments and trailing commas

The JSON standard allows neither. Rule D still accepts them in a `.json` file, because some programs do. In a test, the server's parser objected to 0 of 108 files with an added trailing comma, and a strict parser objected to all 108.

We chose a note in place of an error. It names the line of the first comment or trailing comma, and three ways to make the choice explicit. A line in `.gitattributes` turns the note off. The other two are the name `.jsonc` and a file without them. It does not say which way is right, because only the project knows which program reads the file.

## The limits

- **No second reader.** The rules were frozen, and the repositories were new to them. But one reader wrote the labels and knew the rules, and nobody has checked them. 22 of the 85 "real" labels are marked unsure. If all 22 are wrong, B and D are level.
- One repository, `landoop/kafka-helm-charts`, gives 47 of the 117 reports. Without it the order of the rules is the same.
- 82 of the 85 real mistakes are in YAML, 2 in TOML, and 1 in JSON. JSON and TOML are hardly tested.
- The data is committed history. A mistake that somebody fixed before the commit does not show, so an agent's unsaved work may look different.
- No syntax check sees every break. Of 9,878 breaks that we made on purpose, 478 still parse. Most of those are shifted YAML lines.

## What stays open

- **Test data.** All 14 wrong reports of rule D are in folders named `test`, `tests`, `testdata`, or `fixtures`. So are 7 of its real ones. A softer message there is an idea from after the test.
- **Harm to templates.** Nobody has measured whether an agent "repairs" a correct template after a report.

## What would change the choice

- If AppVeyor accepts `\'`, the reports for files that were already broken have no support left. A sample of such files without marks would settle it better.
- About 300 logged edits by small models, on 10 or more real files, would show whether unsaved mistakes look like committed ones.

The evidence is in [hook](https://github.com/bitflight-devops/mcp-json-yaml-toml/tree/0d9a4aea2d53f35858ed14f6b3aaafb06ae2f304/research-evidence/hook), [validate-hook](https://github.com/bitflight-devops/mcp-json-yaml-toml/tree/0d9a4aea2d53f35858ed14f6b3aaafb06ae2f304/research-evidence/validate-hook), and [validate-hook2](https://github.com/bitflight-devops/mcp-json-yaml-toml/tree/0d9a4aea2d53f35858ed14f6b3aaafb06ae2f304/research-evidence/validate-hook2). The frozen rules are in `validate-hook2/RULES.txt`.
