from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

ROOT = Path(__file__).parents[3]
CONFIG = ROOT / "cliff.toml"
SCRIPT = ROOT / ".github/scripts/release_note.py"
TEMPLATE = (ROOT / ".github/pull_request_template.md").read_text(encoding="utf-8")
OWNER = "bitflight-devops"
REPOSITORY = f"{OWNER}/mcp-json-yaml-toml"
PROGRAMS = Path(sys.executable).parent
GIT = ("git", "-c", "user.name=t", "-c", "user.email=t@t", "-c", "commit.gpgsign=false")
WHY = "A long file stopped the server with `RecursionError`.\n\nIt returns the first page now."


def fill(why: str) -> str:
    return TEMPLATE.replace("\n## What changed", f"\n{why}\n\n## What changed")


def pull(number: int, body: str | None, **changes: Any) -> dict[str, Any]:
    merged = {"merged_at": "2026-01-01", "base": {"label": f"{OWNER}:main"}}
    return {"number": number, "body": body, **merged, **changes}


class Repository:
    def __init__(self, path: Path) -> None:
        self.path = path
        self.api = path / "api"
        gh = path / "bin/gh"
        gh.parent.mkdir()
        gh.write_text(f'#!/bin/sh\nexec cat "{self.api}/$2"\n', encoding="utf-8")
        gh.chmod(0o755)
        self.env = {
            **os.environ,
            "PATH": os.pathsep.join([
                str(gh.parent),
                str(PROGRAMS),
                os.environ["PATH"],
            ]),
            "GITHUB_REPOSITORY": REPOSITORY,
        }
        self.run(*GIT, "init", "--initial-branch=main")
        self.commit("feat: start")
        self.run(*GIT, "tag", "v1.2.3")

    def run(self, *command: str | Path, text: str | None = None) -> str:
        return subprocess.run(
            command,
            cwd=self.path,
            env=self.env,
            input=text,
            check=True,
            capture_output=True,
            encoding="utf-8",
        ).stdout.strip()

    def commit(self, message: str, *pulls: dict[str, Any]) -> str:
        self.run(*GIT, "commit", "--allow-empty", "-m", message)
        sha = self.run(*GIT, "rev-parse", "HEAD")
        answer = self.api / f"repos/{REPOSITORY}/commits/{sha}/pulls"
        answer.parent.mkdir(parents=True)
        answer.write_text(json.dumps(pulls), encoding="utf-8")
        return sha

    def git_cliff(self, *args: str | Path) -> str:
        return self.run(PROGRAMS / "git-cliff", "--config", CONFIG, *args)

    def notes(self) -> str:
        """Follow the "Write the notes" step of auto-publish.yml, without its length limit."""
        commits = self.git_cliff("--bump", "--unreleased", "--context")
        changes = self.path / "changes.json"
        changes.write_text(
            self.run(sys.executable, SCRIPT, "notes", text=commits), encoding="utf-8"
        )
        return self.git_cliff("--from-context", changes)


@pytest.fixture
def repository(tmp_path: Path) -> Repository:
    return Repository(tmp_path)


def check(tmp_path: Path, title: str, body: str | None) -> str:
    event = tmp_path / "event.json"
    event.write_text(
        json.dumps({"pull_request": {"title": title, "body": body}}), encoding="utf-8"
    )
    path = os.pathsep.join([str(PROGRAMS), os.environ["PATH"]])
    result = subprocess.run(
        [sys.executable, SCRIPT, "check"],
        cwd=ROOT,
        env={**os.environ, "PATH": path, "GITHUB_EVENT_PATH": str(event)},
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
        (["feat(a)!: b"], "v2.0.0"),
        (["docs(a)!: b"], "v2.0.0"),
        (["refactor: b\n\nWhy.\n\nBREAKING CHANGE: c"], "v2.0.0"),
        (["refactor: b\n\nWhy.\nBREAKING CHANGE: c"], "v2.0.0"),
        (["feat(a): b\nWhy."], "v1.3.0"),
        (["fix(a): do not write BREAKING CHANGE: into a title"], "v1.2.4"),
    ],
)
def test_release_rules_when_commits_follow_a_tag_then_their_types_pick_the_version(
    repository: Repository, messages: list[str], version: str
) -> None:
    for message in messages:
        repository.commit(message)

    assert repository.git_cliff("--bumped-version") == version


