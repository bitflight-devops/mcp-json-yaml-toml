from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).parents[3]
CONFIG = ROOT / "cliff.toml"
SCRIPT = ROOT / ".github/scripts/release_note.py"
NEXT_VERSION = ROOT / ".github/scripts/next_version.py"
WRITE_NOTES = ROOT / ".github/scripts/write_notes.py"
TEMPLATE = (ROOT / ".github/pull_request_template.md").read_text(encoding="utf-8")
REPOSITORY = "https://github.com/bitflight-devops/mcp-json-yaml-toml"
PROGRAMS = Path(sys.executable).parent
PATH = os.pathsep.join([str(PROGRAMS), os.environ["PATH"]])
GIT = ("git", "-c", "user.name=t", "-c", "user.email=t@t", "-c", "commit.gpgsign=false")
WHY = "A long file stopped the server with `RecursionError`.\n\nIt returns the first page now."


def fill(why: str) -> str:
    return TEMPLATE.replace("\n## What changed", f"\n{why}\n\n## What changed")


# Answers only for the commits that a test names, so any other question stops the release
GH = """#!/bin/sh
commit=${2#'repos/{owner}/{repo}/commits/'}
cat "pulls/${commit%/pulls}"
"""


class Repository:
    def __init__(self, path: Path) -> None:
        self.path = path
        (path / "pulls").mkdir()
        (path / "gh").write_text(GH, encoding="utf-8")
        (path / "gh").chmod(0o755)
        self.run(*GIT, "init", "--initial-branch=main")
        self.commit("feat: start")
        self.run(*GIT, "tag", "v1.2.3")

    def run(self, *command: str | Path) -> str:
        return subprocess.run(
            command,
            cwd=self.path,
            env={**os.environ, "PATH": f"{self.path}{os.pathsep}{PATH}"},
            check=True,
            capture_output=True,
            encoding="utf-8",
        ).stdout.strip()

    def commit(self, message: str) -> str:
        self.run(*GIT, "commit", "--allow-empty", "-m", message)
        return self.run(*GIT, "rev-parse", "HEAD")

    def next_version(self) -> str:
        return self.run(sys.executable, NEXT_VERSION)

    def notes(self) -> str:
        return self.run(sys.executable, WRITE_NOTES, self.next_version())

    def merge(self, title: str, *bodies: str | None) -> None:
        """Commit only the title. Each body is from a pull request, the last from the merged one."""
        sha = self.commit(title)
        shas = [*["0" * 40] * (len(bodies) - 1), sha]
        pulls = [
            {"merge_commit_sha": merged, "body": body}
            for merged, body in zip(shas, bodies, strict=False)
        ]
        (self.path / "pulls" / sha).write_text(json.dumps(pulls), encoding="utf-8")


@pytest.fixture
def repository(tmp_path: Path) -> Repository:
    return Repository(tmp_path)


def check(tmp_path: Path, title: str, body: str | None) -> str:
    event = tmp_path / "event.json"
    event.write_text(
        json.dumps({"pull_request": {"title": title, "body": body}}), encoding="utf-8"
    )
    result = subprocess.run(
        [sys.executable, SCRIPT],
        cwd=ROOT,
        env={**os.environ, "PATH": PATH, "GITHUB_EVENT_PATH": str(event)},
        check=False,
        capture_output=True,
        encoding="utf-8",
    )
    assert result.returncode == bool(result.stdout), result.stderr
    return result.stdout


@pytest.mark.parametrize(
    ("messages", "version"),
    [
        ([], "v1.2.3"),
        (["docs(a): b", "ci(a): b", "chore(a): b"], "v1.2.3"),
        (["Merge pull request #1 from a/b", "unknown(a): b"], "v1.2.3"),
        (["fix(a): b"], "v1.2.4"),
        (["perf(a): b"], "v1.2.4"),
        (['Revert "feat(a): b (#1)" (#2)\n\nThis reverts commit 1234567.'], "v1.2.4"),
        (["feat(a): b", "fix(a): b"], "v1.3.0"),
        (["feat(a)!: b"], "v1.3.0"),
        (["docs(a)!: b"], "v1.3.0"),
        (["refactor: b\n\nWhy.\n\nBREAKING CHANGE: c"], "v1.3.0"),
        (["refactor: b\n\nWhy.\nBREAKING CHANGE: c"], "v1.3.0"),
        (["feat(a): b\nWhy."], "v1.3.0"),
        (["fix(a): do not write BREAKING CHANGE: into a title"], "v1.2.4"),
    ],
)
def test_release_rules_when_commits_follow_a_tag_then_their_types_pick_the_version(
    repository: Repository, messages: list[str], version: str
) -> None:
    for message in messages:
        repository.commit(message)

    assert repository.next_version() == version


