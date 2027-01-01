# Handoff: the schema check in Blood

Written 2027-01-01. The start for a fresh session on `bitflight-devops/mcp-json-yaml-toml`.

## Goal

The maintainer asked to "get this design completed and in place": move the check of a file against its schema from Python into the program in Blood. The design is settled. What is left is to build it, prove it, and merge it into the feature branch.

## Where everything is

| What | Where |
| --- | --- |
| The plan for the check: decision, seam, order, done when | [#348](https://github.com/bitflight-devops/mcp-json-yaml-toml/issues/348), with both authors' plans as comments |
| The architecture report and its nine candidates | [#337](https://github.com/bitflight-devops/mcp-json-yaml-toml/issues/337), sub-issues #338 to #346. Each has its plan as a comment, and GitHub shows what it waits for |
| The feature branch | `claude/hopeful-carson-obtu15`, draft pull request [#279](https://github.com/bitflight-devops/mcp-json-yaml-toml/pull/279), with the list of parts |
| Both validators as working programs, the test data, and two tools | Branch [`research/schema-check`](https://github.com/bitflight-devops/mcp-json-yaml-toml/tree/research/schema-check). Start with its README |
| Rules and decisions for Blood | `.claude/rules/blood.md` and `docs/research/blood.md` on the feature branch |
| How the maintainer wants to work | The memories of this repository, and `CLAUDE.md` |

## State

- The feature branch is at `cd47231`. It holds `main` up to #334, every check is green, and no review thread is open.
- No pull request is open except #279. Nothing is half built.
- A test of the Git refresh fails now and then in CI, and it is not from this work. #349 has the cause.
- **#338 is designed and not built.** [The design](https://github.com/bitflight-devops/mcp-json-yaml-toml/issues/338) is the last comment on the issue. Its first step is open: nobody has compiled the chosen interface yet, and the comment says what to do if that fails.

## Next steps

1. **#338**: one module says what a data file is. No outline may change, and the design names two places where an answer could. Prove it with `tools/same_answers.py` of the research branch, old program against new.
2. **#342**: move the sentences about the choice of a schema. No reply changes. It does not touch `blood/`, so it can run next to step 1.
3. **#348, with #339, #340, and #341**: the check itself. Three points of the seam are open, and the issue names them. Settle them with a prototype before the build.
4. Then #345, and #343 after a test with small agents. #344 and #346 only if a test or a measurement shows the need.

Each step is a pull request against the feature branch, not against `main`.

## What holds

- **Never merge #279 into `main`.** The maintainer said so, and it needs their word. Nothing goes to `main` without it, because a merge of a `fix` or `feat` there publishes a release.
- Pull requests that are stacked on the feature branch may be merged once their checks and a review pass. Open them without asking.
- The Python version is a reference and not a contract. A better answer is not a fault, and the same pull request deletes the Python of the part it moves. The maintainer approves the list of differences.
- A `feat` pull request needs `## Compared with`, with links to a full commit ID. "None found" does not count.

## What cost time, and is written down nowhere else

- **Commits:** the hooks need `PREK_SYSTEM_CERTS=true SSL_CERT_DIR=/etc/ssl/certs` in a cloud session. `tools/gate.sh` on the research branch sets both, runs every check in about two minutes, commits, and pushes.
- **Blood:** `export PATH="$HOME/.blood/bin:$PATH"`. In `blood/` it takes version 0.0.29 by itself, and elsewhere another one. Build with `scripts/build_core.sh` from the root before any Python test, and in each new worktree.
- **GitHub:** only `gh api` with REST works. For sub-issues and dependencies, give the database ID of an issue and not its number.
- **Test through `Client(mcp)`.** The tool `data` takes `file_path`, `key_path`, `page`, `data_type`, and `schema_url`.
- The official tests did not find these faults, so test them by hand: a value that stays "not checked" behind `not`, forms in forms 20 to 40 levels deep, dates and tags, and the line of a TOML key.

## Later, each as its own pull request

- Blood 0.0.30: with the skill (`scripts/update_blood_skill.sh`) and a new comparison of the outlines on real files.
- #327, YAML in UTF-16, after #338.
- Before the part that downloads schemas: compare what there is besides the TLS of Blood.

## Suggested skills

| Skill | When |
| --- | --- |
| `pstack:poteto-mode` | First. The playbook is Refactoring for #338 and #342, and Feature for #348. The maintainer expects it, with clean subagents that write the code |
| `blood` | Before any line of Blood. It is in the repository since #336 |
| `mattpocock-skills:codebase-design` | For the three open points of the seam, and the shape of each module |
| `mattpocock-skills:tdd` | For the two known faults of the experiment: each needs a test that fails first |
| `pstack:principle-test-behavior-not-implementation` | Before writing or changing a test |
| `code-review` | On the current head, before each merge. Plan what it has to answer, and keep it short |
