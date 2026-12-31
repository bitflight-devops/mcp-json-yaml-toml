"""Check the data files that a coding agent just changed, for a hook."""

from __future__ import annotations

import contextlib
import itertools
import os
import re
import subprocess
import time
from collections import Counter
from dataclasses import dataclass, field
from functools import cached_property
from pathlib import Path
from typing import TYPE_CHECKING

from mcp_json_yaml_toml.backends.base import FormatType, YQBinaryNotFoundError
from mcp_json_yaml_toml.formats.base import MultiDocumentYaml
from mcp_json_yaml_toml.formats.json_lines import JsonLines
from mcp_json_yaml_toml.json_text import (
    OutsideJson,
    holds_comment,
    holds_trailing_comma,
)
from mcp_json_yaml_toml.schemas.loading import schema_url_in, turns_schema_off
from mcp_json_yaml_toml.schemas.manager import is_url
from mcp_json_yaml_toml.schemas.models import UnusableSchemaError
from mcp_json_yaml_toml.services.file_versions import (
    Version,
    find_break,
    is_too_large,
    read_version,
)
from mcp_json_yaml_toml.services.findings import CheckedFile, Finding
from mcp_json_yaml_toml.services.git_reads import run_git
from mcp_json_yaml_toml.services.json_note import json_note, may_hold_more
from mcp_json_yaml_toml.services.schema_validation import (
    CHOOSE_SCHEMA,
    LIST_INDEX,
    blamed,
    describe_error,
    find_errors_with,
    find_line_errors,
    missed_schema,
    read_validator,
    several_schemas_message,
)

if TYPE_CHECKING:
    from jsonschema.exceptions import ValidationError

    from mcp_json_yaml_toml.schemas import SchemaInfo, SchemaManager
    from mcp_json_yaml_toml.services.schema_validation import SchemaValidator

__all__ = ["changed_files", "check_file", "start_time"]

QUOTED = re.compile(r"""(["'])([^"'\n]+)\1""")
PATCHED = re.compile(
    r"^(?:\*\*\* (?:Add File|Update File|Move to): |@@:open )(.+)$", re.MULTILINE
)
# The arguments of cd, which decide what the names after it mean
FOLDER = re.compile(r"""(?:^|[\s;&|(])cd\s+(?:"([^"\n]+)"|'([^'\n]+)'|([^\s;&|)]+))""")
WORD = re.compile(r"[^\s'\"`=;|&<>(),]+")
DATA_PATH = re.compile(r".+\.(?:json[cl]?|ndjson|ya?ml|toml)\b")

# Covers the time between the end of the command and this check
MTIME_MARGIN_SECONDS = 2.0

# How the mode of a file starts that is no link, in what git ls-tree prints
REGULAR_FILE = b"100"

# For an agent that does not say how long a command ran
UNKNOWN_DURATION_MS = 120_000

SCHEMA_LISTS = "lists of schemas"

SAID_ONCE = (
    " This is said once: other files with the same problem are not named while it "
    f"lasts. {CHOOSE_SCHEMA}."
)


def data_paths(command: str) -> list[str]:
    """Find the names of data files in a shell command or a patch."""
    names = [
        *(quoted for _, quoted in QUOTED.findall(command)),
        *PATCHED.findall(command),
        *WORD.findall(command),
    ]
    found = [match[0] for name in names if (match := DATA_PATH.match(name))]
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
    """Find the data files that a tool call changed.

    A file that a shell command changes without naming it is missed.

    Args:
        cwd: Folder that the tool ran in.
        file_path: File that an edit tool changed, or empty.
        command: Shell command or patch, or empty.
        started: When the tool began.
    """
    if file_path:
        if not DATA_PATH.fullmatch(file_path):
            return []
        return [cwd / Path(file_path).expanduser()]
    changed = []
    folders = command_folders(cwd, command)
    for name, folder in itertools.product(data_paths(command), folders):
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


def read_git(folder: Path, *args: str) -> bytes | None:
    """Run a Git command that only reads, and return what it prints, or None."""
    try:
        return run_git(folder, *args)
    except (OSError, subprocess.SubprocessError):
        return None