def test_release_rules_when_commits_have_no_pull_request_then_notes_give_their_bodies(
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

    pulls = f"https://github.com/{REPOSITORY}/pull"
    assert "compare/v1.2.3...v2.0.0" in notes
    assert f"#### a: read `<b>` & c ([#7]({pulls}/7))" in notes
    assert "\n\nIt broke.\n\n- One\n- Two\n\nNote: more" in notes
    assert f"#### d: drop e ([#8]({pulls}/8))" in notes
    assert "\n\nUnused.\n\nBREAKING CHANGE: e is gone." in notes
    assert notes.count("e is gone") == 1
    assert notes.index("Breaking Changes") < notes.index("Bug Fixes")
    for left_out in ("Co-Authored-By", "Claude-Session", "hide this", "Hidden"):
        assert left_out not in notes


CODE = "Run:\n\n```sh\n## All files\nyq a.yml\n```\n\n### Then\n\n- Look."


@pytest.mark.parametrize(
    ("body", "printed"),
    [
        pytest.param(fill(WHY), WHY, id="filled template"),
        pytest.param(fill(WHY).replace("\n", "\r\n"), WHY, id="CRLF"),
        pytest.param(fill(CODE), CODE, id="code and a smaller heading"),
        pytest.param(f"## Why\n{WHY}", WHY, id="only this section"),
        pytest.param(
            f"## Scope\n\nAll.\n\n## Why\n\n{WHY}\n\n# Bot\n\nx", WHY, id="order"
        ),
        pytest.param(f"> ## Why\n>\n> Quoted\n\n{fill(WHY)}", WHY, id="quote"),
        pytest.param(f"## Why\n\n<!-- Hint. --> {WHY}", WHY, id="text after a hint"),
        pytest.param(
            fill("{{ version }} {% raw %} {# x #} &amp;"),
            "{{ version }} {% raw %} {# x #} &amp;",
            id="template syntax",
        ),
        pytest.param(TEMPLATE, "Body of the commit.", id="empty template"),
        pytest.param(
            "## Why\n\n<!-- a --> <!-- b -->\n", "Body of the commit.", id="only hints"
        ),
        pytest.param("Bumps a.", "Body of the commit.", id="no section"),
        pytest.param(None, "Body of the commit.", id="no body"),
    ],
)
def test_release_when_a_pull_request_says_why_then_the_release_prints_exactly_it(
    repository: Repository, body: str | None, printed: str
) -> None:
    sha = repository.commit("fix(a): b (#7)\n\nBody of the commit.", pull(7, body))

    assert repository.notes().partition(f"{sha}))\n\n")[2] == printed


def test_release_when_only_the_commit_says_what_breaks_then_the_release_prints_that_too(
    repository: Repository,
) -> None:
    sha = repository.commit(
        "fix(a): b (#7)\n\nBody.\n\nBREAKING CHANGE: option x is gone, use y.",
        pull(7, fill(WHY)),
    )

    text = repository.notes().partition(f"{sha}))\n\n")[2]
    assert text == f"{WHY}\n\noption x is gone, use y."


@pytest.mark.parametrize("way", ["merge", "rebase"])
def test_release_when_a_pull_request_lands_as_several_commits_then_the_first_printed_has_it(
    repository: Repository, way: str
) -> None:
    change = pull(8, fill(WHY))
    if way == "merge":
        repository.run(*GIT, "checkout", "-b", "topic")
    repository.commit("ci(a): left out", change)
    repository.commit("fix(a): one\n\nBody of one.", change)
    breaking = repository.commit("feat(a)!: two\n\nBody of two.", change)
    repository.commit("fix(a): three\n\nBody of three.", change)
    if way == "merge":
        repository.run(*GIT, "checkout", "main")
        repository.run(*GIT, "merge", "--no-ff", "topic", "-m", "Merge pull request #8")

    notes = repository.notes()

    assert notes.count(WHY) == 1
    assert f"{breaking}))\n\n{WHY}\n" in notes
    assert "Body of one." in notes
    assert "Body of three." in notes
    assert "Body of two." not in notes


def test_release_when_other_pull_requests_hold_the_commit_then_they_are_not_read(
    repository: Repository,
) -> None:
    repository.commit(
        "fix(a): b (#7)",
        pull(4, fill("Closed."), merged_at=None),
        pull(5, fill("Stacked."), base={"label": f"{OWNER}:topic"}),
        pull(6, fill("Fork."), base={"label": "someone:main"}),
        pull(7, fill(WHY)),
    )

    assert repository.notes().endswith(WHY)


def test_release_when_github_does_not_answer_then_the_release_stops(
    repository: Repository,
) -> None:
    repository.commit("fix(a): b (#7)", pull(7, fill(WHY)))
    shutil.rmtree(repository.api)

    with pytest.raises(subprocess.CalledProcessError) as error:
        repository.notes()

    assert "gh failed" in error.value.stderr


@pytest.mark.parametrize(
    ("title", "body"),
    [
        ("fix(a): b", fill(WHY)),
        ("revert(a): b", fill(WHY)),
        ("docs(a)!: b", fill(WHY)),
        ("ci(a): b", fill(WHY)),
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


@pytest.mark.parametrize(
    ("title", "body", "problems"),
    [
        ("fix(a): b", TEMPLATE, [NO_WHY]),
        ("feat(a): b", None, [NO_WHY]),
        ("docs(a)!: b", TEMPLATE, [NO_WHY]),
        ("fix(a): b", TEMPLATE.replace("## Why", f"{WHY}\n\n## Reason"), [NO_WHY]),
        ("fix(a): b", f"## Why\n\n<!-- Hint.\n\n{WHY}", [NO_WHY]),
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
