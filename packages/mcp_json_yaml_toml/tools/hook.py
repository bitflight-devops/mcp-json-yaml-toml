"""The tool that the plugin's hook calls after each edit."""

from __future__ import annotations

from pathlib import Path

from fastmcp.tools import tool

from mcp_json_yaml_toml.json_utils import dump_json
from mcp_json_yaml_toml.runtime import schema_manager
from mcp_json_yaml_toml.services.change_check import (
    changed_files,
    schema_errors,
    start_time,
)

__all__ = ["check_changed_files"]


# Claude Code cuts text over 10,000 characters to a short preview
MAX_REPORT_CHARS = 9000
MAX_FILE_CHARS = 3000
MAX_NAMES_CHARS = 500

# What was last reported for each file. Saying it again would not help.
last_reports: dict[Path, str | None] = {}


@tool(annotations={"readOnlyHint": True, "title": "Check changed files"})
def check_changed_files(
    cwd: str,
    file_path: str = "",
    command: str = "",
    duration_ms: str | float = "",
    event: str = "PostToolUse",
) -> str:
    """Called by a hook after each edit. There is no need to call it yourself."""
    started = start_time(float(duration_ms) if duration_ms else None)
    found: list[str] = []
    unread = []
    for path in changed_files(Path(cwd), file_path, command, started):
        report = schema_errors(path, schema_manager, started)
        if report and report != last_reports.get(path):
            text = shorten(report, MAX_FILE_CHARS)
            if sum(map(len, found)) + len(text) > MAX_REPORT_CHARS:
                # Not remembered, so that the next check of the file reports it
                unread.append(path.name)
                continue
            found.append(text)
        last_reports[path] = report
    if not found:
        return "{}"
    if unread:
        names = shorten(", ".join(unread), MAX_NAMES_CHARS)
        found.append(f"{len(unread)} more files break their schema: {names}")
    return dump_json({
        "hookSpecificOutput": {
            "hookEventName": event,
            "additionalContext": "\n".join(found),
        }
    })


def shorten(text: str, limit: int) -> str:
    """Cut text to a length, and say so."""
    return text if len(text) <= limit else f"{text[:limit]}... (cut)"