def committed_content(path: Path, before: float) -> bytes | None:
    """Read the version of a file in the last commit from before a time.

    A command can change a file and commit it, so the last commit can be too new.

    Returns:
        None if there is no such version, or if Git cannot read it.
    """
    folder = path.parent
    printed = read_git(folder, "rev-list", "-1", f"--min-age={int(before)}", "HEAD")
    commit = printed.decode().strip() if printed else ""
    if path.is_symlink():
        entry = read_git(folder, "ls-tree", commit, "--", path.name) if commit else None
        if not entry or not entry.startswith(REGULAR_FILE):
            # Of a link, a commit has only the path that it leads to
            return committed_content(path.resolve(), before)
    # Without a commit, Git would read the file that is staged
    if not commit:
        return None
    return read_git(folder, "cat-file", "blob", f"{commit}:./{path.name}")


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
    def committed(self) -> bytes | None:
        """The file in the last commit from before the call, if Git has it."""
        return committed_content(self.path, self.started)

    @cached_property
    def before(self) -> Version | None:
        """What the file held in that commit."""
        if self.committed is None:
            return None
        return read_version(self.path, self.committed)


@dataclass
class SchemaErrors:
    """What breaks the schema in one version of a file.

    Attributes:
        by_part: The errors in each document or JSON line, by its name.
        gap: Why the schema could not check all of it.
    """

    by_part: dict[str, list[ValidationError]] = field(default_factory=dict)
    gap: str = ""


def version_errors(
    version: Version, schema: tuple[SchemaValidator, Path]
) -> SchemaErrors:
    """Find what breaks the schema in each document or JSON line."""
    found = SchemaErrors()
    if isinstance(version.data, JsonLines):
        try:
            for line, errors in find_line_errors(version.data.records, *schema):
                found.by_part[f"line {line}: "] = errors
        except UnusableSchemaError as e:
            found.gap = str(e)
        return found
    if isinstance(version.data, MultiDocumentYaml):
        parts = {f"document {i}: ": part for i, part in enumerate(version.data)}
    else:
        parts = {"": version.data}
    validator, schema_path = schema
    for name, document in parts.items():
        if document is None:
            continue
        try:
            found.by_part[name] = find_errors_with(validator, document, schema_path)
        except UnusableSchemaError as e:
            found.gap = str(e)
    return found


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


def is_chosen_file(schema: SchemaInfo) -> bool:
    """Tell whether somebody chose this schema for a file, and it is on this machine."""
    local = schema.url.startswith("file://") or not is_url(schema.url)
    return local and not schema.guessed


def check_file(
    path: Path, schema_manager: SchemaManager, started: float, settled: OutsideJson
) -> CheckedFile:
    """Find what is wrong with a changed file: its syntax, or else its schema.

    In JSON Lines, some lines can have wrong syntax, and others can break the schema.

    Args:
        path: The file.
        schema_manager: Finds its schema.
        started: When the change began.
        settled: The comments and trailing commas that need not be named again.
    """
    try:
        edited = path.stat().st_mtime_ns
        now = read_version(path, path.read_bytes())
    except OSError:
        return CheckedFile(0, (), settled=settled)
    change = Change(path, now, started)
    # Git is only asked if there is something to compare
    may_be_broken = now.faults or now.is_blank
    broken = find_break(path, now, change.before) if may_be_broken else None
    found = [broken]
    note = ""
    usable: set[str] = set()
    if now.unread:
        found.append(unchecked(path, f"was not checked. {now.unread}"))
    elif not broken or isinstance(now.data, JsonLines):
        schemas = schemas_of(path, schema_manager)
        problems, usable = check_schema(change, schemas, schema_manager)
        found += problems
        note = check_json_text(change, settled, schemas, schema_manager)
    # Nobody was told about the comments of a version that was not parsed
    if not now.unread and not now.faults:
        settled = now.outside_json
    return CheckedFile(
        edited, tuple(filter(None, found)), note, settled, frozenset(usable)
    )


def new_outside(change: Change, settled: OutsideJson) -> OutsideJson:
    """Leave out what a file held at its last check or in the last commit before."""
    now = change.now.outside_json
    comment_line = now.comment_line if settled.comment_line is None else None
    comma_line = now.comma_line if settled.comma_line is None else None
    old = change.committed if comment_line or comma_line else None
    if old and not is_too_large(old, FormatType.JSON):
        # As text, because the old version may not parse
        text = old.decode(errors="replace")
        if comment_line and holds_comment(text):
            comment_line = None
        if comma_line and holds_trailing_comma(text):
            comma_line = None
    return OutsideJson(comment_line, comma_line)


def check_json_text(
    change: Change,
    settled: OutsideJson,
    schemas: list[SchemaInfo],
    schema_manager: SchemaManager,
) -> str:
    """Say that a change brought the first comment or trailing comma into a file."""
    path = change.path.resolve()
    if not may_hold_more(path, change.now.outside_json):
        return ""
    outside = new_outside(change, settled)
    if not outside:
        return ""
    note = json_note(path, outside, schema_file(schemas, schema_manager))
    return f"{path} {note}" if note else ""


