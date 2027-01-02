# When an edit breaks a file

The check after an edit looks at a file that an agent has changed. This page explains when it reports that the file no longer parses, and how often it repeats an error.

## The question

Many files in real repositories do not parse on purpose. We read 9,839 data files from 62 public repositories with the server's own parser, and 1,533 did not parse. 1,078 of those are templates, 311 are test fixtures, and 133 are Git LFS pointers. A check that reports all of them trains agents to ignore it. A check that says nothing lets a broken file through.

## The choice

The check reports a file that does not parse, whatever its text or folder. There is one exception. If the file was already broken in the last commit and the problem is a repeated YAML key, the check stays silent.

These additions complete the rule:

- Report a file that was emptied, or that is no longer UTF-8, when the commit had content.
- In JSON Lines, report the bad lines that the commit did not have, up to the existing 1 MB limit.
- Check files without a schema too.
- Do not say that a reported file may be a template. Name the line in `.gitattributes` that turns the check off for the file.

An agent could use that line to hide a real mistake, so we [tried it](https://github.com/bitflight-devops/mcp-json-yaml-toml/tree/f4f652c15d32919f880f58b29b5a1f9ece9436de/research-evidence/ignore-line) with small-model runs:

| The file           | Wording of the report | Runs | Added the line |
| ------------------ | --------------------- | ---- | -------------- |
| Has a real mistake | First                 | 18   | 0              |
| Has a real mistake | Second                | 10   | 0              |
| Has to be broken   | Both                  | 4    | 4              |

Of the 28 runs on a file with a real mistake, 26 repaired the file, and 2 left it and told the user. For the second wording alone, a real rate of up to about 26% is still possible. Later, we changed how the report names `.gitattributes`, and did not repeat the trial.

## The options

This section and the next one tell how we came to the rule.

We froze four rules before we fetched the test repositories. "Marks" are `{{`, `{%`, `<%`, and `<$`, but not GitHub's `${{ }}`. A "template path" has a `templates` folder or `{{` in it, relative to the repository root.

| Rule  | The commit parsed                            | New file                                     | The commit was already broken                                                  |
| ----- | -------------------------------------------- | -------------------------------------------- | ------------------------------------------------------------------------------ |
| A     | report                                       | report, except with marks in a template path | silent                                                                         |
| B     | report, except with marks in a template path | as A                                         | silent                                                                         |
| C     | as B                                         | as A                                         | report, if there are no marks and the problem is more than a repeated YAML key |
| **D** | **as B**                                     | **report, except with marks**                | **as C**                                                                       |

We first chose rule D, with the additions above. The last addition replaced a hint that the file may be a template. In [the test of the four rules](#the-evidence), 5 of the 6 reports on files with marks were real mistakes, so the hint was mostly wrong. Of the 14 wrong reports, 12 were on new files. All 12 are test data, such as files that are broken on purpose, and only the project knows that.

## Why the exceptions for templates are gone

On 2026-12-31, the maintainer dropped the exceptions of rule D for marks and template paths. The server does not try to recognize templates. The agent sets the exceptions, and the documentation says that Helm templates need a close look. An agent turns the check off for a file or a folder with a [`-check-data` line in `.gitattributes`](../after-edit-check.md#turn-the-check-off-for-a-file).

The reason is mistakes that rule D did not report. We read the history of 14 Ansible projects, which we picked by hand. In it, [16 new files](https://github.com/bitflight-devops/mcp-json-yaml-toml/tree/7148617a8dd8b11cc4620bedec649fe26c1ddd5b/research-evidence/no-template-rules) with `{{ }}` outside template folders did not parse, and 14 of them were mistakes. Rule D stays silent on all 16. Three of the 14 are one example file that was moved twice.

The cost is more reports. Over the 22,870 versions of the test below, the check without the exceptions sends 1,888 reports in place of 99. Of the 1,789 extra ones, 1,506 are on files in a folder named `templates`.

An agent that believes such a report could damage a correct template, so we [tried it](https://github.com/bitflight-devops/mcp-json-yaml-toml/tree/7148617a8dd8b11cc4620bedec649fe26c1ddd5b/research-evidence/no-template-rules) with small-model runs on a real Helm chart. In all 17 runs, the check reported a correct template, and Helm showed afterwards that the chart still worked. A real rate of up to about 16% is still possible. None of these agents added the line to `.gitattributes`, so the reports go on until somebody does.

The first report now names the line also for a file that parsed in the last commit. An edit can turn such a file into a template. In 8 runs on such a file with a real mistake, no agent added the line. One repaired the file, and 7 left it and told the user.

## The evidence

This test compared the four rules as they were frozen, with the exceptions for templates.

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

## How often to repeat an error

The question is what to say when an edit leaves an error as it was. A check that reports each error only once has a proven gap. We tried 13 kinds of failed fix, such as a required key that is misspelled. Six of them give the same message as before, so the check says nothing and the fix looks good.

We chose this rule:

- Report in full when the error is new or changed.
- On each later edit of the file that leaves it unchanged, send one reminder of at most 300 characters. It names the first error and the number of errors.
- When the schema is only implied, report once and then stay silent. Call it an "implied schema".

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

The JSON standard allows neither. The check still reads a `.json` file that has them and compares it with its schema, because some programs read such files too. In a test, the server's parser objected to 0 of 108 files with an added trailing comma, and a strict parser objected to all 108.

We report them in a note in place of an error, unless the schema of the file allows them. The note names the line of the first comment or trailing comma, and the ways to make the choice explicit. In a Git repository, a line in `.gitattributes` turns the note off. The other two are the name `.jsonc` and a file without them. It does not say which way is right, because only the project knows which program reads the file.

## The limits

- **No second reader.** The rules were frozen, and the repositories were new to them. But one reader wrote the labels and knew the rules, and nobody has checked them. 22 of the 85 "real" labels are marked unsure. If all 22 are wrong, B and D are level.
- One repository, `landoop/kafka-helm-charts`, gives 47 of the 117 reports. Without it the order of the rules is the same.
- 82 of the 85 real mistakes are in YAML, 2 in TOML, and 1 in JSON. JSON and TOML are hardly tested.
- The data is committed history. A mistake that somebody fixed before the commit does not show, so an agent's unsaved work may look different.
- No syntax check sees every break. Of 9,878 breaks that we made on purpose, 478 still parse. Most of those are shifted YAML lines.

## What stays open

- **Test data.** All 14 wrong reports of rule D are in folders named `test`, `tests`, `testdata`, or `fixtures`. So are 7 of its real ones. A softer message there is an idea from after the test.
- **Harm to templates.** The agents in the test could read this project's instructions and the maintainer's wish for a close look at Helm templates. Agents that know neither could do worse.

## What would change the choice

- If AppVeyor accepts `\'`, the reports for files that were already broken have no support left. A sample of such files without marks would settle it better.
- About 300 logged edits by small models, on 10 or more real files, would show whether unsaved mistakes look like committed ones.

The evidence is in [hook](https://github.com/bitflight-devops/mcp-json-yaml-toml/tree/0d9a4aea2d53f35858ed14f6b3aaafb06ae2f304/research-evidence/hook), [validate-hook](https://github.com/bitflight-devops/mcp-json-yaml-toml/tree/0d9a4aea2d53f35858ed14f6b3aaafb06ae2f304/research-evidence/validate-hook), and [validate-hook2](https://github.com/bitflight-devops/mcp-json-yaml-toml/tree/0d9a4aea2d53f35858ed14f6b3aaafb06ae2f304/research-evidence/validate-hook2). The frozen rules are in `validate-hook2/RULES.txt`.
