# How other projects solve the hard parts

A schema check has a few parts where the right answer is not obvious. We ran or read other projects for each of them, to see whether their way is better than ours. This page says what we took, what we left, and why.

## The question

For which hard parts does another project do better than this server?

## What we compared

| Project                                                                                                                   | How we know |
| ------------------------------------------------------------------------------------------------------------------------- | ----------- |
| [yaml-schema](https://github.com/yaml-schema/yaml-schema/tree/86f8c62) 0.9.3, a schema check for YAML in Rust             | run         |
| [yaml/yamlschema](https://github.com/yaml/yamlschema), a schema language of the YAML organization                         | source      |
| [TOML Schema](https://github.com/brunoborges/toml-schema) 1.0.0-rc.2, three implementations                               | run         |
| [asdf](https://github.com/asdf-format/asdf) 6.0.0, the Python library for a format of scientific data on top of YAML      | run         |
| jq 1.7, gojq (the newest on 2026-12-30), jaq 3.3.0, dasel 2.8.2, and yq 4.55.1                                            | run         |
| Ajv 8, `check-jsonschema` 0.40.0, sourcemeta `jsonschema` 17.3.4, the JSON service of VS Code, and `jsonschema-rs` 0.68.0 | run         |

## What others do better

**Long whole numbers.** jq, gojq, and jaq keep every digit of a number they do not change. `yq` rounds it. Python's own JSON reader keeps them too. On a 92 MB file, one lookup gave this:

| Reader                 | Time  | Memory   | Answer  |
| ---------------------- | ----- | -------- | ------- |
| `yq` 4.55.1            | 7.3 s | 4,563 MB | rounded |
| jq 1.7                 | 2.3 s | 999 MB   | exact   |
| Python's `json` module | 1.5 s | 505 MB   | exact   |

We take the Python reader for plain lookups, as [long numbers](long-numbers.md) explains. `yq` stays for expressions, because a second query program means a second download and a second language.

**Speed and correctness of the check.** We ran 4,372 cases of the official JSON Schema test suite, for drafts 7 and 2020-12, with the check of formats turned off. The Python library `jsonschema` and `jsonschema-rs` disagree on 84 of them, and `jsonschema-rs` is right in all 84. On a 92 MB file with a small schema, the check itself took 12.94 s in Python and 0.07 s in Rust. We take `jsonschema-rs` as a fast first check. The Python library still explains the errors. It also does the whole check where `jsonschema-rs` falls short, as [the survey of tools](ecosystem.md#which-engine-checks-the-schema) explains.

**Misspelled rules in a schema.** `requird` is not a rule, so it checks nothing. Ajv refuses such a schema. yaml-schema finds it if the schema is checked against its own schema. The linter of sourcemeta names it. The other tools say nothing, as this server does. Of 1,077 public schemas that the linter could read, 184 have a word that is not in the standard. 177 of those hold only known additions of editors and code generators. 5 of the other 7 have real faults. We take a note that names the word. We do not refuse the schema, because most unknown words are harmless ([#191](https://github.com/bitflight-devops/mcp-json-yaml-toml/issues/191)).

**The line of an error.** yaml-schema gives the line and the column of each error under the schema. This server gave only the path, such as `$.target`. It now gives the line too, and no column ([#194](https://github.com/bitflight-devops/mcp-json-yaml-toml/issues/194)).

## What we leave

- **A tagged value read as its text.** yaml-schema blames `!Ref name` where text is wanted. asdf checks the text after the tag. In CloudFormation that text is a name and not the value. We skip the value, as [YAML tags](yaml-tags.md) explains.
- **One line for a value that fits no option.** yaml-schema and TOML Schema say only that nothing matched. We name the errors of the closest option, as [union errors](union-errors.md) explains.
- **The first document only.** yaml-schema checks the first document of a YAML file and passes the rest. We check each one.
- **A `$schema` key that the schema does not allow.** yaml-schema skips that key in every mapping. Ajv, `jsonschema-rs`, the Python library, and VS Code treat it as data and report it. The specification of TOML Schema asks a validator to ignore its own `[toml-schema]` table. A strict program would refuse the key, so we report it.
- **TOML Schema beside JSON Schema.** Outside its own repository, a code search found its files or its table in 14 public repositories. The SchemaStore catalog has 142 schemas for TOML files. Its Python version is not on PyPI ([#176](https://github.com/bitflight-devops/mcp-json-yaml-toml/issues/176)).

yaml/yamlschema converts schemas and does not check files, so there was nothing to compare.

## The limits

- Nobody froze rules before the runs, and there was no second reader.
- The timings on the 92 MB file come from one machine and one file.
- The linter read each schema without a `$schema` key as draft 7. Under a later draft, fewer of their words would be unknown.
- The list of known additions was written after a look at the data. Another reader may sort some words differently.
- A code search counts public default branches only.

## The evidence

The commands and their output are in the [other-projects folder](https://github.com/bitflight-devops/mcp-json-yaml-toml/tree/9d3253561058d92ac635be0ccfa5f44638d1d27c/research-evidence/other-projects) of the branch `claude/research-evidence`.
