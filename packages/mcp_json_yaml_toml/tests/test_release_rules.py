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
NOTE = "A long file stopped the server with `RecursionError`.\n\nIt returns the first page now."
STEPS = "Calls of `data_merge` fail. Use yq:\n\n```sh\nyq ea a.yml b.yml\n```"


def fill(note: str = "", steps: str = "") -> str:
    return TEMPLATE.replace(
        "````release-note\n\n", f"````release-note\n{note}\n"
    ).replace("````upgrade-steps\n\n", f"````upgrade-steps\n{steps}\n")


def pull(number: int, body: str | None, **changes: Any) -> dict[str, Any]:
    merged = {"merged_at": "2026-01-01", "base": {"label": f"{OWNER}:main"}}
    return {"number": number, "body": body, **merged, **changes}


class Repository:
    """A repository after v1.2.3, with a GitHub that knows the pull requests of each commit."""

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
        """Write the notes with the commands of auto-publish.yml."""
        commits = self.git_cliff("--bump", "--unreleased", "--context")
        changes = self.path / "changes.json"
        changes.write_text(
            self.run(sys.executable, SCRIPT, "notes", text=commits), encoding="utf-8"
        )
        return self.git_cliff("--from-context", changes)


@pytest.fixture
def repository(tmp_path: Path) -> Repository:
    return Repository(tmp_path)


