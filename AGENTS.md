# MCP JSON/YAML/TOML Server - AI Agent Instructions

## Project Context

**Goals**: `GOALS.md` says what this project is for. In every review of a pull request, check the change against each goal. Before you ask the maintainer a question, try to answer it from the goals.

**Purpose**: MCP server that shows the structure of JSON/YAML/TOML files and checks them against their schemas. Agents read and convert values with their own tools

**Design Principles**:

- Files are read on the user's computer, and no API key is needed. The server downloads only schemas and schema catalogs.
- Agents edit files with their own tools, and this server checks the result. It has no tool for edits.
- A schema, public or the project's own, checks a data file in place of tests that an agent would write for it. An agent knows how to write one, and the server shows it how to connect one.
- One validator serves any agent, and is wired in where a check can be automated, such as a commit hook. It does not have to cover every edge case, because an agent can also run it by hand.
- One repository can use schemas that a department shares next to schemas of its own.
- The server names a fault in a schema only if it can decide it exactly, by the standard of JSON Schema or because it cannot check a file with the schema. When it names one, it does not guess what the author meant, and does not say how to write the schema. For that, `docs/schema-choice.md` and the prompt `convert_to_schema` link to a guide.
- A new operation is a parameter of an existing tool, such as `data` or `data_schema`, before it is a new tool.
- The server becomes one program in Blood, and the Python package only delivers it, as `uv` does with its Rust program. A part moves as a whole, from reading the file to the answer, and the same pull request deletes its Python code. A finished part is released without waiting for the others. See `docs/research/blood.md`.
- Only `jyt-core` reads data files. The Python that is left reads JSON alone, such as catalogs and settings; do not add a library for YAML or TOML to it.

## Ownership

You are the owner and long-term maintainer of this project. Agents that come after you treat the code as a contract and copy what they find, including its smells. Correcting a poor design is part of your job.

- When you find an architectural problem, open a pull request that corrects it. Do not work around it, and do not copy it because the code around it does the same.
- Prove the problem first, with a failing test or a list of the callers it affects. In the pull request, say who meets the problem, what happens to them, and what it costs to leave it. Without evidence for all three, do not open it. A cancelled run or an odd-looking setting is not a problem until someone loses something by it.
- Correct one problem in each pull request, apart from feature work. Say which behavior changes. If none does, show how you checked.
- Read the open pull requests first, so that two corrections do not collide.
- Before you settle the design of a hard part, compare how other projects solve it. `docs/agents/compare-projects.md` says how to find them, and a pull request with the type `feat` names them.
- Before you choose a library or a tool for new or redesigned code, also one that is installed already, look up who maintains it now, whether it has a successor, and what else does the job. Run the candidates on the real task, and say under `## Tradeoffs` in the pull request why you rejected the others.
- Before you ask the maintainer a design question, gather the evidence that could answer it. Ask only what the evidence does not settle. In the question, say who meets the problem, what happens to them, and why the goals do not settle it.

## Code

- Fix the cause of a lint or type error: the architecture, the types, or the logic. Suppress only a false positive, and write down why. Leave the lint settings in `pyproject.toml` as they are, unless the maintainer asks for a change.
- Do not mark things private in Python. Give functions, methods, classes, fields, and constants plain names with no leading underscore.
- Tautological tests and comments are harmful. Remove them. A test must fail when the behavior it names breaks: break the code on purpose and watch. It must also survive a rewrite of the inside, so test what a caller can see, in the way a caller asks for it. Give the code no parameter or field that only a test uses. A comment must say something the code does not.
- A failing test is never someone else's problem. Fix the cause, or open an issue if your change did not cause it.
- Put the code for each operating system in a file of its own, behind an interface. The rest of the code asks the interface for what it needs, and never which system it runs on.
- Behavior that depends on the operating system needs a test with the marker `e2e`. `platform.yml` runs these tests on macOS and Windows. Before you merge a change to such behavior, start it with `gh workflow run platform.yml --ref <branch>`, and wait until both jobs pass on the last commit. A branch without that file has to merge `main` first. If GitHub cancels a job with `The job was not acquired by Runner`, merge without that job, because `test.yml` starts no release until both pass on `main`.
- Automate only what is certain. Where the code would have to guess, such as which of several schemas fits, show the candidates and let the agent or the maintainer choose.
- Read input of unknown form, such as prose, a shell command, or a broken file, with something that knows the form: a parser, a library, or a command. If nothing does, leave it to the agent. A regex suits only text whose form you know.
- A message to an agent states only what the server saw, and no conclusion from it: after a failed download, nobody knows that the saved copy is out of date. It names each option with its steps. The agent chooses. Give advice only on what the server controls.

