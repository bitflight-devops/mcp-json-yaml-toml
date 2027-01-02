# Dates without quotes

`released: 2024-01-02` has no quotes. This page explains what the check says when the schema asks for text.

## The question

TOML has date types. The YAML 1.2.2 core schema has none, so an unquoted date is text there. Many YAML readers still return a date object. A check that uses such a reader blames `AWSTemplateFormatVersion: 2010-09-09`, which AWS tools accept.

## The options

1. Call the value invalid, and advise quotes.
2. Accept every date where the schema wants text.
3. Say that the value was not checked, and advise quotes.

## The choice

| File | The schema wants                                  | Answer                                                                                                                                                           |
| ---- | ------------------------------------------------- | ---------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| TOML | plain text, or an `enum` of texts                 | not checked. Quotes are advised where the content fits with every date as text                                                                                   |
| TOML | text with `format` `date`, `date-time`, or `time` | accepted, if the kind of date fits the format. The date is not checked if a rule such as `not`, `oneOf`, or `maxContains` refuses the file because the date fits |
| YAML | text                                              | accepted. `pattern`, `enum`, `const`, and length apply to the text as written                                                                                    |
| both | a number, object, list, or boolean                | invalid                                                                                                                                                          |

[The program in Blood](blood.md#the-second-part) follows this table, but gives no advice about quotes. It says that JSON has no type for the value.

The check after an edit reports only real errors. Without such an error, it says nothing about a TOML date that was not checked.

## The evidence for TOML

We ran three programs with an unquoted date.

| Program          | Key                                              | Unquoted | Quoted                                              |
| ---------------- | ------------------------------------------------ | -------- | --------------------------------------------------- |
| wrangler 4.177.0 | `compatibility_date`                             | refused  | accepted                                            |
| uv 0.14.0        | `exclude-newer`                                  | refused  | accepted, with a warning about a missing UTC offset |
| Hugo 0.173.2     | `cascade.date`, `expiryDate`                     | accepted | accepted                                            |
| Hugo 0.173.2     | `title`, `copyright`, `timeZone`, `languageCode` | refused  | not run                                             |

Hugo accepts and refuses. Its SchemaStore schema says `type: string` for the cascade date, `title`, and `copyright` alike. So no rule that reads the type can tell which is right, and "invalid" would blame a correct Hugo file. Quotes worked for every date key that we ran, so the advice is safe.

Quotes are wrong where a program wants a real date. In toml-rs 1.2.3, `Datetime` refuses `"2010-09-09"`. That is why the advice stops where the schema names a date format.

## The evidence for YAML

What a program gets depends on its reader, the version, and the type that it reads into.

| Result      | Readers                                                                                                                                |
| ----------- | -------------------------------------------------------------------------------------------------------------------------------------- |
| Text        | js-yaml 5.6.2, `yaml` 2.9.1 for npm in its default mode, serde_yaml, go-yaml v2, sigs.k8s.io/yaml, go-yaml v3 and v4 into a text field |
| Date object | PyYAML 6.0.5, ruamel.yaml in safe mode, js-yaml 4.3.3 and 3.15.3, go-yaml v3 and v4 into `any`                                         |

Four programs show the same split:

| Program                | Key                        | Unquoted date |
| ---------------------- | -------------------------- | ------------- |
| cfn-lint 1.64.0        | `AWSTemplateFormatVersion` | accepted      |
| openapi-spec-validator | `info.version`             | accepted      |
| MkDocs                 | `site_name`                | refused       |
| pre-commit             | `rev`                      | refused       |

Quotes pass in all four. The version numbers of the last three were not recorded.

We accept the value because of the dates that people write today. In the files that we scanned, 457 of 501 unquoted dates are the two AWS version keys. That says something about AWS files and not about YAML.

## The limits

- No rule was frozen before the data. A second reader ran the programs again and found the two gaps in the first prototype.
- A YAML file can pass the check and still be refused, as MkDocs and pre-commit show.
- The rule for `format` in TOML rests on one program, the go-feature-flag library. Only 3 of the 106 TOML schemas that we could read have a date format. 36 of 142 could not be read.
- oh-my-posh formats any value as text in its source (v33.6.1). It was not run, because it needs a host that was blocked.
- The first prototype accepted `03:04:05` under `format: date`, and a date under a bare `enum` of texts. The rule above covers both cases, so its tests must too.

## What would change the choice

Take 10 catalog schemas for YAML files whose program is written in Python and that have a plain text key which looks like a date. Run each program with an unquoted date. If most refuse it, YAML needs the same "not checked" as TOML, with an exception for the two AWS keys.

The evidence is in [values](https://github.com/bitflight-devops/mcp-json-yaml-toml/tree/0d9a4aea2d53f35858ed14f6b3aaafb06ae2f304/research-evidence/values) and [validate-values](https://github.com/bitflight-devops/mcp-json-yaml-toml/tree/0d9a4aea2d53f35858ed14f6b3aaafb06ae2f304/research-evidence/validate-values).