def check(
    tmp_path: Path,
    title: str,
    body: str | None,
    *,
    repository: Path = ROOT,
    commits: str = "HEAD..HEAD",
) -> str:
    event = tmp_path / "event.json"
    event.write_text(
        json.dumps({"pull_request": {"title": title, "body": body}}), encoding="utf-8"
    )
    path = os.pathsep.join([str(PROGRAMS), os.environ["PATH"]])
    result = subprocess.run(
        [sys.executable, SCRIPT, "check", commits],
        cwd=repository,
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


BARE_FENCE = "Run:\n\n```\nyq a.yml\n```\n\nThen look."


@pytest.mark.parametrize(
    ("body", "printed"),
    [
        pytest.param(fill(NOTE), NOTE, id="filled template"),
        pytest.param(fill(NOTE).replace("\n", "\r\n"), NOTE, id="CRLF"),
        pytest.param(fill("  - One\n  - Two"), "  - One\n  - Two", id="indented"),
        pytest.param(fill(BARE_FENCE), BARE_FENCE, id="code"),
        pytest.param(fill(STEPS), STEPS, id="code with a language"),
        pytest.param(
            fill("Run:\n\n```\n\n# comment\nyq\n```\n\nThen look."),
            "Run:\n\n```\n\n# comment\nyq\n```\n\nThen look.",
            id="code with a comment",
        ),
        pytest.param(
            f"{fill(NOTE)}\n## Summary by a bot\n\n```\nx\n```\n",
            NOTE,
            id="bot section",
        ),
        pytest.param(
            f"````release-note\n{NOTE}\n````\n\n---\nMade by a bot\n\n```\nx\n```",
            NOTE,
            id="trailer",
        ),
        pytest.param(
            f"<!--\n```release-note\nHidden\n```\n-->\n\n{fill(NOTE)}",
            NOTE,
            id="comment",
        ),
        pytest.param(
            f"> ```release-note\n> Quoted\n> ```\n\n{fill(NOTE)}", NOTE, id="quote"
        ),
        pytest.param(
            fill("{{ version }} {% raw %} {# x #} <b>&amp;"),
            "{{ version }} {% raw %} {# x #} <b>&amp;",
            id="template syntax",
        ),
        pytest.param(fill(), "Body of the commit.", id="empty template"),
        pytest.param(None, "Body of the commit.", id="no body"),
    ],
)
def test_release_note_when_a_pull_request_has_one_then_the_release_prints_exactly_it(
    repository: Repository, body: str | None, printed: str
) -> None:
    sha = repository.commit("fix(a): b (#7)\n\nBody of the commit.", pull(7, body))

    assert repository.notes().partition(f"{sha}))\n\n")[2] == printed


def test_release_note_when_a_change_breaks_then_the_upgrade_steps_follow_the_note(
    repository: Repository,
) -> None:
    repository.commit("refactor(a)!: b (#7)\n\nBody.", pull(7, fill(NOTE, STEPS)))

    notes = repository.notes()

    assert notes.endswith(f"{NOTE}\n\n##### How to upgrade\n\n{STEPS}")
    assert "Body." not in notes


@pytest.mark.parametrize(
    ("message", "after"),
    [
        ("fix(a): b\n\nBREAKING CHANGE: Use c.", "\n\nBREAKING CHANGE: Use c."),
        ("fix(a)!: b", ""),
    ],
)
def test_release_note_when_only_the_commit_breaks_then_its_own_text_follows_the_note(
    repository: Repository, message: str, after: str
) -> None:
    repository.commit(message, pull(7, fill(NOTE)))

    assert repository.notes().endswith(f"{NOTE}{after}")


@pytest.mark.parametrize("way", ["merge", "rebase"])
def test_release_note_when_a_pull_request_lands_as_several_commits_then_the_first_printed_has_it(
    repository: Repository, way: str
) -> None:
    change = pull(8, fill(NOTE, STEPS))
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

    assert notes.count(NOTE) == notes.count(STEPS) == 1
    assert f"{breaking}))\n\n{NOTE}\n" in notes
    assert "Body of one." in notes
    assert "Body of three." in notes
    assert "Body of two." not in notes


def test_release_note_when_other_pull_requests_hold_the_commit_then_they_are_not_read(
    repository: Repository,
) -> None:
    repository.commit(
        "fix(a): b (#7)",
        pull(4, fill("Closed."), merged_at=None),
        pull(5, fill("Stacked."), base={"label": f"{OWNER}:topic"}),
        pull(6, fill("Fork."), base={"label": "someone:main"}),
        pull(7, fill(NOTE)),
    )

    assert repository.notes().endswith(NOTE)


def test_release_note_when_github_does_not_answer_then_the_release_stops(
    repository: Repository,
) -> None:
    repository.commit("fix(a): b (#7)", pull(7, fill(NOTE)))
    shutil.rmtree(repository.api)

    with pytest.raises(subprocess.CalledProcessError) as error:
        repository.notes()

    assert "gh failed" in error.value.stderr


def test_release_note_when_a_block_is_not_certain_then_the_release_stops(
    repository: Repository,
) -> None:
    repository.commit("fix(a): b (#7)", pull(7, f"````release-note\n{NOTE}\n"))

    with pytest.raises(subprocess.CalledProcessError) as error:
        repository.notes()

    assert "Pull request #7: The `release-note` block" in error.value.stderr


@pytest.mark.parametrize(
    ("title", "body"),
    [
        ("fix(a): b", fill(NOTE)),
        ("revert(a): b", fill(NOTE)),
        ("docs(a)!: b", fill(NOTE, STEPS)),
        ("ci(a): b", TEMPLATE),
        ("ci(a): b", None),
        ("chore(deps): bump a", "Bumps a.\n\n```\nBREAKING CHANGE: b\n```"),
    ],
)
def test_check_when_the_blocks_fit_the_title_then_it_passes(
    tmp_path: Path, title: str, body: str | None
) -> None:
    assert not check(tmp_path, title, body)


NO_TYPE = "does not start with a type"
NOT_IN_RELEASE = "is not in the release"
NO_NOTE = "prints the `release-note` block"
NO_STEPS = "prints the `upgrade-steps` block"


@pytest.mark.parametrize(
    ("title", "body", "problems"),
    [
        ("fix(a): b", TEMPLATE, [NO_NOTE]),
        ("feat(a): b", None, [NO_NOTE]),
        ("feat(a)!: b", TEMPLATE, [NO_NOTE, NO_STEPS]),
        ("docs(a)!: b", fill(NOTE), [NO_STEPS]),
        ("fix(a): b", fill(NOTE, STEPS), ["the title has no `!`"]),
        ("ci(a): b", fill(NOTE), [NOT_IN_RELEASE]),
        ("ci(a): b", fill(NOTE, STEPS), [NOT_IN_RELEASE, NOT_IN_RELEASE]),
        ("Fix(a): b", fill(NOTE), ["lower case"]),
        ("Fix(a): b", TEMPLATE, ["lower case", NO_NOTE]),
        ("fixup! fix(a): b", TEMPLATE, [NO_TYPE]),
        ("Merge branch a", TEMPLATE, [NO_TYPE]),
    ],
)
def test_check_when_the_blocks_do_not_fit_the_title_then_it_names_each_problem(
    tmp_path: Path, title: str, body: str | None, problems: list[str]
) -> None:
    errors = check(tmp_path, title, body).splitlines()

    assert len(errors) == len(problems)
    for error, problem in zip(errors, problems, strict=True):
        assert error.startswith("::error::")
        assert problem in error


NOT_CLOSED = "has no closing line"
HTML = "has HTML in it"
THREE_BACKTICKS = "`release-note` block with four backticks"


@pytest.mark.parametrize(
    ("body", "problem"),
    [
        pytest.param("````release-note\nText", NOT_CLOSED, id="open"),
        pytest.param(
            f"{fill(NOTE)}\n````upgrade-steps\nText\n````",
            "two `upgrade-steps` blocks",
            id="two of a kind",
        ),
        pytest.param(
            "````release-note\nText\n\n````upgrade-steps\n````",
            NOT_CLOSED,
            id="ended by the next block",
        ),
        pytest.param(fill("```sh\nyq"), NOT_CLOSED, id="open code inside"),
        pytest.param(fill("<!-- Say who.\nIt broke."), HTML, id="open comment"),
        pytest.param(fill("<!-- todo -->"), HTML, id="only a comment"),
        pytest.param(fill("<details>\n\nIt broke."), HTML, id="open tag"),
        pytest.param(
            f"```release-note\n{NOTE}\n```", THREE_BACKTICKS, id="three backticks"
        ),
        pytest.param(f"~~~~release-note\n{NOTE}\n~~~~", THREE_BACKTICKS, id="tildes"),
        pytest.param(
            fill("Run:\n````\nyq\n````\nMore."),
            "other than `release-note`",
            id="four backticks inside",
        ),
    ],
)
def test_check_when_the_end_of_a_block_is_not_certain_then_it_refuses_the_block(
    tmp_path: Path, body: str, problem: str
) -> None:
    assert problem in check(tmp_path, "fix(a): b", body)


@pytest.mark.parametrize(
    "first",
    [
        "fix(a): one\n\nBREAKING CHANGE: Use c.",
        "Update stuff\n\nBREAKING CHANGE: Use c.",
        "feat(a)!: one",
    ],
)
@pytest.mark.parametrize(
    ("title", "body", "problem"),
    [
        ("ci(a): b", TEMPLATE, "the title has no `!`"),
        ("fix(a): b", fill(NOTE), "the title has no `!`"),
        ("fix(a)!: b", fill(NOTE, STEPS), ""),
    ],
)
def test_check_when_a_commit_of_the_pull_request_breaks_then_the_title_must_say_so(
    repository: Repository, title: str, body: str, problem: str, first: str
) -> None:
    repository.commit(first)
    repository.commit("fix(a): two")

    errors = check(
        repository.path, title, body, repository=repository.path, commits="v1.2.3..HEAD"
    )

    assert problem in errors
    assert bool(errors) == bool(problem)


def test_check_when_the_title_and_body_hold_commands_then_it_neither_runs_nor_prints_them(
    tmp_path: Path,
) -> None:
    made = tmp_path / "made"
    command = f"$(touch {made}) `touch {made}` ##[error]::error::"

    errors = check(tmp_path, f"ci(a): {command}", fill(f"::error::\n{command}"))

    assert NOT_IN_RELEASE in errors
    assert str(made) not in errors
    assert not made.exists()


def test_check_when_the_commits_have_long_messages_then_it_still_answers(
    repository: Repository,
) -> None:
    for _ in range(3):
        repository.commit(f"fix(a): b\n\n{'Long. ' * 10_000}")

    assert not check(
        repository.path,
        "fix(a): b",
        fill(NOTE),
        repository=repository.path,
        commits="v1.2.3..HEAD",
    )
