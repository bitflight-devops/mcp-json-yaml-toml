"""Check the config files that a coding agent just changed, for a hook."""

from __future__ import annotations

import contextlib
import itertools
import os
import re
import shutil
import subprocess
import time
from collections import Counter
from pathlib import Path
from typing import TYPE_CHECKING, Any

from fastmcp.exceptions import ToolError

from mcp_json_yaml_toml.backends.base import FormatType, YQBinaryNotFoundError, YQError
from mcp_json_yaml_toml.formats.base import (
    MultiDocumentYaml,
    detect_file_format,
    parse_content_for_validation,
)
from mcp_json_yaml_toml.formats.json_lines import parse_json_lines
from mcp_json_yaml_toml.schemas.loading import schema_url_in
from mcp_json_yaml_toml.schemas.manager import is_url
from mcp_json_yaml_toml.schemas.models import UnusableSchemaError
from mcp_json_yaml_toml.services.schema_validation import (
    LIST_INDEX,
    find_errors_with,
    find_line_errors,
    format_errors,
    guess_note,
    read_validator,
    several_schemas_message,
)

if TYPE_CHECKING:
    from jsonschema.exceptions import ValidationError
    from jsonschema.protocols import Validator

    from mcp_json_yaml_toml.schemas import SchemaInfo, SchemaManager

__all__ = ["changed_files", "schema_errors", "start_time"]

QUOTED = re.compile(r"""(["'])([^"'\n]+)\1""")
PATCHED = re.compile(
    r"^(?:\*\*\* (?:Add File|Update File|Move to): |@@:open )(.+)$", re.MULTILINE
)
# The arguments of cd, which decide what the names after it mean
FOLDER = re.compile(r"""(?:^|[\s;&|(])cd\s+(?:"([^"\n]+)"|'([^'\n]+)'|([^\s;&|)]+))""")
WORD = re.compile(r"[^\s'\"`=;|&<>(),]+")
CONFIG_PATH = re.compile(r".+\.(?:json[cl]?|ndjson|ya?ml|toml)\b")

# A hook has to answer in seconds, and a slow schema takes a second for 1,000 lines
MAX_JSON_LINES_BYTES = 1_000_000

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
    """Find the names of config files in a shell command or a patch."""
    names = [
        *(quoted for _, quoted in QUOTED.findall(command)),
        *PATCHED.findall(command),
        *WORD.findall(command),
    ]
    found = [match[0] for name in names if (match := CONFIG_PATH.match(name))]
    return list(dict.fromkeys(found))


def start_time(duration_ms: float | None) -> float:
    """Get the time when a tool call that just ended began, or a bit earlier.

    Args:
        duration_ms: How long the tool ran, or None if it is not known.
    """
    if duration_ms is None:
        duration_ms = UNKNOWN_DURATION_MS
    return time.time() - duration_ms / 1000 - MTIME_MARGIN_SECONDS


def command_folders(cwd: Path, command: str) -> list[Path]:
    """Get the folders that a shell command runs in, as far as ``cd`` names them."""
    folders = [cwd]
    for names in FOLDER.findall(command):
        with contextlib.suppress(RuntimeError):  # No home folder
            folder = folders[-1] / Path("".join(names)).expanduser()
            folders.append(Path(os.path.normpath(folder)))
    return folders


def changed_files(
    cwd: Path, file_path: str, command: str, started: float
) -> list[Path]:
    """Find the config files that a tool call changed.

    A file that a shell command changes without naming it is missed.

    Args:
        cwd: Folder that the tool ran in.
        file_path: File that an edit tool changed, or empty.
        command: Shell command or patch, or empty.
        started: When the tool began.
    """
    if file_path:
        if not CONFIG_PATH.fullmatch(file_path):
            return []
        return [cwd / Path(file_path).expanduser()]
    changed = []
    folders = command_folders(cwd, command)
    for name, folder in itertools.product(config_paths(command), folders):
        try:
            path = folder / Path(name).expanduser()
            if (
                path not in changed
                and path.is_file()
                and path.stat().st_mtime >= started
            ):
                changed.append(path)
        except (OSError, RuntimeError):  # Such as a name that is too long
            continue
    return changed


def run_git(folder: Path, *args: str) -> str:
    """Run a Git command that only reads, and return what it prints.

    Raises:
        OSError: If there is no Git.
        subprocess.SubprocessError: If Git fails or takes too long.
        UnicodeDecodeError: If the output is not UTF-8.
    """
    git = shutil.which("git")
    if git is None:
        raise FileNotFoundError("git")
    return subprocess.run(
        [git, *GIT_ARGS, *args],
        cwd=folder,
        env={**os.environ, **GIT_ENV},
        capture_output=True,
        check=True,
        timeout=GIT_SECONDS,
    ).stdout.decode()


