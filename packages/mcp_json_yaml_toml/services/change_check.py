"""Check the data files that a coding agent just changed, for a hook."""

from __future__ import annotations

import contextlib
import re
import time
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import TYPE_CHECKING

from mcp_json_yaml_toml.backends.core import CoreError, RefusedError, check
from mcp_json_yaml_toml.formats.base import file_to_read
from mcp_json_yaml_toml.services.file_check import ask, check_data_file
from mcp_json_yaml_toml.services.findings import Told, tell
from mcp_json_yaml_toml.services.git_reads import committed_content

if TYPE_CHECKING:
    from collections.abc import Mapping

    from mcp_json_yaml_toml.backends.core import FileReport
    from mcp_json_yaml_toml.schemas.manager import SchemaManager
    from mcp_json_yaml_toml.services.file_check import FileCheck

__all__ = ["changed_files", "check_change", "start_time"]

PATCHED = re.compile(
    r"""^[ \t]*(?:\*\*\* (?:Add File|Update File|Move to): |@@:open )[ \t]*"?(.+?)"?\s*$""",
    re.MULTILINE,
)
DATA_PATH = re.compile(r".+\.(?:json[cl]?|ndjson|ya?ml|toml)")

# Covers the time between the end of the edit and this check
MARGIN_SECONDS = 2.0

# For an agent that does not say how long an edit took
UNKNOWN_DURATION_MS = 120_000


def start_time(duration_ms: float | None) -> float:
    """Get the time when an edit that just ended began, or a bit earlier.

    Args:
        duration_ms: How long the edit took, or None if it is not known.
    """
    if duration_ms is None:
        duration_ms = UNKNOWN_DURATION_MS
    return time.time() - duration_ms / 1000 - MARGIN_SECONDS


def changed_files(cwd: Path, file_path: str, patch: str, started: float) -> list[Path]:
    """Find the data files that an edit tool changed.

    Args:
        cwd: Folder that the tool ran in.
        file_path: File that the tool changed, or empty.
        patch: Text of a patch, or empty. It can name files that it did not change, for
            example because it failed. An older plugin sends a shell command here, which
            names no file in this form.
        started: When the tool began.
    """
    if file_path:
        if not DATA_PATH.fullmatch(file_path):
            return []
        return [cwd / Path(file_path).expanduser()]
    changed = []
    for name in filter(DATA_PATH.fullmatch, PATCHED.findall(patch)):
        with contextlib.suppress(OSError, RuntimeError):  # Such as ~old.json
            path = cwd / Path(name).expanduser()
            if path.is_file() and path.stat().st_mtime >= started:
                changed.append(path)
    return list(dict.fromkeys(changed))


def check_change(
    path: Path,
    schema_manager: SchemaManager,
    started: float,
    known: Mapping[str, int],
    deadline: float,
    git_deadline: float,
) -> Told:
    """Find what an edit broke in a file.

    Args:
        path: The file.
        schema_manager: Finds its schema.
        started: When the edit began.
        known: What was odd about the file at its last check, and how often.
        deadline: When the check ends, on the clock of ``time.monotonic``.
        git_deadline: When the search for its schema in Git repositories ends.
    """
    try:
        checked = check_data_file(
            path, schema_manager, deadline=deadline, git_deadline=git_deadline
        )
    except RefusedError:  # Such as a folder, or a file that is gone by now
        return Told()
    except (CoreError, OSError) as e:
        # The same reason can name another folder each time
        return Told(
            f"{path}: could not be checked: {e}", print=hash(type(e)), odd=known
        )
    was_emptied, not_compared = False, ""
    try:
        was_emptied = compare_with_commit(checked, started, deadline)
    except (CoreError, OSError) as e:
        not_compared = (
            "\n  It is not known what of this is new, because the file could not be "
            f"compared with the last commit: {e}"
        )
    told = tell(checked, known, was_emptied=was_emptied)
    report = told.report
    if not_compared and not report and checked.report and checked.report.empty:
        report = f"{path}: The file is empty."
    return replace(told, report=report and report + not_compared)


def compare_with_commit(checked: FileCheck, started: float, deadline: float) -> bool:
    """Leave out of the sentences what the last commit from before an edit had too.

    Returns:
        Whether the file is empty, and had content in that commit.

    Raises:
        CoreError: If the program gives no answer.
        OSError: If there is no place for the version in the commit.
    """
    report = checked.report
    if not report or checked.timed_out or not can_be_old(report):
        return False
    content = committed_content(checked.path, started)
    if content is None:
        return False
    # Nobody else can look into this folder. The program knows the format by the name
    with TemporaryDirectory() as folder:
        older = Path(folder) / file_to_read(checked.path).name
        older.touch(0o600)
        older.write_bytes(content)
        checked.report = ask(checked, deadline, older)
        return (
            report.empty and not check(older, seconds=deadline - time.monotonic()).empty
        )


def can_be_old(report: FileReport) -> bool:
    """Tell whether a report has something that the last commit could have too."""
    return bool(
        report.empty
        or report.broken
        or report.faults
        or report.comment
        or report.comma
        or report.notes
    )
