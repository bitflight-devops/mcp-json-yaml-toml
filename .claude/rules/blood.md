---
paths:
  - "blood/**"
  - "hatch_build.py"
  - "scripts/*.sh"
  - "packages/mcp_json_yaml_toml/backends/core.py"
  - "packages/mcp_json_yaml_toml/fetch.py"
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

What the program does is tested in `blood/`, with the files in memory, through `jyt.outline.outline` and `jyt.schema.show`. `test_outline.py` tests what Python adds: the arguments, the errors, and the fields of the answer. It also has the tests of memory and those that need files of many MB, because `blood test` does not optimize the program. Break the code on purpose to see that a new test notices.

After a change of a reader (`json.blood`, `yaml.blood`, `toml.blood`), compare the outlines of real files with what `yq`, `json`, and `tomllib` read in them. The tests in the repository do not cover what 23,000 YAML files from public repositories have. `docs/research/blood.md` says how that went, and which differences are on purpose.

## What crosses the boundary

Python passes the path of the file, the key path, and the other parameters as text. The program reads the file and writes the finished outline as `{"text", "page", "pages", "notes", "names"}`, where `names` is the schema that the file names itself. For a schema, it writes `{"value"}` if the part is short, or else the outline with `title` and `description`, and it ends with 3 if the file holds no schema. It ends with 1 and a message for the agent if there is no outline, and with 2 if it was called in a wrong way. Put no rule about outlines into Python, because it goes when the program is the whole server.

An outline never compares numbers as floats, and lists a value as it stands in the file. Which numbers are one kind depends on the tool that agents read the format with: `jq` compares their value, and `yq` how they are written. `number` in `path.blood` has both rules, for the paths of the program and of a caller.

## Downloads

Code that needs a file from the web asks the service `Web` in `web.blood`. `Web.Helper` starts `fetch.py` for that, because the HTTPS of Blood ignores the proxy settings. `Web.Canned` holds the files of a test. How many downloads run at once, and that another program makes them, stays behind `Web`, so that a layer in Blood can take its place.

- The reason for a failed download never quotes the address, because it can hold a login.
- `fetch.py` imports nothing that it does not need, because a check waits for its start. The rules for certificates are in `certificates.py`, which `downloads.py` uses too.
- `web_tests.blood` tests the pipe to a program of a few lines, and `test_fetch.py` tests `fetch.py` against a server on this computer.

## Other repositories

Only `commits.blood` knows what is saved of other Git repositories, and only `git.blood` starts Git. `git_tests.blood` searches with the Git of this computer, and its `Bed` has the repositories, the settings of Git, and a record of what Git was asked for.

After a fetch with a filter, Git fetches with that filter from the same address again, unless the next call says `--no-filter`.

## Other systems

Only `system.blood` asks which system it runs on. What is only so on one of them is in `windows.blood` or `posix.blood`. To see whether the program compiles for another system, run `blood build --target windows-x64 --emit ir -o <folder>` or the same with `macos-arm64`. This needs no linker for that system.

## Memory

A JSON file is read in pieces of 1 MB, so that a log of 1 GB needs 14 MB of memory. Everything that grows with the file has a limit: `MOST_…` in `describe.blood`, `distinct.blood`, and `repeats.blood`. Give a new table one too, and say in the outline when it was reached.

## A new version of Blood

Change `toolchain` in `blood/package.blood`, and the lines in `blood/toolchain.sha256`. The digests are in `https://anoma.ly/release/blood/cli/stable.json`. Compare them with `.github/release/seed.json` on the main branch of `anomalyco/blood`, which comes from another host. Then run `scripts/update_blood_skill.sh`. The skill `blood` in `.agents/skills/` is an unchanged copy from the repository of that version, and `.claude/skills/blood` is a link to it for Claude Code.
