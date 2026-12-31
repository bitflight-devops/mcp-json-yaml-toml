"""The tool that the plugin's hook calls after each edit."""

from __future__ import annotations

import os
import time
from pathlib import Path
from typing import TYPE_CHECKING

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
from mcp_json_yaml_toml.services.git_reads import EDIT_CHECK_ATTRIBUTE, read_attribute

if TYPE_CHECKING:
    from mcp_json_yaml_toml.services.findings import Finding

__all__ = ["check_changed_files"]


# Claude Code cuts text over 10,000 characters to a short preview
MAX_REPORT_CHARS = 9000
MAX_FILE_CHARS = 3000
MAX_NAMES_CHARS = 500

# The hook of Pi and OMP waits 12 seconds, and one large file can take half of them
CHECK_SECONDS = 6


# When each file was edited and a hash of what was wrong with it, from its last check,
# unless that report was left out. Only a hash, because every line can have a fault.
last_checks: dict[Path, tuple[int, int]] = {}

# What the agent was told about each source that many files need, such as a schema on the
# web, until the source works again
told: set[tuple[str, str]] = set()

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
    deadline = time.monotonic() + CHECK_SECONDS
    started = start_time(float(duration_ms) if duration_ms else None)
    found: list[str] = []
    unread = []
    for path in changed_files(Path(cwd), file_path, command, started):
        if time.monotonic() > deadline:
            unread.append(path.name)
            continue
        real_path = os.path.realpath(path)
        if read_attribute(Path(real_path), EDIT_CHECK_ATTRIBUTE) == "unset":
            continue
        known = settled.get(real_path, OutsideJson())
        checked = check_file(path, schema_manager, started, known)
        told.difference_update([said for said in told if said[0] in checked.usable])
        last = last_checks.get(path)
        new = new_findings(checked, last)
        # A command can name a file that it only reads
        is_edited = last is not None and checked.edited != last[0]
        report = full_report(new) or (reminder(checked.findings) if is_edited else "")
        # The note is said only once, so it is never cut
        report = shorten(report, MAX_FILE_CHARS)
        text = "\n".join(filter(None, (report, checked.note)))
        if text:
            if sum(map(len, found)) + len(text) > MAX_REPORT_CHARS:
                # Not remembered, so that the next check of the file reports it
                unread.append(path.name)
                continue
            found.append(text)
        last_checks[path] = (checked.edited, hash(checked.findings))
        settled[real_path] = checked.settled
        told.update(
            (finding.source, finding.state) for finding in new if finding.source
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


def new_findings(checked: CheckedFile, last: tuple[int, int] | None) -> list[Finding]:
    """Find what to tell in full: what neither this file nor its sources had before."""
    if last is not None and hash(checked.findings) == last[1]:
        return []
    return [
        finding
        for finding in checked.findings
        if (finding.source, finding.state) not in told
    ]


def shorten(text: str, limit: int) -> str:
    """Cut text to a length, and say so."""
    return text if len(text) <= limit else f"{text[:limit]}... (cut)"