def test_release_rules_when_commits_do_not_say_why_then_notes_give_their_bodies(
    repository: Repository,
) -> None:
    trailers = "Co-Authored-By: A <a@a>\nClaude-Session: https://x/y"
    for message in (
        f"fix(a): read `<b>` & c (#7)\n\nIt broke.\n\n- One\n- Two\n\nNote: more\n\n{trailers}",
        f"refactor(d)!: drop e (#8)\n\nUnused.\n\nBREAKING CHANGE: e is gone.\n\n{trailers}",
        "ci(f): hide this (#9)\n\nHidden.",
    ):
        repository.commit(message)

    notes = repository.notes()

    assert f"({REPOSITORY}/compare/v1.2.3...v1.3.0)" in notes
    assert (
        "#### Read `<b>` & c\n\nIt broke.\n\n- One\n- Two\n\nNote: more\n\n"
        f"([#7]({REPOSITORY}/pull/7))"
    ) in notes
    assert (
        "#### Drop e\n\nUnused.\n\nBREAKING CHANGE: e is gone.\n\n"
        f"([#8]({REPOSITORY}/pull/8))"
    ) in notes
    assert notes.count("e is gone") == 1
    assert notes.index("Breaking Changes") < notes.index("Bug Fixes")
    for left_out in ("Co-Authored-By", "Claude-Session", "hide this", "Hidden"):
        assert left_out not in notes


CODE = "Run:\n\n```sh\n# All files\nyq a.yml\n```\n\n### Then\n\n- Look."


@pytest.mark.parametrize(
    ("body", "printed"),
    [
        pytest.param(fill(WHY), WHY, id="filled template"),
        pytest.param(fill(WHY).replace("\n", "\r\n"), WHY, id="CRLF"),
        pytest.param(fill(CODE), CODE, id="code and a smaller heading"),
        pytest.param(f"## Why\n{WHY}", WHY, id="only this section"),
        pytest.param(
            f"## Scope\n\nAll.\n\n## Why\n\n{WHY}\n\n## Bot\n\nx", WHY, id="order"
        ),
        pytest.param(f"> ## Why\n>\n> Quoted\n\n{fill(WHY)}", WHY, id="quote"),
        pytest.param(f"## Why\n\n<!-- Hint. --> {WHY}", WHY, id="text after a hint"),
        pytest.param(
            fill("{{ version }} {% raw %} {# x #} &amp;"),
            "{{ version }} {% raw %} {# x #} &amp;",
            id="template syntax",
        ),
        pytest.param(f"{fill(WHY)}\nCloses #1", WHY, id="issue at the end"),
        pytest.param(
            "## Why\n\nOne. <!-- a -->\n\n<!-- b\nc --> <!-- d -->\n\nTwo.",
            "One. <!-- a -->\n\n\n\nTwo.",
            id="hints between text",
        ),
        pytest.param("Bumps a.", "Bumps a.", id="no section"),
    ],
)
def test_release_when_a_commit_says_why_then_the_release_prints_exactly_that(
    repository: Repository, body: str, printed: str
) -> None:
    repository.commit(f"fix(a): b (#7)\n\n{body}")

    assert f"#### B\n\n{printed}\n\n([#7]({REPOSITORY}/pull/7))" in repository.notes()


def test_release_when_a_squash_commit_has_no_text_then_the_reason_comes_from_its_pull_request(
    repository: Repository,
) -> None:
    merged = fill(WHY).replace("\n", "\r\n")
    repository.merge("fix(a)!: b (#7)", fill("Another pull request."), merged)
    repository.commit(f"fix(c): d (#8)\n\n{fill('It has a text.')}")

    notes = repository.notes()

    assert f"#### B\n\n{WHY}\n\n([#7]({REPOSITORY}/pull/7))" in notes
    assert f"#### D\n\nIt has a text.\n\n([#8]({REPOSITORY}/pull/8))" in notes


@pytest.mark.parametrize("bodies", [(), (None,)], ids=["no pull request", "no text"])
def test_release_when_no_pull_request_has_the_reason_either_then_it_prints_the_title(
    repository: Repository, bodies: tuple[None, ...]
) -> None:
    repository.merge("fix(a): b (#7)", *bodies)

    assert f"#### B\n\n([#7]({REPOSITORY}/pull/7))" in repository.notes()


def test_release_when_a_line_outside_the_reason_says_what_breaks_then_it_prints_that_too(
    repository: Repository,
) -> None:
    repository.commit(f"fix(a): b\n\n{fill(WHY)}\n\nBREAKING CHANGE: use y, not x.")

    assert f"{WHY}\n\nuse y, not x.\n" in repository.notes()


