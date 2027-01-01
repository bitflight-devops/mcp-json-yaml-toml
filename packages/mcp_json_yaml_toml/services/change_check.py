"""Check the data files that a coding agent just changed, for a hook."""

from __future__ import annotations

import contextlib
import re
import subprocess
import time
from collections import Counter
from dataclasses import dataclass, field, replace
from functools import cached_property
from pathlib import Path
from typing import TYPE_CHECKING

from mcp_json_yaml_toml.backends.base import FormatType, YQBinaryNotFoundError
from mcp_json_yaml_toml.backends.core import CoreError, check, schema_named_in
from mcp_json_yaml_toml.formats.base import MultiDocumentYaml
from mcp_json_yaml_toml.formats.json_lines import JsonLines
from mcp_json_yaml_toml.json_text import (
    OutsideJson,
    holds_comment,
    holds_trailing_comma,
)
from mcp_json_yaml_toml.schemas.loading import schema_url_in
from mcp_json_yaml_toml.schemas.messages import (
    address_of,
    cut_middle,
    implied_note,
    missed_schema,
    place_of,
    search_note,
    several_schemas_message,
    unread_state,
    way_to_choose,
)
from mcp_json_yaml_toml.schemas.models import FoundSchemas, UnusableSchemaError
from mcp_json_yaml_toml.services.file_versions import (
    Version,
    find_break,
    is_too_large,
    read_version,
)
from mcp_json_yaml_toml.services.findings import CheckedFile, Finding
from mcp_json_yaml_toml.services.git_reads import run_git
from mcp_json_yaml_toml.services.json_note import json_note
from mcp_json_yaml_toml.services.schema_validation import (
    describe_error,
    find_problems_and_gap,
    read_validator,
)
from mcp_json_yaml_toml.services.union_errors import UnionErrors

if TYPE_CHECKING:
    from jsonschema.exceptions import ValidationError

    from mcp_json_yaml_toml.schemas import SchemaInfo, SchemaManager
    from mcp_json_yaml_toml.services.schema_validation import SchemaValidator

__all__ = ["changed_files", "check_file", "start_time"]

PATCHED = re.compile(
    r"""^[ \t]*(?:\*\*\* (?:Add File|Update File|Move to): |@@:open )[ \t]*"?(.+?)"?\s*$""",
    re.MULTILINE,
)
DATA_PATH = re.compile(r".+\.(?:json[cl]?|ndjson|ya?ml|toml)")

# Covers the time between the end of the edit and this check
MARGIN_SECONDS = 2.0

# How the mode of a file starts that is no link, in what git ls-tree prints
REGULAR_FILE = b"100"

# For an agent that does not say how long an edit took
UNKNOWN_DURATION_MS = 120_000

# The program reads the largest file that this check takes in a part of a second
NAME_SECONDS = 5

LIST_INDEX = re.compile(r"\[\d+\]")

# The reason can hold a whole schema
MAX_REASON_CHARS = 300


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


def read_git(folder: Path, *args: str) -> bytes | None:
    """Run a Git command that only reads, and return what it prints, or None."""
    try:
        return run_git(folder, *args)
    except (OSError, subprocess.SubprocessError):
        return None


def committed_content(path: Path, before: float) -> bytes | None:
    """Read the version of a file in the last commit from before a time.

    Another hook can commit the edit before this check reads it, so the last commit can
    be too new.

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
        parts = {f"line {line.line}: ": line.value for line in version.data.records}
    elif isinstance(version.data, MultiDocumentYaml):
        documents = enumerate(version.data)
        parts = {f"document {i}: ": part for i, part in documents if part is not None}
    else:
        # A version that cannot be parsed has no data
        parts = {} if version.data is None else {"": version.data}
    validator, schema_path = schema
    for name, document in parts.items():
        errors, _, gap = find_problems_and_gap(validator, document, schema_path)
        found.by_part[name] = errors
        if gap:
            found.gap = str(gap)
            # The same gap in thousands of lines would take minutes
            if isinstance(version.data, JsonLines) and not errors:
                break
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


def check_file(
    path: Path,
    schema_manager: SchemaManager,
    started: float,
    settled: OutsideJson,
    git_deadline: float,
) -> CheckedFile:
    """Find what is wrong with a changed file: its syntax, or else its schema.

    In JSON Lines, some lines can have wrong syntax, and others can break the schema.

    Args:
        path: The file.
        schema_manager: Finds its schema.
        started: When the change began.
        settled: The comments and trailing commas that need not be named again.
        git_deadline: When to stop the search for its schema in Git repositories.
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
        found.append(unchecked(path, f"was not checked. {now.unread}"))
    elif not broken or isinstance(now.data, JsonLines):
        try:
            found_schemas = schemas_of(path, schema_manager, git_deadline)
            note = check_json_text(
                change, settled, found_schemas.schemas, schema_manager
            )
        except CoreError as e:
            found.append(unchecked(path, f"was not checked. {e}"))
        else:
            about_schema = check_schema(change, found_schemas, schema_manager)
            if about_schema:
                about_schema[0] = introduce(about_schema[0], found_schemas)
            found += about_schema
    # Nobody was told about the comments of a version that was not parsed
    if not now.unread and not now.faults:
        settled = now.outside_json
    return CheckedFile(edited, tuple(filter(None, found)), note, settled)


