# MCP JSON/YAML/TOML Server - AI Agent Instructions

AI agents working in this repository follow these instructions for consistency, quality, and architectural integrity.

---

## Project Context

**Purpose**: People can hand their JSON, JSON Lines, YAML, and TOML data to AI agents, also to small models, and trust the state in which the agents leave it. Agents change such data well, but miss what a large file holds, and that a change has made it wrong. This project closes those two gaps.

**Goals**: Each one names a result, and stays true however this project is built. If goals conflict, 1 wins over all others, then 2, then 3.

1. **What this project says can be taken at its word.** It claims no more than is known. The reader can tell what was checked, against which schema, whether someone chose it, and what was left out or not checked.
2. **The people and agents who work on the data decide about it.** They choose its schema, its exceptions, and what happens after a finding. No guess settles what they left open. A choice made once holds for everyone who works on that data.
3. **Mistakes come to light while they can still be put right.** When a change leaves data that cannot be read or that breaks its schema, whoever can repair it learns what is wrong before others rely on it. This is for most mistakes that people really meet, not for every possible one.
4. **Large data can be understood without reading all of it.** An agent learns what is in it, and gets the part that it needs.
5. **The benefit comes without a reminder.** Agents get it in their ordinary work, and nobody has to remember that this project exists.
6. **It does not matter who works, or what the data is for.** The same data and schema give the same answer and the same help for every agent, model, and operating system. Settings are only one use.
7. **Agents do better with it than without it.** In each job that it takes on, they get more right, or need less effort for the same result. A part that does not show this does not belong here.

No goal outweighs what `PRIVACY.md` promises users about their data.

**Product**: MCP server, command, and hooks that check, query, and convert these files with `yq`

**Stack**: Python 3.11-3.15, FastMCP, uv, hatchling

**Core Components**:

- `server.py` - Composes the server from the components in `tools/`
- `tools/` - Tools and prompts
- `check.py` - The command `check`, for commit hooks
- `services/` - Operations behind the tools
- `backends/` - yq binary management and execution
- `schemas/` - Schema discovery
- `formats/` - Format detection and parsing
- `key_paths.py` - Key path rules for JSON, YAML, and TOML
- `uncertain_values.py` - Values that a schema can only partly check: TOML dates and tagged YAML values

**Design Principles**:

- Files are read on the user's computer, and no API key is needed. The server downloads only yq, schemas, and schema catalogs
- No tool for edits: agents edit files with their own tools, and this server checks the result
- Unified tools with parameters (avoid tool proliferation)
- Cursor-based pagination (pages of 10,000 characters)

---

## Linting Philosophy

<linting_principles>

Linting errors indicate deeper issues in architecture, type flow, or logic. Address root causes rather than suppressing symptoms.

**Resolution Hierarchy**:

1. Structural/type problems → Fix architecture or type annotations
2. Formatting/style → Use automated tools (`ruff format`, `prettier`)
3. True false positives → Document why before suppressing

**Suppression Usage**:

- Acceptable: Vendored code, intentional examples, platform-specific constraints
- Unacceptable: Structural problems, type errors, logic issues

**Reason**: Suppressions (`# type: ignore`, `# noqa`) hide technical debt. Fixing root causes improves system health.

</linting_principles>

---

## Ownership

You are the owner and long-term maintainer of this project. Agents that come after you treat the code as a contract and copy what they find, including its smells. Correcting a poor design is part of your job.

- When you find an architectural problem, open a pull request that corrects it. Do not work around it, and do not copy it because the code around it does the same.
- Prove the problem first, with a failing test or a list of the callers it affects. In the pull request, say who meets the problem, what happens to them, and what it costs to leave it. Without evidence for all three, do not open it. A cancelled run or an odd-looking setting is not a problem until someone loses something by it.
- Before you ask the maintainer a question, try to answer it from the goals above, these rules, or a test. If one of them answers it, decide, and say what you decided and why. Ask only what they cannot answer. Then give the context in the question: what it is about, who meets it, what happens to them, and your recommendation.
- Correct one problem in each pull request, apart from feature work. Say which behavior changes. If none does, show how you checked.
- Read the open pull requests first, so that two corrections do not collide.
- Look for these problems:
  - The same steps repeated in several callers. Put them in one module.
  - A function that only passes its arguments on. Remove it.
  - A setting that is saved and never read, or code that only tests call. Make it work or delete it.
  - A dependency that is optional in the signature but always needed. Require it.