@pytest.mark.parametrize(
    ("title", "heading", "link"),
    [
        ("fix(a): b (#7)", "B", f"[#7]({REPOSITORY}/pull/7)"),
        (
            "fix(a): b, as in (#6) (#7)",
            f"B, as in ([#6]({REPOSITORY}/pull/6))",
            f"[#7]({REPOSITORY}/pull/7)",
        ),
        ("fix(a): b", "B", "[{short}]({url}/commit/{sha})"),
    ],
)
def test_release_when_it_prints_a_change_then_the_link_stands_below_the_text(
    repository: Repository, title: str, heading: str, link: str
) -> None:
    sha = repository.commit(f"{title}\n\n{WHY}")

    link = link.format(short=sha[:7], url=REPOSITORY, sha=sha)
    assert f"#### {heading}\n\n{WHY}\n\n({link})" in repository.notes()


@pytest.mark.parametrize(
    ("title", "body"),
    [
        ("fix(a): b", fill(WHY)),
        ("revert(a): b", fill(WHY)),
        ("docs(a)!: b", fill(WHY)),
        ("ci(a): b", fill(WHY)),
        ("fix(a): b", fill(CODE)),
        ("fix(a): b", fill(WHY).replace("\n", "\r\n")),
        ("fix(a): b", fill(f"{WHY} See (#6). <!-- a -->\n\n<!-- b\nc -->\n\nEnd.")),
        ("ci(a): b", TEMPLATE),
        ("ci(a:b): c", None),
        ("chore(deps): bump a", "Bumps a. No BREAKING CHANGE: b"),
    ],
)
def test_check_when_the_release_can_print_the_reason_or_leaves_the_change_out_then_it_passes(
    tmp_path: Path, title: str, body: str | None
) -> None:
    assert not check(tmp_path, title, body)


NO_WHY = "`## Why`"
NO_TYPE = "does not start with a type"
BREAKING = "`BREAKING CHANGE:`"
UNREADABLE = "cannot read"
CUT = "would not print"


@pytest.mark.parametrize(
    ("title", "body", "problems"),
    [
        ("fix(a): b", TEMPLATE, [NO_WHY]),
        ("feat(a): b", None, [NO_WHY]),
        ("docs(a)!: b", TEMPLATE, [NO_WHY]),
        ("fix(a): b", TEMPLATE.replace("## Why", f"{WHY}\n\n## Reason"), [NO_WHY]),
        ("fix(a): b", f"## Why\n\n<!-- Hint.\n\n{WHY}", [NO_WHY]),
        ("fix(a): b", fill("Run:\n\n```sh\n## All\nyq\n```"), [CUT]),
        ("Fix(a): b", fill(WHY), ["lower case"]),
        ("Fix(a): b", TEMPLATE, ["lower case", NO_WHY]),
        ("fixup! fix(a): b", fill(WHY), [NO_TYPE]),
        ("Merge branch a", TEMPLATE, [NO_TYPE]),
        ("fix(a): b", "## Why\n\n  <!-- Hint. -->", [NO_WHY]),
        ("fix(a): b", f"{fill(WHY)}\n\nCloses:", [UNREADABLE]),
        ("Fix(a): b", f"{fill(WHY)}\n\nCloses:", ["lower case"]),
        ("chore(deps): bump a", "Bumps a.\n\nBREAKING CHANGE: b", [BREAKING]),
        ("chore(deps): bump a", "Bumps a.\r\nBREAKING CHANGE: b\r\n", [BREAKING]),
        ("fix(a): b", fill(f"{WHY}\n\nBREAKING CHANGE: c"), [BREAKING]),
        ("fix(a)!: b", fill(f"{WHY}\n\nBREAKING CHANGE: c"), [BREAKING]),
    ],
)
def test_check_when_the_release_would_miss_something_then_it_names_each_problem(
    tmp_path: Path, title: str, body: str | None, problems: list[str]
) -> None:
    errors = check(tmp_path, title, body).splitlines()

    assert len(errors) == len(problems)
    for error, problem in zip(errors, problems, strict=True):
        assert error.startswith("::error::")
        assert problem in error


def test_check_when_the_title_and_body_hold_commands_then_it_neither_runs_nor_prints_them(
    tmp_path: Path,
) -> None:
    made = tmp_path / "made"
    command = f"$(touch {made}) `touch {made}` ##[error]::error::"

    errors = check(tmp_path, f"fix(a): {command}", f"::error::\n{command}")

    assert NO_WHY in errors
    assert str(made) not in errors
    assert not made.exists()
