"""Check the data files that a coding agent just changed, for a hook."""

from __future__ import annotations

import contextlib
import os
import re
import shlex
import stat
import subprocess
import time
from collections import Counter
from dataclasses import dataclass
from functools import cached_property
from pathlib import Path
from typing import TYPE_CHECKING, Any

from mcp_json_yaml_toml.backends.base import FormatType, YQBinaryNotFoundError
from mcp_json_yaml_toml.formats.base import MultiDocumentYaml
from mcp_json_yaml_toml.formats.json_lines import JsonLines
from mcp_json_yaml_toml.json_text import (
    OutsideJson,
    holds_comment,
    holds_trailing_comma,
)
from mcp_json_yaml_toml.schemas.loading import schema_url_in
from mcp_json_yaml_toml.schemas.manager import is_url
from mcp_json_yaml_toml.schemas.models import UnusableSchemaError
from mcp_json_yaml_toml.services.file_versions import (
    Version,
    find_break,
    is_too_large,
    read_version,
)
from mcp_json_yaml_toml.services.findings import CheckedFile, Finding
from mcp_json_yaml_toml.services.git_reads import GIT_SECONDS, filters_off, run_git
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
    from collections.abc import Iterable

    from jsonschema.exceptions import ValidationError

    from mcp_json_yaml_toml.schemas import SchemaInfo, SchemaManager
    from mcp_json_yaml_toml.services.schema_validation import SchemaValidator

__all__ = ["changed_files", "check_file", "start_time"]

DATA_SUFFIXES = (*(".json", ".jsonc", ".jsonl", ".ndjson"), *(".yaml", ".yml", ".toml"))
PATCHED = re.compile(
    r"^(?:\*\*\* (?:Add File|Update File|Move to): |@@:open )(.+)$", re.MULTILINE
)
# Around a name in code that a command holds, such as open('app.json')
SEPARATORS = str.maketrans(dict.fromkeys("'\"`=;|&<>(),", " "))

# For all calls of Git that look for changed files. The check has 6 seconds in all
SEARCH_SECONDS = 2.0

# How git status marks a file that it does not track
UNTRACKED = "??"

# Covers the time between the end of the command and this check
MTIME_MARGIN_SECONDS = 2.0

# How the mode of a file starts that is no link, in what git ls-tree prints
REGULAR_FILE = b"100"

# For an agent that does not say how long a command ran
UNKNOWN_DURATION_MS = 120_000


def start_time(duration_ms: float | None) -> float:
    """Get the time when a tool call that just ended began, or a bit earlier.

    Args:
        duration_ms: How long the tool ran, or None if it is not known.
    """
    if duration_ms is None:
        duration_ms = UNKNOWN_DURATION_MS
    return time.time() - duration_ms / 1000 - MTIME_MARGIN_SECONDS


def words_of(command: str) -> list[str]:
    """Split a shell command or a patch into all that could be the name of a file.

    A word that is no name does no harm, because the time of a file decides.
    """
    lexer = shlex.shlex(command, posix=True, punctuation_chars=True)
    lexer.whitespace_split = True
    lexer.commenters = ""
    found = PATCHED.findall(command)
    with contextlib.suppress(ValueError):  # A quote that never closes
        found.extend(lexer)
    found += command.replace('"', "'").split("'")
    found += command.translate(SEPARATORS).split()
    return list(dict.fromkeys(map(os.path.expanduser, found)))


def mode_and_time(path: Path) -> tuple[int, float]:
    """Get what kind of file a path is, and when it was written. Zeros if none."""
    try:
        found = path.stat()
    except (OSError, ValueError):  # Such as a name that is too long
        return 0, 0
    return found.st_mode, found.st_mtime


def folders_of(cwd: Path, words: list[str], deadline: float) -> list[Path]:
    """Get the folder of a call, and those that its words lead to from there."""
    folders = [Path(os.path.normpath(cwd))]
    for word in words:
        inner = {Path(os.path.normpath(folder / word)): None for folder in folders}
        folders += [
            path
            for path in inner
            if path not in folders and stat.S_ISDIR(mode_and_time(path)[0])
        ]
    return folders


def repositories_around(folders: list[Path]) -> list[Path]:
    """Get the top folder of each repository that holds one of the folders."""
    found: dict[str, Path] = {}
    for start in (*folders, *(folder.resolve() for folder in folders)):
        for folder in (start, *start.parents):
            if os.path.lexists(folder / ".git"):
                found.setdefault(os.path.realpath(folder), folder)
                break
    return list(found.values())


def is_changed(path: Path, started: float) -> bool:
    """Tell whether a path is a data file that was written since a time."""
    if not path.name.endswith(DATA_SUFFIXES):
        return False
    mode, written = mode_and_time(path)
    return stat.S_ISREG(mode) and written >= started


