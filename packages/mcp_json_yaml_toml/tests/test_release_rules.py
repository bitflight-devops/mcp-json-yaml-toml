"""Tests for the rules in cliff.toml that pick a version and write the release notes."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

CONFIG = Path(__file__).parents[3] / "cliff.toml"
GIT = ("git", "-c", "user.name=t", "-c", "user.email=t@t", "-c", "commit.gpgsign=false")


def git_cliff(repo: Path, messages: list[str], *args: str) -> str:
    """Run git-cliff on a history that has these commits after v1.2.3."""

    def git(*command: str) -> None:
        subprocess.run([*GIT, *command], cwd=repo, check=True, capture_output=True)

    git("init")
    git("commit", "--allow-empty", "-m", "feat: start")
    git("tag", "v1.2.3")
    for message in messages:
        git("commit", "--allow-empty", "-m", message)
    program = Path(sys.executable).with_name("git-cliff")
    return subprocess.run(
        [program, "--config", CONFIG, *args],
        cwd=repo,
        check=True,
        capture_output=True,
        encoding="utf-8",
    ).stdout.strip()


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
        (["fix(a): do not write BREAKING CHANGE: into a title"], "v1.2.4"),
    ],
)
def test_release_rules_when_commits_follow_a_tag_then_their_types_pick_the_version(
    tmp_path: Path, messages: list[str], version: str
) -> None:
    assert git_cliff(tmp_path, messages, "--bumped-version") == version


def test_release_rules_when_notes_are_written_then_they_give_each_reason(
    tmp_path: Path,
) -> None:
    trailers = "Co-Authored-By: A <a@a>\nClaude-Session: https://x/y"
    notes = git_cliff(
        tmp_path,
        [
            f"fix(a): read `<b>` & c (#7)\n\nIt broke.\n\n- One\n- Two\n\nNote: more\n\n{trailers}",
            f"refactor(d)!: drop e (#8)\n\nUnused.\n\nBREAKING CHANGE: e is gone.\n\n{trailers}",
            "ci(f): hide this (#9)\n\nHidden.",
        ],
        "--bump",
        "--unreleased",
    )

    pull = "https://github.com/bitflight-devops/mcp-json-yaml-toml/pull"
    assert "compare/v1.2.3...v2.0.0" in notes
    assert f"#### a: read `<b>` & c ([#7]({pull}/7))" in notes
    assert "\n\nIt broke.\n\n- One\n- Two\n\nNote: more" in notes
    assert f"#### d: drop e ([#8]({pull}/8))" in notes
    assert "\n\nUnused.\n\nBREAKING CHANGE: e is gone." in notes
    assert notes.index("Breaking Changes") < notes.index("Bug Fixes")
    for left_out in ("Co-Authored-By", "Claude-Session", "hide this", "Hidden"):
        assert left_out not in notes