def committed_content(path: Path, before: float) -> str | None:
    """Read the version of a file in the last commit from before a time.

    A command can change a file and commit it, so the last commit can be too new.

    Returns:
        None if there is no such version, or if Git cannot read it.
    """
    try:
        commit = run_git(
            path.parent, "rev-list", "-1", f"--min-age={int(before)}", "HEAD"
        ).strip()
        # Without a commit, Git would read the file that is staged
        if not commit:
            return None
        return run_git(path.parent, "cat-file", "blob", f"{commit}:./{path.name}")
    except (OSError, subprocess.SubprocessError, UnicodeDecodeError):
        return None


def document_errors(
    document: Any, schema: tuple[Validator, Path]
) -> list[ValidationError]:
    """Find what breaks the schema in a document. Nothing if it cannot be checked."""
    try:
        validator, schema_path = schema
        if document is None:
            return []
        return find_errors_with(validator, document, schema_path)
    except UnusableSchemaError:
        return []


def line_errors(
    content: bytes, schema: tuple[Validator, Path]
) -> list[list[ValidationError]]:
    """Find what breaks the schema in each line of a JSON Lines file, if it is small.

    A line that is not JSON has no errors, so that the position is the line's number.
    """
    if len(content) > MAX_JSON_LINES_BYTES:
        return []
    found: list[list[ValidationError]] = [[] for _ in content.split(b"\n")]
    with contextlib.suppress(UnusableSchemaError):
        records = parse_json_lines(content).records
        for line, errors in find_line_errors(records, *schema):
            found[line - 1] = errors
    return found


def content_errors(
    path: Path, content: str, schema: tuple[Validator, Path]
) -> list[list[ValidationError]]:
    """Find what breaks the schema in each document or JSON line of a file's content."""
    try:
        if detect_file_format(path) == FormatType.JSONL:
            return line_errors(content.encode(), schema)
        data = parse_content_for_validation(content, detect_file_format(path))
        documents = data if isinstance(data, MultiDocumentYaml) else [data]
        return [document_errors(document, schema) for document in documents]
    except (ToolError, YQError):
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


def open_schema(
    schema: SchemaInfo, schema_manager: SchemaManager
) -> tuple[Validator, Path] | None:
    """Load a file's schema, or return None if it may only be unavailable now.

    A download can fail because of the network, and a guess can be wrong. A schema
    on this machine that somebody chose is certain.

    Raises:
        UnusableSchemaError: If the schema is certain, but missing or broken.
    """
    local = schema.url.startswith("file://") or not is_url(schema.url)
    try:
        schema_path = schema_manager.get_schema_path(schema)
        return read_validator(schema_path), schema_path
    except (OSError, YQBinaryNotFoundError):
        return None
    except UnusableSchemaError:
        if local and not schema.guessed:
            raise
        return None


def schema_errors(
    path: Path, schema_manager: SchemaManager, started: float
) -> str | None:
    """Describe how a changed file breaks its schema.

    Args:
        path: The file.
        schema_manager: Finds its schema.
        started: When the change began.

    Returns:
        None if the file is fine, cannot be checked, or already had the same errors
        in the last commit before the change. If several schemas fit equally, the text
        lists them. If the project's map or a chosen schema file is missing or broken,
        it says so.
    """
    try:
        content = path.read_text(encoding="utf-8")
        schemas = schema_manager.find_schemas(path)
    except (OSError, UnicodeDecodeError):
        return None
    if not schemas:
        return None
    if len(schemas) > 1:
        return f"{path} was not checked. {several_schemas_message(schemas)}"
    [schema] = schemas
    try:
        opened = open_schema(schema, schema_manager)
    except UnusableSchemaError as e:
        return (
            f"{path} was not checked. Its schema could not be used: "
            f"{schema.name} ({schema.url}): {e}"
        )
    errors = opened and describe_new_errors(path, content, opened, started)
    if not errors:
        return None
    return f"{path} breaks its schema ({schema.url}).{guess_note(schema)} {errors}"


def describe_new_errors(
    path: Path, content: str, schema: tuple[Validator, Path], started: float
) -> str:
    """Describe the errors that a change brought into a file. Empty if there are none."""
    documents = content_errors(path, content, schema)
    committed = committed_content(path, started) if any(documents) else None
    # Under another schema, the old content may have been right
    if committed and (
        schema_url_in(committed, path.name) == schema_url_in(content, path.name)
    ):
        documents = new_errors(documents, content_errors(path, committed, schema))
    if detect_file_format(path) == FormatType.JSONL:
        names = [f"line {number}: " for number in range(1, len(documents) + 1)]
    elif len(documents) > 1:
        names = [f"document {index}: " for index in range(len(documents))]
    else:
        names = [""] * len(documents)
    return "; ".join(
        name + format_errors(errors, schema[0].schema)
        for name, errors in zip(names, documents, strict=True)
        if errors
    )
