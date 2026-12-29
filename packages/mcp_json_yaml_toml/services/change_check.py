"""Check the config files that a coding agent just changed, for a hook."""

from __future__ import annotations

import re
import shutil
import subprocess
import time
from pathlib import Path
from typing import TYPE_CHECKING

from fastmcp.exceptions import ToolError

from mcp_json_yaml_toml.formats.base import detect_file_format
from mcp_json_yaml_toml.services.mutation_operations import check_against_schema

if TYPE_CHECKING:
    from mcp_json_yaml_toml.schemas import SchemaManager

__all__ = ["changed_files", "schema_errors"]

CONFIG_PATH = re.compile(r"[^\s'\"`=;|&<>(),]+\.(?:json|ya?ml|toml)\b")

# Covers the time between the end of the command and this check
MTIME_MARGIN_SECONDS = 2.0

GIT_SECONDS = 5

FAILED = "Schema validation failed: "

# An error can quote a large part of the file
MAX_MESSAGE_CHARS = 4000


def changed_files(
    cwd: Path, file_path: str, command: str, duration_ms: float
) -> list[Path]:
    """Find the config files that a tool call changed.

    A file that a shell command changes without naming it is missed.

    Args:
        cwd: Folder that the tool ran in.
        file_path: File that an edit tool changed, or empty.
        command: Shell command, or empty.
        duration_ms: How long the tool ran.
    """
    if file_path:
        return [Path(file_path)] if CONFIG_PATH.search(file_path) else []
    started = time.time() - duration_ms / 1000 - MTIME_MARGIN_SECONDS
    named = dict.fromkeys(cwd / name for name in CONFIG_PATH.findall(command))
    return [p for p in named if p.is_file() and p.stat().st_mtime >= started]


def committed_content(path: Path) -> str | None:
    """Read the last committed version of a file, or None if there is none."""
    git = shutil.which("git")
    if git is None:
        return None
    try:
        shown = subprocess.run(
            [git, "cat-file", "blob", f"HEAD:./{path.name}"],
            cwd=path.parent,
            capture_output=True,
            check=True,
            timeout=GIT_SECONDS,
        )
        return shown.stdout.decode()
    except (OSError, subprocess.SubprocessError, UnicodeDecodeError):
        return None


def content_errors(path: Path, content: str, schema_manager: SchemaManager) -> str:
    """List what in the content breaks the file's schema. Empty if nothing does."""
    try:
        check_against_schema(
            path, content, detect_file_format(path), None, schema_manager
        )
    except ToolError as e:
        # Content that cannot be parsed has another message. It can be right, such as
        # JSON with comments or a YAML template.
        message = str(e)
        if message.startswith(FAILED):
            return message.replace(FAILED, "")[:MAX_MESSAGE_CHARS]
    return ""


def schema_errors(path: Path, schema_manager: SchemaManager) -> str | None:
    """Describe how a changed file breaks its schema.

    Returns:
        None if the file is fine, cannot be checked, or already had the same errors in
        its last commit.
    """
    try:
        content = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return None
    errors = content_errors(path, content, schema_manager)
    schema = schema_manager.get_schema_info_for_file(path)
    if not errors or schema is None:
        return None
    committed = committed_content(path)
    if committed and content_errors(path, committed, schema_manager) == errors:
        return None
    guessed = (
        " The schema was chosen by the file's name, so it can be the wrong one."
        if schema.source in {"catalog", "ide"}
        else ""
    )
    return f"{path} breaks its schema ({schema.url}). {errors}.{guessed}"