def introduce(finding: Finding, found: FoundSchemas) -> Finding:
    """Say before the first finding about a schema how the schema was found.

    Before it, because a long list of errors is cut at its end.
    """
    note = implied_note(finding.path, found)
    return replace(
        finding,
        about_schema=note,
        implied_schema=address_of(found.schemas[0]) if note else "",
        about_search=search_note(found.notes),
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
    """Say that a change brought the first comment or trailing comma into a file.

    Raises:
        CoreError: If the program does not say what the schema allows.
    """
    path = change.path.resolve()
    outside = new_outside(change, settled) if change.now.outside_json else None
    if not outside:
        return ""
    report = check(
        path, seconds=NAME_SECONDS, schema=schema_file(schemas, schema_manager)
    )
    note = json_note(
        path,
        outside.comment_line and report.comment,
        outside.comma_line and report.comma,
    )
    return f"{path} {note}" if note else ""


def schema_file(
    schemas: list[SchemaInfo], schema_manager: SchemaManager
) -> Path | None:
    """Get the schema on this machine, if a single one fits and it is not missing."""
    if len(schemas) == 1:
        with contextlib.suppress(OSError, UnusableSchemaError):
            return schema_manager.get_schema_path(schemas[0])
    return None


def schemas_of(
    path: Path, schema_manager: SchemaManager, git_deadline: float
) -> FoundSchemas:
    """Find the schemas that a file could have. None if the search does not work.

    Raises:
        CoreError: If the program does not say which schema the file names.
    """
    schema_named = schema_named_in(path, NAME_SECONDS)
    try:
        return schema_manager.find_schemas(
            path, schema_named, git_deadline=git_deadline, looks_for_catalogs=True
        )
    except OSError:
        return FoundSchemas([])


def check_schema(
    change: Change, found_schemas: FoundSchemas, schema_manager: SchemaManager
) -> list[Finding]:
    """Find how a changed file breaks its schema, or why it was not checked.

    Returns:
        Nothing if the file is fine or already had the same errors in the last commit
        before the change, and if every list was searched and names no schema for it.
    """
    path = change.path
    data = change.now.data
    if data is None or (isinstance(data, JsonLines) and not data.records):
        return []
    schemas = found_schemas.schemas
    if not schemas:
        return report_missing_lists(change, found_schemas.unavailable)
    if len(schemas) > 1:
        why = f"was not checked. {several_schemas_message(path, schemas)}"
        return [unchecked(path, why)]
    [schema] = schemas
    kind = "implied schema" if schema.implied else "schema"
    place = place_of(schema.url, schema.file)
    # What is said about an implied schema before the finding has the name and the address
    name = "" if schema.implied else f"{schema.name} ({address_of(schema)}): "
    try:
        schema_path = schema_manager.get_schema_path(schema)
        validator = read_validator(schema_path)
    except (OSError, UnusableSchemaError, YQBinaryNotFoundError) as e:
        why = cut_middle(str(e), MAX_REASON_CHARS)
        state = f"was not checked. Its {kind} could not be used or looked up: "
        # What is said before about an implied schema has the same call
        call = "" if schema.implied else f"\n{way_to_choose(path)}"
        return [unchecked(path, f"{state}{name}{why}", call)]
    problems, gap = describe_new_errors(change, (validator, schema_path))
    found = []
    # First, because a long list of errors is cut at its end
    if gap:
        why = cut_middle(gap, MAX_REASON_CHARS)
        state = f"was not fully checked. Its {kind} could not check all of it: "
        found.append(unchecked(path, f"{state}{name}{why}"))
    if problems:
        found.append(
            Finding(
                path,
                f"breaks its {kind}",
                "" if schema.implied else f" ({place})",
                problems,
                is_repeated=not schema.implied,
            )
        )
    if found_schemas.unread:
        found.append(unchecked(path, unread_state(found_schemas.unread)))
    return found


def report_missing_lists(change: Change, unavailable: dict[str, str]) -> list[Finding]:
    """Say that a file without a schema can have one in a list that is missing."""
    if not unavailable:
        return []
    reasons = {
        uri: cut_middle(why, MAX_REASON_CHARS) for uri, why in unavailable.items()
    }
    why = f"was not checked, and {missed_schema(reasons)}"
    return [unchecked(change.path, why, f"\n{way_to_choose(change.path)}")]


def unchecked(path: Path, state: str, note: str = "") -> Finding:
    """Say why a file was not checked, or not all of it."""
    return Finding(path, state.rstrip("."), note=note, is_repeated=False)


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
        f"{'' if index else name}{describe_error(cause)}"
        for name, part in found.items()
        for index, cause in enumerate(UnionErrors(schema[0].schema).explain_all(part))
    )
    return problems, errors.gap


def same_schema_named(path: Path, now: Version, before: Version) -> bool:
    """Tell whether two versions of a file name the same schema, or both name none."""
    if now.text is None or before.text is None:
        return False
    named_before = schema_url_in(before.text.encode(), path.name)
    return schema_url_in(now.text.encode(), path.name) == named_before
