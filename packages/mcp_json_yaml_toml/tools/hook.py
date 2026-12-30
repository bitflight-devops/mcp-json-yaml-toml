"""The tool that the plugin's hook calls after each edit."""

from __future__ import annotations

import os
import time
from dataclasses import dataclass
from pathlib import Path

from fastmcp.tools import tool

from mcp_json_yaml_toml.json_text import OutsideJson
from mcp_json_yaml_toml.json_utils import dump_json
from mcp_json_yaml_toml.runtime import schema_manager
from mcp_json_yaml_toml.services.change_check import (
    changed_files,
    check_file,
    start_time,
)
from mcp_json_yaml_toml.services.findings import CheckedFile, full_report, reminder

__all__ = ["check_changed_files"]


# Claude Code cuts text over 10,000 characters to a short preview
MAX_REPORT_CHARS = 9000
MAX_FILE_CHARS = 3000
MAX_NAMES_CHARS = 500

# The hook of Pi and OMP waits 12 seconds, and one large file can take half of them
CHECK_SECONDS = 6


@dataclass(frozen=True, slots=True)
class LastCheck:
    """What the next check of a file has to know about the one before.

    Attributes:
        edited: When the file was last written, in nanoseconds.
        findings: A hash of what was wrong. Only that, as every line can have a fault.
        settled: The comments and trailing commas that the next check need not name.
    """

    edited: int
    findings: int
    settled: OutsideJson


# The last check of each file, by its path without links, unless its report was left out
last_checks: dict[str, LastCheck] = {}


@tool(annotations={"readOnlyHint": True, "title": "Check changed files"})
def check_changed_files(
    cwd: str,
    file_path: str = "",
    command: str = "",
    duration_ms: str | float = "",
    event: str = "PostToolUse",
) -> str:
    """Called by a hook after each edit. There is no need to call it yourself."""
    deadline = time.monotonic() + CHECK_SECONDS
    started = start_time(float(duration_ms) if duration_ms else None)
    found: list[str] = []
    unread = []
    for path in changed_files(Path(cwd), file_path, command, started):
        if time.monotonic() > deadline:
            unread.append(path.name)
            continue
        real_path = os.path.realpath(path)
        last = last_checks.get(real_path)
        settled = last.settled if last else OutsideJson()
        checked = check_file(path, schema_manager, started, settled)
        # The note is said only once, so it is never cut
        report = shorten(news(checked, last), MAX_FILE_CHARS)
        text = "\n".join(filter(None, (report, checked.note)))
        if text:
            if sum(map(len, found)) + len(text) > MAX_REPORT_CHARS:
                # Not remembered, so that the next check of the file reports it
                unread.append(path.name)
                continue
            found.append(text)
        last_checks[real_path] = LastCheck(
            checked.edited, hash(checked.findings), checked.settled
        )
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


def news(checked: CheckedFile, last: LastCheck | None) -> str:
    """Say what is wrong with a file, or only remind of it if that was said before."""
    if last is None or hash(checked.findings) != last.findings:
        return full_report(checked.findings)
    # A command can name a file that it only reads
    return "" if checked.edited == last.edited else reminder(checked.findings)


def shorten(text: str, limit: int) -> str:
    """Cut text to a length, and say so."""
    return text if len(text) <= limit else f"{text[:limit]}... (cut)"