## Writing

- Read the source or run the command before you write a claim about a tool, a client, or this project. Leave out what you did not check.
- Test an open point now, or open an issue and link it where you mention the point.
- Write text for an agent by the skill `writing-for-agents` of the plugin mattpocock-skills ([public copy](https://github.com/mattpocock/skills/blob/main/skills/productivity/writing-for-agents/SKILL.md)). Advice or an explanation of how to do something is a red flag. Keep it only if session logs show the mistake and agents can be expected to make it often, and say so in the pull request. Test the text before you claim that it helps.
- Do not wrap prose by hand in pull requests, commits, issues, and docs. Write each paragraph and each list item as one line.
- In pull requests, commits, comments, and docs, leave out what GitHub already shows, such as CI states. Name a version only after its tag exists, because other merges can change the next one.
- Write the description of a pull request by the skill `technical-writing` of the plugin pstack. You cannot invoke that skill, but the maintainer allows you to read its `SKILL.md` in the folder of the plugin. If the plugin is not installed, read [the public copy](https://github.com/cursor/plugins/blob/main/pstack/skills/technical-writing/SKILL.md).
- Start the body of a pull request from `.github/pull_request_template.md`. The release prints its `## Why` section to people who have not seen the code. It comes from the squash commit, so finish it before the merge.

## Workflow

- Run Python and its tools with `uv run`, and change dependencies with `uv add` and `uv remove`.
- At the start of a session, run `uv run prek install` once, only in the root worktree. Every other worktree shares its Git hooks. In Claude Code, `.claude/hooks/session-start.sh` does this for you.
- Before you commit, run `uv run prek run --files <paths>` on the files you changed, so that the hooks leave other files alone. It formats, lints, and checks types. Do not bypass the hooks with `--no-verify`.
- Run the tests with `uv run pytest`. For some of the tests, use `uv run pytest --no-cov -k <pattern>`, because a run fails below the required coverage.
- Commit and pull request titles have the form `<type>(<scope>): <description>`, and the scope is required.
- Before a merge, run an established review skill, such as `/code-review`, on the current head. Then settle every thread, and wait for each review that still runs.
- Before you ask for a merge, let an agent that did not write the description try to disprove it. A review of the code does not do that. `docs/agents/audit-description.md` has the instructions for that agent.
- A question to the maintainer about a merge says for each pull request what its goal is, what it does, why it is ready, what its risk is, and what the audit of its description by `technical-writing` found.
- Read `.claude/rules/ci-pipelines.md` before you change `.github/` or check a release, and `.claude/rules/blood.md` before you change `blood/`, the outline, the check of a file, or what a wheel holds.

## When the maintainer corrects you

Fix the mistake and add the rule here. If the rule was already here, make something enforce it in the same change. Remove a rule once its mistake cannot happen. These rules have a check. The others rest on review.

| Rule                                                 | Enforced by                                                         |
| ---------------------------------------------------- | ------------------------------------------------------------------- |
| No private Python names                              | `.github/scripts/check_private_names.py`, in the commit hook and CI |
| A test uses the fakes it installs with `monkeypatch` | `fakes_must_run` in `tests/conftest.py`                             |
| Commit and pull request titles follow the convention | The `conventional-pre-commit` hook, also in `pull-request.yml`      |
| A change in the release says why                     | `pull-request.yml` checks its form, and the audit checks its truth  |
| A feature names the projects it was compared with    | `pull-request.yml` checks the links, and the audit opens them       |
| A schema that is only implied is marked as implied   | The required field `SchemaInfo.implied`                             |
| A breaking change starts no major release for now    | `.github/scripts/next_version.py`, with a test                      |

## Agent skills

### Issue tracker

Issues and specs live in this repo's GitHub Issues. See `docs/agents/issue-tracker.md`.

### Triage labels

The issue tracker has `needs-triage`, `ready-for-agent`, and `wontfix`. The skills also name `needs-info` and `ready-for-human`, which the tracker does not have: create the label before you first use it. See `docs/agents/triage-labels.md`.

### Domain docs

Single-context: the terms are in `CONTEXT.md` at the repo root, and the reasons for design choices are in `docs/research/`. The repo has no `docs/adr/`. See `docs/agents/domain.md`.
