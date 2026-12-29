"""Check the config files that a coding agent just changed, for a hook."""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import time
from collections import Counter
from pathlib import Path
from typing import TYPE_CHECKING

from fastmcp.exceptions import ToolError

from mcp_json_yaml_toml.backends.base import YQError
from mcp_json_yaml_toml.formats.base import (
    MultiDocumentYaml,
    detect_file_format,
    parse_content_for_validation,
)
from mcp_json_yaml_toml.schemas.models import UnusableSchemaError
from mcp_json_yaml_toml.services.schema_validation import find_errors, format_errors

if TYPE_CHECKING:
    from jsonschema.exceptions import ValidationError

    from mcp_json_yaml_toml.schemas import SchemaManager

__all__ = ["changed_files", "schema_errors"]

QUOTED = re.compile(r"""(["'])([^"'\n]+)\1""")
WORD = re.compile(r"[^\s'\"`=;|&<>(),]+")
CONFIG_PATH = re.compile(r".+\.(?:json|ya?ml|toml)\b")
LIST_INDEX = re.compile(r"\[\d+\]")

# Covers the time between the end of the command and this check
MTIME_MARGIN_SECONDS = 2.0

# For an agent that does not say how long a command ran
UNKNOWN_DURATION_MS = 120_000

GIT_SECONDS = 5

# A repository can hold a folder that Git takes for another repository, whose settings
# name a program to fetch missing objects with. These keep Git from running it.
GIT_ARGS = ("-c", "safe.bareRepository=explicit")
GIT_ENV = {"GIT_NO_LAZY_FETCH": "1", "GIT_ALLOW_PROTOCOL": "none"}


def config_paths(command: str) -> list[str]:
    """Find the names of config files in a shell command."""
    names = [quoted for _, quoted in QUOTED.findall(command)] + WORD.findall(command)
    found = [match[0] for name in names if (match := CONFIG_PATH.match(name))]
    return list(dict.fromkeys(found))


def changed_files(
    cwd: Path, file_path: str, command: str, duration_ms: float | None
) -> list[Path]:
    """Find the config files that a tool call changed.

    A file that a shell command changes without naming it is missed.

    Args:
        cwd: Folder that the tool ran in.
        file_path: File that an edit tool changed, or empty.
        command: Shell command, or empty.
        duration_ms: How long the tool ran, or None if it is not known.
    """
    if file_path:
        return [Path(file_path)] if CONFIG_PATH.fullmatch(file_path) else []
    if duration_ms is None:
        duration_ms = UNKNOWN_DURATION_MS
    started = time.time() - duration_ms / 1000 - MTIME_MARGIN_SECONDS
    changed = []
    for name in config_paths(command):
        try:
            path = cwd / Path(name).expanduser()
            if path.is_file() and path.stat().st_mtime >= started:
                changed.append(path)
        except (OSError, RuntimeError):  # Such as a name that is too long
            continue
    return changed


def committed_content(path: Path) -> str | None:
    """Read the last committed version of a file, or None if there is none."""
    git = shutil.which("git")
    if git is None:
        return None
    try:
        shown = subprocess.run(
            [git, *GIT_ARGS, "cat-file", "blob", f"HEAD:./{path.name}"],
            cwd=path.parent,
            env={**os.environ, **GIT_ENV},
            capture_output=True,
            check=True,
            timeout=GIT_SECONDS,
        )
        return shown.stdout.decode()
    except (OSError, subprocess.SubprocessError, UnicodeDecodeError):
        return None


def content_errors(
    path: Path, content: str, schema_path: Path
) -> list[list[ValidationError]]:
    """Find what breaks the schema in each document of a file's content."""
    try:
        data = parse_content_for_validation(content, detect_file_format(path))
        documents = data if isinstance(data, MultiDocumentYaml) else [data]
        return [
            [] if document is None else find_errors(document, schema_path)
            for document in documents
        ]
    except (ToolError, UnusableSchemaError, YQError):
        # Content that cannot be parsed can be right, such as JSON with comments or a
        # YAML template
        return []


def identity(error: ValidationError) -> tuple[str, str]:
    """Describe an error in a way that edits elsewhere in the file do not change."""
    message = error.message
    if isinstance(error.instance, (dict, list)):
        message = message.replace(repr(error.instance), "")
    return LIST_INDEX.sub("[]", error.json_path), message


def new_errors(
    documents: list[list[ValidationError]], old: list[list[ValidationError]]
) -> list[list[ValidationError]]:
    """Leave out the errors that the old version of a file had too."""
    known = Counter(identity(error) for errors in old for error in errors)
    found = []
    for errors in documents:
        new = []
        for error in errors:
            if known[identity(error)] > 0:
                known[identity(error)] -= 1
            else:
                new.append(error)
        found.append(new)
    return found


def schema_errors(path: Path, schema_manager: SchemaManager) -> str | None:
    """Describe how a changed file breaks its schema.

    Returns:
        None if the file is fine, cannot be checked, or already had the same errors in
        its last commit.
    """
    try:
        content = path.read_text(encoding="utf-8")
        schema_path = schema_manager.get_schema_path_for_file(path)
    except (OSError, UnicodeDecodeError, UnusableSchemaError):
        return None
    schema = schema_manager.get_schema_info_for_file(path)
    if schema_path is None or schema is None:
        return None
    documents = content_errors(path, content, schema_path)
    if any(documents) and (committed := committed_content(path)):
        documents = new_errors(documents, content_errors(path, committed, schema_path))
    if not any(documents):
        return None

    described = "; ".join(
        (f"document {index}: " if len(documents) > 1 else "") + format_errors(errors)
        for index, errors in enumerate(documents)
        if errors
    )
    guessed = (
        " The schema was chosen by the file's name, so it can be the wrong one."
        if schema.source in {"catalog", "ide"}
        else ""
    )
    return f"{path} breaks its schema ({schema.url}).{guessed} {described}"
