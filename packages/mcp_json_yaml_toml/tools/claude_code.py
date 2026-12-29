"""The tool that the Claude Code plugin's hook calls after each edit."""

from __future__ import annotations

from pathlib import Path

from fastmcp.tools import tool

from mcp_json_yaml_toml.json_utils import dump_json
from mcp_json_yaml_toml.runtime import schema_manager
from mcp_json_yaml_toml.services.change_check import changed_files, schema_errors

__all__ = ["check_changed_files"]


# Claude Code cuts longer text to a short preview
MAX_REPORT_CHARS = 9000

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
    files = changed_files(
        Path(cwd), file_path, command, float(duration_ms) if duration_ms else None
    )
    found = []
    for path in files:
        report = schema_errors(path, schema_manager)
        if report and report != last_reports.get(path):
            found.append(report)
        last_reports[path] = report
    if not found:
        return "{}"
    return dump_json({
        "hookSpecificOutput": {
            "hookEventName": event,
            "additionalContext": "\n".join(found)[:MAX_REPORT_CHARS],
        }
    })
