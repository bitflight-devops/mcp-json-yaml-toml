"""Check the config files that a coding agent just changed, for a hook."""

from __future__ import annotations

import contextlib
import itertools
import os
import re
import subprocess
import time
from collections import Counter
from dataclasses import dataclass
from functools import cached_property
from pathlib import Path
from typing import TYPE_CHECKING, Any

from mcp_json_yaml_toml.backends.base import YQBinaryNotFoundError
from mcp_json_yaml_toml.formats.base import MultiDocumentYaml
from mcp_json_yaml_toml.formats.json_lines import JsonLines
from mcp_json_yaml_toml.json_text import OutsideJson
from mcp_json_yaml_toml.schemas.loading import schema_url_in
from mcp_json_yaml_toml.schemas.manager import is_url
from mcp_json_yaml_toml.schemas.models import UnusableSchemaError
from mcp_json_yaml_toml.services.file_versions import Version, find_break, read_version
from mcp_json_yaml_toml.services.findings import CheckedFile, Finding
from mcp_json_yaml_toml.services.git_reads import run_git
from mcp_json_yaml_toml.services.json_note import json_note, may_hold_more
from mcp_json_yaml_toml.services.schema_validation import (
    LIST_INDEX,
    blamed,
    describe_error,
    find_errors_with,
    find_line_errors,
    read_validator,
    several_schemas_message,
)

if TYPE_CHECKING:
    from jsonschema.exceptions import ValidationError
    from jsonschema.protocols import Validator

    from mcp_json_yaml_toml.schemas import SchemaInfo, SchemaManager

__all__ = ["changed_files", "check_file", "start_time"]

QUOTED = re.compile(r"""(["'])([^"'\n]+)\1""")
PATCHED = re.compile(
    r"^(?:\*\*\* (?:Add File|Update File|Move to): |@@:open )(.+)$", re.MULTILINE
)
# The arguments of cd, which decide what the names after it mean
FOLDER = re.compile(r"""(?:^|[\s;&|(])cd\s+(?:"([^"\n]+)"|'([^'\n]+)'|([^\s;&|)]+))""")
WORD = re.compile(r"[^\s'\"`=;|&<>(),]+")
CONFIG_PATH = re.compile(r".+\.(?:json[cl]?|ndjson|ya?ml|toml)\b")

# Covers the time between the end of the command and this check
MTIME_MARGIN_SECONDS = 2.0

# For an agent that does not say how long a command ran
UNKNOWN_DURATION_MS = 120_000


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


def committed_content(path: Path, before: float) -> bytes | None:
    """Read the version of a file in the last commit from before a time.

    A command can change a file and commit it, so the last commit can be too new.

    Returns:
        None if there is no such version, or if Git cannot read it.
    """
    try:
        commit = run_git(
            path.parent, "rev-list", "-1", f"--min-age={int(before)}", "HEAD"
        )
        # Without a commit, Git would read the file that is staged
        if not commit:
            return None
        file = f"{commit.decode().strip()}:./{path.name}"
        return run_git(path.parent, "cat-file", "blob", file)
    except (OSError, subprocess.SubprocessError):
        return None


@dataclass(frozen=True)
class Change:
    """A file before and after a tool call.

    Attributes:
        path: The file.
        now: What it holds after the call.
        started: When the call began.
    """

    path: Path
    now: Version
    started: float

    @cached_property
    def before(self) -> Version | None:
        """What the file held in the last commit from before the call, if Git has it."""
        content = committed_content(self.path, self.started)
        return None if content is None else read_version(self.path, content)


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
    lines: JsonLines, schema: tuple[Validator, Path]
) -> dict[str, list[ValidationError]]:
    """Find what breaks the schema in each line of a JSON Lines file."""
    found = {}
    with contextlib.suppress(UnusableSchemaError):
        for line, errors in find_line_errors(lines.records, *schema):
            found[f"line {line}: "] = errors
    return found


def version_errors(
    version: Version, schema: tuple[Validator, Path]
) -> dict[str, list[ValidationError]]:
    """Find what breaks the schema in each document or JSON line, by its name."""
    match version.data:
        case JsonLines() as lines:
            return line_errors(lines, schema)
        case MultiDocumentYaml() as documents:
            return {
                f"document {index}: ": document_errors(document, schema)
                for index, document in enumerate(documents)
            }
        case document:
            return {"": document_errors(document, schema)}


def identity(error: ValidationError) -> tuple[str, str]:
    """Describe an error in a way that edits elsewhere in the file do not change."""
    message = error.message
    if isinstance(error.instance, (dict, list)):
        message = message.replace(repr(error.instance), "")
    return LIST_INDEX.sub("[]", error.json_path), message


