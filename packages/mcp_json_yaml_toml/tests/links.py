"""A check that a test of links runs on every system."""

from __future__ import annotations

import os
import sys
from pathlib import Path
from typing import Any

import pytest

links_made: list[Path] = []


def record_link(event: str, args: tuple[Any, ...]) -> None:
    """Note each link that Python makes. Python calls this for every audited event."""
    if event in {"os.link", "os.symlink"}:
        links_made.append(Path(os.fsdecode(args[1])))


sys.addaudithook(record_link)


def require_marker(made: list[Path], *, marked: bool) -> None:
    """Fail a test that made a link and runs only on Linux.

    Args:
        made: The links that the test made.
        marked: Whether the test has the marker e2e.
    """
    if made and not marked:
        pytest.fail(
            f"The test made the link {made[0]}. Links differ between systems, and "
            "only tests with the marker run on macOS and Windows. Add "
            "@pytest.mark.e2e (AGENTS.md, Test Scope)."
        )
