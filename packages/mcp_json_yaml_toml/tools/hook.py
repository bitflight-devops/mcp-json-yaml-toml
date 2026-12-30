"""The tool that the plugin's hook calls after each edit."""

from __future__ import annotations

import time
from pathlib import Path

from fastmcp.tools import tool

from mcp_json_yaml_toml.json_utils import dump_json
from mcp_json_yaml_toml.runtime import schema_manager
from mcp_json_yaml_toml.services.change_check import (
    changed_files,
    check_file,
    start_time,
)

__all__ = ["check_changed_files"]


# Claude Code cuts text over 10,000 characters to a short preview
MAX_REPORT_CHARS = 9000
MAX_FILE_CHARS = 3000
MAX_NAMES_CHARS = 500

# The hook of Pi and OMP waits 12 seconds, and one large file can take half of them
CHECK_SECONDS = 6

# What was last reported for each file. Saying it again would not help.
last_reports: dict[Path, str] = {}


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
        report = "\n".join(check_file(path, schema_manager, started))
        if report and report != last_reports.get(path):
            text = shorten(report, MAX_FILE_CHARS)
            if sum(map(len, found)) + len(text) > MAX_REPORT_CHARS:
                # Not remembered, so that the next check of the file reports it
                unread.append(path.name)
                continue
            found.append(text)
        last_reports[path] = report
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


def shorten(text: str, limit: int) -> str:
    """Cut text to a length, and say so."""
    return text if len(text) <= limit else f"{text[:limit]}... (cut)"