def new_errors(
    now: dict[str, list[ValidationError]], before: dict[str, list[ValidationError]]
) -> dict[str, list[ValidationError]]:
    """Leave out the errors that the old version of a file had too."""
    known = Counter(identity(error) for errors in before.values() for error in errors)
    found = {}
    for name, errors in now.items():
        found[name] = []
        for error in errors:
            if known[identity(error)] > 0:
                known[identity(error)] -= 1
            else:
                found[name].append(error)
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


def check_file(
    path: Path, schema_manager: SchemaManager, started: float
) -> CheckedFile:
    """Find what is wrong with a changed file: its syntax, or else its schema.

    In JSON Lines, some lines can have wrong syntax, and others can break the schema.

    Args:
        path: The file.
        schema_manager: Finds its schema.
        started: When the change began.
    """
    try:
        edited = path.stat().st_mtime_ns
        now = read_version(path, path.read_bytes())
    except OSError:
        return CheckedFile(0, ())
    change = Change(path, now, started)
    # Git is only asked if there is something to compare
    may_be_broken = now.faults or now.is_blank
    broken = find_break(path, now, change.before) if may_be_broken else None
    found = [broken]
    if now.size_limit:
        size = f"It is over {now.size_limit} MB"
        call = 'Check it with data_schema action="validate"'
        found.append(not_checked(path, f"{size}. {call}"))
    elif not broken or isinstance(now.data, JsonLines):
        found.append(check_schema(change, schema_manager))
    found.append(check_json_text(change, schema_manager))
    return CheckedFile(edited, tuple(filter(None, found)))


def new_outside(now: OutsideJson, before: Version | None) -> OutsideJson:
    """Leave out what a file held in the last commit from before the change.

    Args:
        now: What it holds now that JSON has not.
        before: What it held in the last commit, or None if it was not there.
    """
    if before is None or not before.is_read:
        return now
    held = before.outside_json
    return OutsideJson(
        0 if held.comment_line else now.comment_line,
        0 if held.comma_line else now.comma_line,
    )


def check_json_text(change: Change, schema_manager: SchemaManager) -> Finding | None:
    """Say that a change brought the first comment or trailing comma into a file.

    Returns:
        None unless the file is a ``.json`` file that holds one of them, and the last
        commit from before the change held none of that kind.
    """
    if not may_hold_more(change.path, change.now.outside_json):
        return None
    outside = new_outside(change.now.outside_json, change.before)
    note = json_note(change.path, outside, file_schema(change.path, schema_manager))
    if note is None:
        return None
    return Finding(change.path, note.has, note=f" {note.advice}", is_repeated=False)


def file_schema(path: Path, schema_manager: SchemaManager) -> Path | None:
    """Get the one schema of a file on this machine, if it has one that can be read."""
    with contextlib.suppress(OSError, UnicodeDecodeError, UnusableSchemaError):
        schemas = schema_manager.find_schemas(path)
        if len(schemas) == 1:
            return schema_manager.get_schema_path(schemas[0])
    return None


def check_schema(change: Change, schema_manager: SchemaManager) -> Finding | None:
    """Find how a changed file breaks its schema, or why it was not checked.

    Returns:
        None if the file is fine or already had the same errors in the last commit
        before the change, and if nobody can help it that it was not checked.
    """
    path = change.path
    try:
        schemas = schema_manager.find_schemas(path)
    except (OSError, UnicodeDecodeError):
        return None
    if not schemas:
        return None
    if len(schemas) > 1:
        return not_checked(path, several_schemas_message(schemas))
    [schema] = schemas
    try:
        opened = open_schema(schema, schema_manager)
    except UnusableSchemaError as e:
        why = f"Its schema could not be used: {schema.name} ({schema.url}): {e}"
        return not_checked(path, why)
    problems = describe_new_errors(change, opened) if opened else ()
    if not problems:
        return None
    return Finding(
        path,
        f"breaks its {'guessed ' if schema.guessed else ''}schema",
        f" ({schema.url})",
        problems,
        is_repeated=not schema.guessed,
    )


def not_checked(path: Path, why: str) -> Finding:
    state = f"was not checked. {why.rstrip('.')}"
    return Finding(path, state, is_repeated=False)


def describe_new_errors(
    change: Change, schema: tuple[Validator, Path]
) -> tuple[str, ...]:
    """Describe the errors that a change brought into a file."""
    found = version_errors(change.now, schema)
    # Under another schema, the old content may have been right
    if (
        any(found.values())
        and change.before
        and same_schema_named(change.path, change.now, change.before)
    ):
        found = new_errors(found, version_errors(change.before, schema))
    return tuple(
        f"{'' if index else name}{describe_error(error)}"
        for name, errors in found.items()
        for index, error in enumerate(blamed(errors, schema[0].schema))
    )


def same_schema_named(path: Path, now: Version, before: Version) -> bool:
    """Tell whether two versions of a file name the same schema, or both name none."""
    if now.text is None or before.text is None:
        return False
    return schema_url_in(now.text, path.name) == schema_url_in(before.text, path.name)
