"""A check that a test of links runs on every system."""

from __future__ import annotations

import sys
from typing import Any

import pytest

links_made: list[str] = []


def record_link(event: str, args: tuple[Any, ...]) -> None:
    """Note each link that Python makes. Python calls this for every audited event."""
    if event in {"os.link", "os.symlink"}:
        links_made.append(f"{event}({args[0]!r}, {args[1]!r})")


sys.addaudithook(record_link)


def require_marker(made: list[str], *, marked: bool) -> None:
    """Fail a test that made a link and runs only on Linux.

    Args:
        made: The links that the test made.
        marked: Whether the test has the marker e2e.
    """
    if made and not marked:
        pytest.fail(
            f"The test made a link with {made[0]}. Links differ between systems, and "
            "only tests with the marker run on macOS and Windows. Add "
            "@pytest.mark.e2e (AGENTS.md, Test Scope)."
        )
