"""The tool that the plugin's hook calls after each edit."""

from __future__ import annotations

import os
import time
from pathlib import Path

from fastmcp.tools import tool

from mcp_json_yaml_toml.json_text import OutsideJson
from mcp_json_yaml_toml.json_utils import dump_json
from mcp_json_yaml_toml.runtime import schema_manager
from mcp_json_yaml_toml.schemas.git_files import QUICK_FETCH_SECONDS
from mcp_json_yaml_toml.services.change_check import (
    changed_files,
    check_file,
    start_time,
)
from mcp_json_yaml_toml.services.findings import CheckedFile, full_report, reminder
from mcp_json_yaml_toml.services.git_reads import EDIT_CHECK_ATTRIBUTE, read_attribute

__all__ = ["check_changed_files"]


# Claude Code cuts text over 10,000 characters to a short preview
MAX_REPORT_CHARS = 9000
MAX_FILE_CHARS = 3000
MAX_NAMES_CHARS = 500

# The hook of Pi and OMP waits 25 seconds. Git and a download can take 18 of them, and one
# large file the rest
CHECK_SECONDS = 6


# When each file was edited and a hash of what was wrong with it, from its last check,
# unless that report was left out. Only a hash, because every line can have a fault.
last_checks: dict[Path, tuple[int, int]] = {}

# The comments and trailing commas that the next check of a file need not name, by its
# path without links
settled: dict[str, OutsideJson] = {}


@tool(annotations={"readOnlyHint": True, "title": "Check changed files"})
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
        if time.monotonic() > called + CHECK_SECONDS:
            unread.append(path.name)
            continue
        real_path = os.path.realpath(path)
        if read_attribute(Path(real_path), EDIT_CHECK_ATTRIBUTE) == "unset":
            continue
        known = settled.get(real_path, OutsideJson())
        checked = check_file(
            path, schema_manager, started, known, called + QUICK_FETCH_SECONDS
        )
        # The note is said only once, so it is never cut
        report = shorten(news(checked, last_checks.get(path)), MAX_FILE_CHARS)
        text = "\n".join(filter(None, (report, checked.note)))
        if text:
            if sum(map(len, found)) + len(text) > MAX_REPORT_CHARS:
                # Not remembered, so that the next check of the file reports it
                unread.append(path.name)
                continue
            found.append(text)
        last_checks[path] = (checked.edited, hash(checked.findings))
        settled[real_path] = checked.settled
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


def news(checked: CheckedFile, last: tuple[int, int] | None) -> str:
    """Say what is wrong with a file, or only remind of it if that was said before."""
    if last is None:
        return full_report(checked.findings)
    edited, findings = last
    if hash(checked.findings) != findings:
        return full_report(checked.findings)
    # An edit that failed leaves the file as it was
    return "" if checked.edited == edited else reminder(checked.findings)


def shorten(text: str, limit: int) -> str:
    """Cut text to a length, and say so."""
    return text if len(text) <= limit else f"{text[:limit]}... (cut)"
