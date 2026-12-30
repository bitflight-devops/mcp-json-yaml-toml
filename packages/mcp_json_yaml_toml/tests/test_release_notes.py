"""Tests for the script that adds the reasons to the release notes."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest

SCRIPT = Path(__file__).parents[3] / ".github/scripts/release_notes.py"
LIST = "### Bug Fixes\n\n* **a:** b ([#7](https://x/issues/7)) ([1a2](https://x/1a2))\n"
FAKE_GH = """#!{python}
import json, sys
number = sys.argv[2].removeprefix("repos/o/r/pulls/")
bodies = json.loads({bodies!r})
print(json.dumps({{"number": number, "title": "fix(a): b", "html_url": "https://x/pull/7",
                  "body": bodies[number]}}))
"""


def add_reasons(tmp_path: Path, notes: str, bodies: str) -> tuple[str, int]:
    """Run the script with a stand-in for gh, and get the notes and the exit code."""
    gh = tmp_path / "gh"
    gh.write_text(FAKE_GH.format(python=sys.executable, bodies=bodies), "utf-8")
    gh.chmod(0o755)
    file = tmp_path / "notes.md"
    file.write_text(notes, "utf-8")
    env = {
        **os.environ,
        "PATH": f"{tmp_path}{os.pathsep}{os.environ['PATH']}",
        "GITHUB_REPOSITORY": "o/r",
    }
    done = subprocess.run(
        [sys.executable, str(SCRIPT), str(file)], env=env, check=False
    )
    return file.read_text("utf-8"), done.returncode


@pytest.mark.skipif(sys.platform == "win32", reason="the stand-in for gh is a script")
@pytest.mark.parametrize(
    ("bodies", "added"),
    [
        (
            r'{"7": "## Why\r\n\r\nIt broke.\r\n\r\n- `$(x)`\r\n\r\n## What changed\r\n\r\nMore."}',
            "\n## Why\n\n### fix(a): b ([#7](https://x/pull/7))\n\nIt broke.\n\n- `$(x)`\n",
        ),
        (r'{"7": "## Why\n\nIt is last."}', None),
        (r'{"7": "## What changed\n\nMore."}', ""),
        (r'{"7": null}', ""),
        (r'{"7": "## Why\n\n## What changed"}', ""),
    ],
    ids=["section", "last-section", "no-section", "no-body", "empty-section"],
)
def test_release_notes_when_a_pull_request_is_listed_then_only_its_why_is_added(
    tmp_path: Path, bodies: str, added: str | None
) -> None:
    text, code = add_reasons(tmp_path, LIST, bodies)

    assert code == 0
    if added is None:
        assert text.endswith("\n\nIt is last.\n")
    else:
        assert text == LIST + added


@pytest.mark.skipif(sys.platform == "win32", reason="the stand-in for gh is a script")
@pytest.mark.parametrize(
    "bodies",
    ["{}", '{"7": "## Why\\n\\n' + "x" * 200_000 + '"}'],
    ids=["error", "long"],
)
def test_release_notes_when_the_reasons_cannot_be_used_then_the_list_is_left(
    tmp_path: Path, bodies: str
) -> None:
    assert add_reasons(tmp_path, LIST, bodies)[0] == LIST