def schema_file(
    schemas: list[SchemaInfo], schema_manager: SchemaManager
) -> Path | None:
    """Get the schema on this machine, if a single one fits and it is not missing."""
    if len(schemas) == 1:
        with contextlib.suppress(OSError, UnusableSchemaError):
            return schema_manager.get_schema_path(schemas[0])
    return None


def schemas_of(path: Path, schema_manager: SchemaManager) -> list[SchemaInfo]:
    """Find the schemas that a file could have. Empty if the search does not work."""
    try:
        return schema_manager.find_schemas(path)
    except (OSError, UnicodeDecodeError):
        return []


def check_schema(
    change: Change, schemas: list[SchemaInfo], schema_manager: SchemaManager
) -> tuple[list[Finding], set[str]]:
    """Find how a changed file breaks its schema, or why it was not checked.

    Returns:
        What is wrong. Nothing if the file already had the same errors in the last
        commit before the change. Then the sources that worked: the schema, and the
        lists of schemas.
    """
    path = change.path
    usable = set() if schema_manager.catalog_problems else {SCHEMA_LISTS}
    if not schemas:
        return report_missing_lists(change, schema_manager.catalog_problems), usable
    if len(schemas) > 1:
        why = f"was not checked. {several_schemas_message(schemas)}"
        return [unchecked(path, why)], usable
    [schema] = schemas
    kind = "guessed schema" if schema.guessed else "schema"
    name = f"{schema.name} ({schema.url})"
    try:
        schema_path = schema_manager.get_schema_path(schema)
        validator = read_validator(schema_path)
    except (OSError, UnusableSchemaError, YQBinaryNotFoundError) as e:
        why = f"was not checked. Its {kind} could not be used: {name}: {e}"
        # Somebody has to correct the choice for this file
        is_own = isinstance(e, UnusableSchemaError) and is_chosen_file(schema)
        return [unchecked(path, why, "" if is_own else schema.url)], usable
    problems, gap = describe_new_errors(change, (validator, schema_path))
    found = []
    if problems:
        found.append(
            Finding(
                path,
                f"breaks its {kind}",
                f" ({schema.url})",
                problems,
                is_repeated=not schema.guessed,
            )
        )
    if gap:
        why = f"was not fully checked. Its {kind} could not check all of it: {name}"
        # A source of its own, because a file that does not need the broken part tells
        # nothing about it
        found.append(unchecked(path, f"{why}: {gap}", f"every part of {schema.url}"))
    return found, usable | {schema.url}


def report_missing_lists(change: Change, unavailable: dict[str, str]) -> list[Finding]:
    """Say that a file without a schema can have one in a list that is missing."""
    now = change.now
    if not unavailable or now.data is None or now.text is None:
        return []
    if turns_schema_off(schema_url_in(now.text, change.path.name)):
        return []
    state = f"was not checked, and {missed_schema(unavailable)}"
    return [unchecked(change.path, state, SCHEMA_LISTS)]


def unchecked(path: Path, state: str, source: str = "") -> Finding:
    """Say why a file was not checked. With a source, that counts for other files too."""
    return Finding(
        path,
        state.rstrip("."),
        note=SAID_ONCE if source else "",
        is_repeated=False,
        source=source,
    )


def describe_new_errors(
    change: Change, schema: tuple[SchemaValidator, Path]
) -> tuple[tuple[str, ...], str]:
    """Describe the errors that a change brought into a file.

    Returns:
        The errors, and why the schema could not check all of the file, or empty text.
    """
    errors = version_errors(change.now, schema)
    found = errors.by_part
    # Under another schema, the old content may have been right
    if (
        any(found.values())
        and change.before
        and same_schema_named(change.path, change.now, change.before)
    ):
        found = new_errors(found, version_errors(change.before, schema).by_part)
    problems = tuple(
        f"{'' if index else name}{describe_error(error)}"
        for name, part in found.items()
        for index, error in enumerate(blamed(part, schema[0].schema))
    )
    return problems, errors.gap


def same_schema_named(path: Path, now: Version, before: Version) -> bool:
    """Tell whether two versions of a file name the same schema, or both name none."""
    if now.text is None or before.text is None:
        return False
    return schema_url_in(now.text, path.name) == schema_url_in(before.text, path.name)