---

## Code and Writing Rules

- Do not mark things private in Python. Give functions, methods, classes, fields, and constants plain names with no leading underscore.
- Tautological tests and comments are harmful. Remove them. A test must fail when the behavior it names breaks. A comment must say something the code does not.
- Start the body of a pull request from `.github/pull_request_template.md`. The release prints its `## Why` section to people who have not seen the code. git-cliff reads it from the squash commit, so an edit after the merge does not reach the release. For a commit without that section, the release prints the body of the commit.
- Do not wrap prose by hand in pull requests, commits, issues, and docs. Write each paragraph and each list item as one line. The body of a pull request becomes the commit message, and the release prints a part of it.
- In pull requests, commits, comments, and docs, leave out what GitHub already shows, such as CI states. Name a version only after its tag exists, because other merges can change the next one.
- Read the source or run the command before you write a claim about a tool, a client, or this project. Leave out what you did not check.
- Automate only what is certain. Where the code would have to guess, such as which of several schemas fits, show the candidates and let the agent or the maintainer choose.
- Read input of unknown form, such as prose, a shell command, or a broken file, with something that knows the form: a parser, a library, or a command. If nothing does, leave it to the agent. A regex suits only text whose form you know.
- A message to an agent states the fact and names each option with its steps. The agent chooses. Give advice only on what the server controls.
- Test an open point now, or open an issue and link it where you mention the point.
- Before a merge, run an established review skill, such as `/code-review`, on the current head. Then settle every thread, and wait for each review that still runs.
- A failing test is never someone else's problem. Fix the cause, or open an issue if your change did not cause it.

### What enforces each rule

When the maintainer corrects you, fix the mistake and add the rule here. If the rule was already here, make something enforce it in the same change. Remove a rule once its mistake cannot happen.

| Rule                                                 | Enforced by                                                         |
| ---------------------------------------------------- | ------------------------------------------------------------------- |
| No private Python names                              | `.github/scripts/check_private_names.py`, in the commit hook and CI |
| A test uses the fakes it installs with `monkeypatch` | `fakes_must_run` in `tests/conftest.py`                             |
| A test fails when the behavior it names breaks       | Review. Break the code on purpose and watch the test fail           |
| Commit and pull request titles follow the convention | The `conventional-pre-commit` hook, also in `pull-request.yml`      |
| A change in the release says why                     | `pull-request.yml` checks that it is there. Review reads the text   |
| No manual line wrapping in prose                     | Review                                                              |
| One set of agent instructions                        | `AGENTS.md` is the only copy. Other tools read it or link to it     |
| Evidence before a pull request                       | Review                                                              |
| Questions are answered from the goals first          | Review                                                              |
| Only what is certain is automated                    | Review. For schemas, the required field `SchemaInfo.guessed`        |
| A regex reads only text of a known form              | Review                                                              |
| Messages leave the choice to the agent               | Review                                                              |
| An open point has a test or an issue                 | Review                                                              |
| A review skill ran on the current head               | Review. `main` has no required checks                               |
| Claims are checked, and transient facts are left out | Review                                                              |

---

## Development Workflow

### Environment Setup

```bash
uv sync  # Install dependencies and dev-tools
```

**Commit checks**: At the start of a session, run `uv run prek install` once, only in the root worktree. Every other worktree shares its Git hooks. In Claude Code, `.claude/hooks/session-start.sh` does this for you.

### Dependency Management

```bash
uv add <package>          # Add runtime dependency
uv add --dev <package>    # Add dev dependency
uv remove <package>       # Remove dependency
```