def changed_in(repository: Path, started: float, deadline: float) -> list[Path]:
    """Find the files that changed since a time, among the data files that Git lists.

    What others committed is left out, also while a merge waits for its commit.
    """

    def listed(*args: str) -> list[str] | None:
        seconds = max(0, deadline - time.monotonic())
        printed = read_git(repository, *args, seconds=seconds)
        return None if printed is None else os.fsdecode(printed).split("\0")

    def changed(names: Iterable[str]) -> list[str]:
        return [name for name in names if is_changed(repository / name, started)]

    try:
        off = filters_off(repository, max(0, deadline - time.monotonic()))
    except (OSError, subprocess.SubprocessError):
        return []
    each_file = ("-z", "--ignore-submodules=all")
    status = ("status", "--porcelain", "--no-renames", "--untracked-files=all")
    states = {entry[3:]: entry[:2] for entry in listed(*off, *status, *each_file) or ()}
    names = changed(states)
    if names:
        merged = listed(*off, "diff", "--name-only", *each_file, "MERGE_HEAD")
        if merged is not None:
            names = [n for n in names if n in merged or states[n] == UNTRACKED]
    # The reflog tells the commits that were made here from those that were fetched. Of a
    # merge, --cc names only what differs from both sides
    commits = ("log", "--walk-reflogs", "--grep-reflog=^commit", "--cc")
    since = ("--no-show-signature", f"--max-age={int(started)}")
    committed = listed(*commits, *since, "--format=", "--name-only", "-z") or ()
    names += changed(name.strip("\n") for name in committed)
    return [repository / name for name in names]


def changed_files(
    cwd: Path, file_path: str, command: str, started: float
) -> list[Path]:
    """Find the data files that a tool call changed.

    For a shell command, the time of a file decides. The words of the command and Git
    only say where to look. A file that neither of them names is missed.

    Args:
        cwd: Folder that the tool ran in.
        file_path: File that an edit tool changed, or empty.
        command: Shell command or patch, or empty.
        started: When the tool began.
    """
    if file_path:
        if not file_path.endswith(DATA_SUFFIXES):
            return []
        return [cwd / Path(file_path).expanduser()]
    deadline = time.monotonic() + SEARCH_SECONDS
    words = words_of(command)
    folders = folders_of(cwd, words, deadline)
    # The first ones are checked first, and the time for the check is limited
    paths: list[Path] = []
    for folder in folders:
        for word in words:
            if word.endswith(DATA_SUFFIXES):
                named = folder / word
                plain = Path(os.path.normpath(named))
                paths += [p for p in (plain, named) if is_changed(p, started)]
        if time.monotonic() > deadline:
            break
    for repository in repositories_around(folders):
        paths += changed_in(repository, started, deadline)
    # Several words and folders can lead to one file
    found = {(os.path.realpath(path.parent), path.name): path for path in paths[::-1]}
    return list(found.values())[::-1]


def read_git(folder: Path, *args: str, seconds: float = GIT_SECONDS) -> bytes | None:
    """Run a Git command that only reads, and return what it prints, or None."""
    try:
        return run_git(folder, *args, seconds=seconds)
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


def document_errors(
    document: Any, schema: tuple[SchemaValidator, Path]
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
    lines: JsonLines, schema: tuple[SchemaValidator, Path]
) -> dict[str, list[ValidationError]]:
    """Find what breaks the schema in each line of a JSON Lines file."""
    found = {}
    with contextlib.suppress(UnusableSchemaError):
        for line, errors in find_line_errors(lines.records, *schema):
            found[f"line {line}: "] = errors
    return found


def version_errors(
    version: Version, schema: tuple[SchemaValidator, Path]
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
) -> tuple[SchemaValidator, Path] | None:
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
    if now.unread:
        found.append(not_checked(path, now.unread))
    elif not broken or isinstance(now.data, JsonLines):
        schemas = schemas_of(path, schema_manager)
        found.append(check_schema(change, schemas, schema_manager))
        note = check_json_text(change, settled, schemas, schema_manager)
    # Nobody was told about the comments of a version that was not parsed
    if not now.unread and not now.faults:
        settled = now.outside_json
    return CheckedFile(edited, tuple(filter(None, found)), note, settled)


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
) -> Finding | None:
    """Find how a changed file breaks its schema, or why it was not checked.

    Returns:
        None if the file is fine or already had the same errors in the last commit
        before the change, and if nobody can help it that it was not checked.
    """
    path = change.path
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
    change: Change, schema: tuple[SchemaValidator, Path]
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
