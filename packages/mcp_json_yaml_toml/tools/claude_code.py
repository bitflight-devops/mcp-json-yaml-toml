"""The tool that the Claude Code plugin's hook calls after each edit."""

from __future__ import annotations

from pathlib import Path

from fastmcp.tools import tool

from mcp_json_yaml_toml.json_utils import dump_json
from mcp_json_yaml_toml.runtime import schema_manager
from mcp_json_yaml_toml.services.change_check import changed_files, schema_errors

__all__ = ["check_changed_files"]


@tool(annotations={"readOnlyHint": True, "title": "Check changed files"})
def check_changed_files(
    cwd: str, file_path: str = "", command: str = "", duration_ms: float = 0
) -> str:
    """Called by a hook after each edit. There is no need to call it yourself."""
    files = changed_files(Path(cwd), file_path, command, duration_ms)
    found = [errors for f in files if (errors := schema_errors(f, schema_manager))]
    if not found:
        return "{}"
    return dump_json({
        "hookSpecificOutput": {
            "hookEventName": "PostToolUse",
            "additionalContext": "\n".join(found),
        }
    })