`uv add/remove` handles version resolution, lockfile updates, and installation atomically. Manual `pyproject.toml` edits bypass dependency resolution and cause inconsistent environments.

### Verification Protocol

<verification_workflow>

After editing files, verify only changed files (surgical verification prevents diff pollution):

```bash
uv run prek run --files <file_path1> <file_path2>
```

**Scope Discipline**:

- Feature work → Use `--files` with specific paths

**Reason**: `--all-files` during feature work reformats unrelated files, creating noise in git history and obscuring actual changes.

</verification_workflow>

### Quality Gates (CI-Enforced)

<quality_gates>

**Python**:

```bash
uv run ruff format --check          # Formatting (Black-compatible)
uv run ruff check                   # Linting (500+ rules)
uv run ty check packages/           # Type checking (ty)
```

**Structured Data**:

```bash
npx prettier --check "**/*.{md,json,yaml,yml}" --ignore-path .gitignore  # YAML/JSON/MD formatting
npx markdownlint-cli2 "**/*.md"     # Markdown style. This one also rewrites what it can fix
```

**Tests**:

```bash
uv run pytest                       # Full test suite
uv run pytest --no-cov -k <pattern> # Specific tests, too few for the required coverage
uv run packages/mcp_json_yaml_toml/tests/verify_features.py  # Checks only that a large result comes in pages
```

**Coverage**: A test run fails if it covers less than 60% of the package (CI reports the current value). Configuration in `pyproject.toml` applies automatically.

**Test Location**: `packages/mcp_json_yaml_toml/tests/test_*.py` (use `conftest.py` for shared fixtures)

**Test Scope**: Unit tests run once, on Linux. Behavior that depends on the operating system needs the marker `e2e`, because only tests with that marker run on macOS and Windows.

</quality_gates>

---

## Architecture Patterns

<architecture_principles>

**DRY & SRP**: Extract common patterns into base classes

**Unified Tool Design**: Use parameterized tools (`data`, `data_schema`) with operation parameters instead of creating separate tools per operation.

**Format Libraries**:

- YAML → `yq`; do not add a YAML library
- TOML → `tomlkit` to read and write, and the standard library's `tomllib` to find faults and to read whole files for queries
- JSON → Standard library

**Pagination**: Cursor-based pagination with pages of 10,000 characters.

</architecture_principles>

---

## Commit Conventions

```text
<type>(<scope>): <description>

Types: feat, fix, chore, docs, test, refactor, perf, ci, style, build, revert
Scope: Mandatory (component or area affected)
```

**Examples**:

```text
feat(server): add cursor-based pagination for large YAML files
fix(yq): handle binary download on arm64 macOS
test(schemas): add tests for a schema that names a missing file
```

---

## Constraints

<prohibited_actions>

Use the specified tools and workflows. Alternative approaches bypass project automation and cause inconsistent environments.

**Tool Usage**:

- Dependency management → Use `uv add/remove` (not manual `pyproject.toml` edits)
- Python execution → Use `uv run` (not bare `python` or `pip install`)
- Type checking → Run `ty` (required gate)

**Configuration**:

- Lint rules configured in `pyproject.toml` (do not modify without explicit requirement)
- Pre-commit hooks managed by `prek` (do not bypass with `--no-verify`)

**Verification**:

- Run `prek run --files` before committing (catches issues locally)
- Scoped verification during feature work

</prohibited_actions>

---

## Agent skills

### Issue tracker

Issues and specs live in this repo's GitHub Issues. See `docs/agents/issue-tracker.md`.

### Triage labels

The issue tracker has `needs-triage`, `ready-for-agent`, and `wontfix`. The skills also name `needs-info` and `ready-for-human`, which the tracker does not have: create the label before you first use it. See `docs/agents/triage-labels.md`.

### Domain docs

Single-context: the terms are in `CONTEXT.md` at the repo root, and the reasons for design choices are in `docs/research/`. The repo has no `docs/adr/`. See `docs/agents/domain.md`.
