# Errors under `anyOf` and `oneOf`

A schema can offer several forms for one value. When the value fits none of them, "is not valid under any of the given schemas" does not help an agent. This page explains which errors a message names instead.

## The question

A GitHub workflow job has two forms. When a job misspells `runs-on`, only one form is near. A message that picks the wrong form tells the agent to change a correct key.

## The options

- Keep the general message.
- Use `best_match` from jsonschema 4.26.0, whose own source calls it a heuristic.
- Report the errors of the form that describes most of the value, as [yaml-language-server](ecosystem.md#which-error-they-name) does.
- Combine the errors of all forms into new statements, such as "is not of type 'string', 'array'".

## The choice

This page describes the check in Python, with its tests and limits. [The program in Blood](blood.md#the-second-part) took over the idea of the closest form. It calls it a guess too, unless each other form asks for the same, or can never fit this value, whatever changes inside it. It differs in these points:

- It writes sentences of its own.
- It leaves out a form that fixes a value with `const` or `enum`, if another form fixes the value that the file has for the same key. Of the other forms, the one with the most right fixed values comes first. Then the counts of step 2 decide. The fixed value can be the mistake, so the message is still a guess.
- If each form fixes the value of the same key, and the file has none of these values, it names only that key and the values.
- If forms are still equal, it names them as alternatives.

The Python check chose the closest form, reported its errors as jsonschema words them, and said that this is a guess:

1. Leave out the forms that do not take the value's type. If no form takes it, keep them all, each with the types or values that it wants.
2. Take the form that describes most of the value. These counts decide, in this order: whether the form lists the value itself, the keys whose value fits, and the keys that the form names. Each key counts once. A key that only `additionalProperties` allows does not count, and neither does a key that jsonschema reports as forbidden.
3. If forms are equal, take those with the fewest errors.
4. If forms are still equal, report the errors that they share. Then list the other errors by form, in about 240 characters. A list that is cut ends with "or 5 more".
5. Start each of these messages with `closest match of 3 allowed forms:`. The number counts all forms, also those that step 1 left out. If the closest form has forms of its own, the number is about the inner ones.

An error outside `anyOf` and `oneOf` is a fact and has no such start, also if a form repeats it.

Before that, the server leaves out keys that jsonschema calls unexpected only because another part of the schema failed. This happens with `unevaluatedProperties`.

The rule for step 2 is from `genericComparison` in yaml-language-server 2.0.0, which has the MIT License. We left out its count of keys with a listed value. It does not count a forbidden key either. To count each key once is our addition. Steps 3 and 4 are ours too. On a tie, yaml-language-server takes the first form in the schema, so the order of the forms changes what it says.

### Why no errors are combined

An earlier version combined the errors of the forms into facts. It said `one of these keys is required: 'a', 'b'`, merged lists of types and constants, and let a constant decide which form is meant. We removed that part because its statements could be false:

- For `"exports": {"import": 3}` in `package.json`, it said that 3 is not of type 'null' or 'array'. Text is right there, and the message did not name it.
- For a list of log levels in two nested `oneOf`, it named only some of the allowed levels.
- For two forms with other key names, it said that `'cron' is not one of ['push', 'pull', 'cron']`.

The part had little effect on how often a message names the right key, as the tables below show.

## The evidence

We broke valid test files by script and checked which place each message names. The 3,043 files use schemas from SchemaStore. The 339 files are from Vega-Lite, CycloneDX, the Citation File Format, and Woodpecker. "Choice" means a list of places that holds the right one. "Mixed" means a right and a wrong place. A list whose entries are all about the right place counts as "right".

| 3,043 files from SchemaStore | Right     | Choice  | Mixed  | Vague | Wrong  |
| ---------------------------- | --------- | ------- | ------ | ----- | ------ |
| Without this rule            | 1,709     | 0       | 21     | 1,303 | 10     |
| yaml-language-server 2.0.0   | 2,866     | 0       | 58     | 5     | 114    |
| With combined errors         | 2,815     | 156     | 23     | 8     | 41     |
| **The closest form**         | **2,806** | **167** | **25** | **8** | **37** |

| The 339 files              | Right   | Choice | Mixed | Vague | Wrong |
| -------------------------- | ------- | ------ | ----- | ----- | ----- |
| Without this rule          | 35      | 0      | 0     | 304   | 0     |
| yaml-language-server 2.0.0 | 320     | 0      | 7     | 4     | 8     |
| With combined errors       | 319     | 15     | 0     | 4     | 1     |
| **The closest form**       | **312** | **22** | **0** | **4** | **1** |

This rule names the right key alone in fewer files than yaml-language-server does: 2,806 against 2,866, and 312 against 320. It also names only a wrong key in fewer files: 37 against 114, and 1 against 8. In 167 and 22 files it lists the right place among others, where yaml-language-server names the places of one form.

The rows for yaml-language-server are its saved answers, and a script read the places from its data instead of from a text.

Then we broke one more key beside the first mistake, which was possible in 2,441 and 272 of the files:

| Two mistakes         | Right     | Choice  | Mixed  | Vague | Wrong  |
| -------------------- | --------- | ------- | ------ | ----- | ------ |
| Without this rule    | 1,420     | 0       | 26     | 1,265 | 2      |
| With combined errors | 2,556     | 97      | 36     | 4     | 20     |
| **The closest form** | **2,487** | **160** | **42** | **5** | **19** |

The combined errors have fewer choices because they left the other forms out. For a job with a misspelled `runs-on`, they named only the unknown key. Now the message also names the key that is missing.

We also tried to list at most 3 forms. In 8 files, the right key was then only counted, as in "or 3 more", and no message became right. So only the length of the text is limited.

SchemaStore also has schemas that forbid a key with `false`. We added such a key to valid test files for 11 of them, 3,039 times in all. jsonschema leaves out the place of a forbidden key, and an earlier version of this rule took its form for one that fits no value of this type:

| A forbidden key      | Right     | Choice | Mixed | Vague | Wrong |
| -------------------- | --------- | ------ | ----- | ----- | ----- |
| Before               | 2,683     | 0      | 271   | 5     | 80    |
| **The closest form** | **3,019** | **2**  | **9** | **5** | **4** |

An earlier version looked for forbidden keys in the text of the schema. It missed those that only a part of a form forbids. Now they come from the errors of jsonschema.

We chose the rules on 1,133 other files, and ran them on these files afterwards. To count each key once is an exception, because we already knew the results. With two mistakes, it made 29 answers a list of places instead of the right place alone, and 6 the other way round, all for Enonic XP. With a forbidden key, it corrected 180 answers, all for Aspire. So we chose it on 4,500 random schemas with one known mistake each. It named the right key alone in 2,793 of them. Without it, that was 2,663, and before the server looked at forbidden keys 2,371. We also tried to settle a tie by the fewest forbidden keys. That named the right key in 2,651 and changed no count for the other files, so we left it out.

Only the closest forms are explained, which keeps the check fast. A CloudFormation template with 400 resources indented under one resource took 2.0 seconds, the fastest of 3 runs. Without this rule it took 1.7 seconds, and with combined errors 20.6. For 100 broken Lambda functions, the times were 15.4, 12.8, and 27.0 seconds. Most of that is the search for errors in jsonschema.

## The limits

- **The closest form is a guess.** The server does not look into `if`, `then`, and `else` when it counts, so it can name the wrong key in schemas that use them.
- **A key in a free map can count for the wrong form.** In `set_env` of a tox file, any key is allowed. If a variable has the name of a key in another form, such as `env`, that form can win. The message then asks for the other keys of that form.
- **A correct `type` can be blamed.** A constant counts as much as any other value. If `type` fits one form, but more of the other values fit another form, the message says that `type` is wrong. We tried to count constants first. In the 1,133 and the 3,043 files, that named the right key in 10 files fewer and only a wrong one in 6 more, because the constant can be the mistake.
- **Rules for single positions of a list do not count.** This is about `prefixItems`, and about `items` with a list. If another form has one rule for all items, the message can blame the item that only the first form allows. It can also blame an item that only the first form forbids. 21 of the 1,086 schema files of SchemaStore have such rules in one of several forms for a list, for example those for Babel and commitlint. Counting the positions named the right key in 1 file more from SchemaStore, but in 10 fewer of the others, all from CycloneDX.
- **A long list of constants is cut.** For a wrong `retry` reason in a GitLab file, the message names 6 of the 22 allowed values and says that there are 16 more.
- **A form that forbids a value under a condition is left out.** This is about `false` in `then`, `else`, and `dependentSchemas`. The schema for Adobe UXP plugins uses `"else": false` to say that a form is about another `type`, and then it is right to leave that form out. If the form is meant, the message is about another form. Outside `anyOf` and `oneOf`, the message shows the whole object and does not name the key.
- **Sure errors also get the mark of a guess.** If a value can be an object or null, an error in the object starts with `closest match of 2 allowed forms:`.
- **Forms in another file are not compared.** If one form is a link to another file, all count as equal in step 2. A link inside a linked file, or inside a part with its own `$id`, is looked up in the main schema, so it can lead to another definition with the same name. The server then compares the value with the wrong definition, and can blame a correct value or ask for a key that is not needed. No schema of SchemaStore has such a part with a link of the form `#/...`. [Issue 276](https://github.com/bitflight-devops/mcp-json-yaml-toml/issues/276) has an example.
- **The order of forms inside a form can change the guess.** If two inner forms are equally close, the first one counts for the outer form.
- **A form that jsonschema skipped counts as one that fits.** If a value inside fits an `anyOf`, the server does not know which of its forms fit.
- **An unknown key can stay hidden until another mistake is corrected.** With `unevaluatedProperties`, one error of jsonschema can name it together with correct keys. The server leaves that error out.
- Scripts made all the mistakes with a known answer. The typos drop one letter, so real ones will do worse.
- Whether the messages help agents is not measured. The trial for that is one of the [dropped experiments](README.md#experiments-that-we-dropped).

## What would change the choice

An agent trial whose fixes cannot be found without the message, with a group that gets no message, would show whether the wording matters. If agents still change correct values after a guess, keep the general message there.

The scripts that broke the files and the results of earlier versions are in [wording](https://github.com/bitflight-devops/mcp-json-yaml-toml/tree/0d9a4aea2d53f35858ed14f6b3aaafb06ae2f304/research-evidence/wording) and [which-key](https://github.com/bitflight-devops/mcp-json-yaml-toml/tree/100e1f40254f0d38e03dc75a9db1fe98b9233d46/research-evidence/which-key).
