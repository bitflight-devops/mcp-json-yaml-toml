---
paths:
  - "blood/**"
  - "hatch_build.py"
  - "scripts/*.sh"
  - "scripts/update_json_schema_tests.py"
  - "packages/mcp_json_yaml_toml/backends/core.py"
  - "packages/mcp_json_yaml_toml/certificates.py"
  - "packages/mcp_json_yaml_toml/fetch.py"
  - "packages/mcp_json_yaml_toml/openssl.py"
  - "packages/mcp_json_yaml_toml/services/change_check.py"
  - "packages/mcp_json_yaml_toml/services/file_check.py"
  - "packages/mcp_json_yaml_toml/services/findings.py"
  - "packages/mcp_json_yaml_toml/systems/**"
  - "packages/mcp_json_yaml_toml/tests/test_fetch.py"
  - "packages/mcp_json_yaml_toml/tests/test_linked_schemas.py"
  - "packages/mcp_json_yaml_toml/tests/test_outline.py"
---

# jyt-core, the Program in Blood

[Blood](https://blood-lang.org) is young and changes almost daily, so look things up in the installed version: `blood guide list`, `blood guide std`, and `blood show <name>`.

```bash
scripts/install_blood.sh                 # the pinned compiler, into ~/.blood
export PATH="$HOME/.blood/bin:$PATH"
(cd blood && blood check && blood lint && blood test)
scripts/build_core.sh                    # needs musl-dev on Debian and Ubuntu
uv run pytest --no-cov -k test_outline
```

`scripts/build_core.sh` puts the program where the package looks for it. Git ignores it there. It is not rebuilt for you: build it again after each change in `blood/`, or the Python tests run the old one.

## Where a test goes

What the program does is tested in `blood/`, with the files in memory, through `jyt.outline.outline`, `jyt.schema.show`, and `jyt.verdict.check`. Two parts have a way in of their own, because they answer a question that has nothing to do with files or schemas: `jyt.number` for exact numbers, and `jyt.pattern` for the patterns of ECMAScript. `main_tests.blood` makes whole calls, with arguments and standard input. `test_outline.py` tests what Python adds: the arguments, the errors, and the fields of the answer. It also has the tests of memory and those that need files of many MB, because `blood test` does not optimize the program. For a check, Python adds the schema that counts, the download of linked schemas, and one time limit for both. `test_linked_schemas.py`, `test_schema_validation.py`, and `test_check.py` test these. `test_change_check.py` tests the check after an edit, for which Python also gets the last commit from Git and remembers what it reported. Break the code on purpose to see that a new test notices.

For a check, `blood/` has the official tests of JSON Schema too, in `official_tests.blood`. They say only whether a value fits. So a rule also needs a test of its own for what they leave out: the sentence, in `words_tests.blood`, and what a date, a tag, or another open value does to it, in `unsure_tests.blood`. What differs between versions of JSON Schema is in `versions_tests.blood`, and the answer about a whole file in `verdict_tests.blood`.

`scripts/update_json_schema_tests.py` writes the files in `blood/json_schema_tests/`. For newer official tests, change `COMMIT` in it, run it, and correct the counts in `official_tests.blood`.

After a change of a reader (`json.blood`, `yaml.blood`, `toml.blood`), compare the outlines of real files with what `yq`, `json`, and `tomllib` read in them. The tests in the repository do not cover what 23,000 YAML files from public repositories have. `docs/research/blood.md` says how that went, and which differences are on purpose.

## What crosses the boundary

Python passes the path of the file, the key path, and the other parameters as text. The program reads the file and writes the finished outline as `{"text", "page", "pages", "notes", "schema_named"}`, where `schema_named` is the schema that the file names itself. For a schema, it writes `{"value"}` if the part is short, or else the outline with `title` and `description`, and it ends with 3 if the file holds no schema. It ends with 1 and a message for the agent if there is no outline, and with 2 if it was called in a wrong way. Put no rule about outlines into Python, because it goes when the program is the whole server.

`check` gets the paths of the file, its schema, and an older version as arguments. The program never downloads: before it opens the file, it asks in `needs` for every linked schema that the schema leads to, and such an answer has nothing else. It is called again with `--links` and a JSON object on standard input, which has the path of each, or the reason why there is none: `{"URL": {"file": "PATH"}, "URL2": {"missing": "WHY"}}`. They are no arguments, because the schema for Azure templates links to 2,814 others, and Windows takes only 32,767 characters for a whole command. Without `--links`, the program does not read standard input. The answer has the fields of `jyt.verdict.Answer`, and the program ends with 0 whatever it found. It makes, counts, and cuts all sentences, so pass the lists on as they are.

- `valid` means that all of the file was read and every rule was decided. Anything that is open makes it `not checked`, with the reason in `undecided`.
- `verdict` is null if there is no value to check: a JSON file or the document that was asked for has none, or the file is broken and nothing of it can be read. YAML without a value is checked as `null`, and TOML as a table without keys. So the first call, which only asks what the file names itself, also says whether a second one with a schema is worth it.
- With `--before`, `verdict` is still about the whole new version, and `summary` counts the faults that are not listed because the older version has them. So `invalid` can come with no fault in the list.
- A fault of the older version is known by the name of the rule and what it asks for, the key path without positions in lists, and the value. It is never known by its sentence or by where the rule stands. `fingerprint` is made from the same numbers. It and `odd` are always about the whole file, whatever `--before` leaves out of the sentences, so that the check after an edit can compare them with those of its last check.
- A sentence says only what somebody with the file and without the schema can use: the line, the key path, what stands there, and what the schema takes there. If it is about the closest of several forms only, it says so. A value or a key that it names as taken has to fit all schemas that hold for the place: `allowed.blood` finds these, and puts it to each of them until the steps for sentences run out. A type is only read from their rules. So one can be named that fits no value, such as if the condition of an `if` asks for more than a type, or if two forms of a `oneOf` take the type.

An outline never compares numbers as floats, and lists a value as it stands in the file. Which numbers are one kind depends on the tool that agents read the format with: `jq` compares their value, and `yq` how they are written. `number` in `path.blood` has both rules, for the paths of the program and of a caller.

## Downloads

Code that needs a file from the web asks the service `Web` in `web.blood`. `Web.Helper` gets it from a program, whose command it is given. `fetch.py` is written to be that program, because the HTTPS of Blood ignores the proxy settings. `Web.Canned` holds the files of a test. The head of `web.blood` says what a caller has to know, and both layers keep to it. How many downloads run at once, and that another program makes them, stays behind `Web`, so that a layer in Blood can take its place.

- The reason for a failed download never quotes the address, because it can hold a login.
- `fetch.py` imports nothing that it does not need, because a caller waits for its start. `Trust` in `certificates.py` opens its connections, and those of `downloads.py`.
- What OpenSSL trusts on every system is in `openssl.py`. What only one system has is in its file in `systems/`. `system` in `systems/current.py` is the file of this computer, so that the code for downloads never asks which system it is.
- `web_tests.blood` tests the pipe to a program of a few lines, and `test_fetch.py` tests `fetch.py` against a server on this computer.

## Memory

A JSON file is read in pieces of 1 MB, so that a log of 1 GB needs 14 MB of memory. Everything that grows with the file has a limit: `MOST_…` in `describe.blood`, `distinct.blood`, and `repeats.blood` for an outline, and in `found.blood`, `since.blood`, `allowed.blood`, `words.blood`, and `verdict.blood` for a check. What is odd about a file has its limits in `yaml.blood` and `remark.blood`. Give a new table one too, and say in the answer when it was reached. The time of a check has a limit too, so each loop over a value or a part of the schema counts its steps with `work` in `check.blood`, or takes them from `left`. All sentences about a file share steps of their own, `MOST_TO_SAY` in `allowed.blood`. Each walk that looks for their words takes them with `spend`, and if none are left, the sentence says only what is sure without the walk. With `--before`, the new version is walked through up to three times, so that of the older one only the numbers of its faults are kept.

## A new version of Blood

1. Put the new version and its digests into `blood/toolchain.sha256`, and run `scripts/install_blood.sh`. The digests are in `https://anoma.ly/release/blood/cli/stable.json`. Compare them with `.github/release/seed.json` on the default branch of `anomalyco/blood`, which comes from another host.
2. In `blood/`, follow `UPGRADE.md` from the release on GitHub. It says what breaks, and its commands change `package.blood` and `package.lock`. Run them with the new compiler by its path, `~/.blood/toolchains/v<version>/blood`, because `blood` can still start the old one.
3. Run `scripts/update_blood_skill.sh`. The skill `blood` in `.agents/skills/` is an unchanged copy from the repository of that version, and `.claude/skills/blood` is a link to it for Claude Code.
4. Build `jyt-core` with both compilers, each with `BLOOD_TOOLCHAIN=local` and an empty folder as its `BLOOD_CACHE_DIR`. Build with the old one in a copy of `blood/` from before the move: with the new `package.lock`, it refuses to build. Compare the two programs, and for the other systems the `.ll` files of `blood build --emit ir --target <target>`. If any of them differ, compare the outlines of real files again, as `docs/research/blood.md` says.
