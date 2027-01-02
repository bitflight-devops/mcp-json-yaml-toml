"""The tool that the plugin's hook calls after each edit."""

from __future__ import annotations

import os
import time
from pathlib import Path
from typing import TYPE_CHECKING

from mcp_json_yaml_toml.json_utils import dump_json
from mcp_json_yaml_toml.runtime import schema_manager
from mcp_json_yaml_toml.schemas.git_files import QUICK_FETCH_SECONDS
from mcp_json_yaml_toml.services.change_check import (
    changed_files,
    check_change,
    start_time,
)
from mcp_json_yaml_toml.services.findings import shorten
from mcp_json_yaml_toml.services.git_reads import EDIT_CHECK_ATTRIBUTE, read_attribute
from mcp_json_yaml_toml.tools.registration import agent_tool

if TYPE_CHECKING:
    from collections.abc import Mapping

    from mcp_json_yaml_toml.services.findings import Told

__all__ = ["check_changed_files"]


# Claude Code cuts text over 10,000 characters to a short preview
MAX_REPORT_CHARS = 9000
MAX_NAMES_CHARS = 500

# No other file is begun after this time
START_SECONDS = 6

# The hook of Codex, Pi, and OMP waits 25 seconds for its check
CHECK_SECONDS = 22


# When each file was edited, and all that was wrong with it, as a number, from its last
# check. None if that check said nothing. One whose report was left out does not count
last_checks: dict[Path, tuple[int, int | None]] = {}

# What was odd about each file at its last check, and how often, by its path without links
odd_before: dict[str, Mapping[str, int]] = {}


@agent_tool(annotations={"readOnlyHint": True, "title": "Check changed files"})
def check_changed_files(
    cwd: str,
    file_path: str = "",
    command: str = "",
    duration_ms: str | float = "",
    event: str = "PostToolUse",
) -> str:
    """Called by a hook after each edit. There is no need to call it yourself."""
    called = time.monotonic()
    started = start_time(float(duration_ms) if duration_ms else None)
    found: list[str] = []
    unread = []
    for path in changed_files(Path(cwd), file_path, command, started):
        if time.monotonic() > called + START_SECONDS:
            unread.append(path.name)
            continue
        real_path = os.path.realpath(path)
        if read_attribute(Path(real_path), EDIT_CHECK_ATTRIBUTE) == "unset":
            continue
        try:
            edited = path.stat().st_mtime_ns
        except OSError:
            continue
        told = check_change(
            path,
            schema_manager,
            started,
            odd_before.get(real_path, {}),
            called + CHECK_SECONDS,
            called + QUICK_FETCH_SECONDS,
        )
        news = what_is_new(told, edited, last_checks.get(path))
        text = "\n".join(filter(None, (news, told.notes)))
        if text:
            if sum(map(len, found)) + len(text) > MAX_REPORT_CHARS:
                # Not remembered, so that the next check of the file reports it
                unread.append(path.name)
                continue
            found.append(text)
        last_checks[path] = (edited, told.fingerprint if told.report else None)
        odd_before[real_path] = told.odd
    if unread:
        names = shorten(", ".join(unread), MAX_NAMES_CHARS)
        more = " more" if found else ""
        many = "files need" if len(unread) > 1 else "file needs"
        found.append(f"{len(unread)}{more} {many} a look: {names}")
    if not found:
        return "{}"
    return dump_json({
        "hookSpecificOutput": {
            "hookEventName": event,
            "additionalContext": "\n".join(found),
        }
    })


def what_is_new(told: Told, edited: int, last: tuple[int, int | None] | None) -> str:
    """Say what is wrong with a file, or only remind of it if that was said before."""
    if last is None or last[1] != told.fingerprint:
        return told.report
    # An edit that failed leaves the file as it was
    return "" if edited == last[0] else told.reminder
