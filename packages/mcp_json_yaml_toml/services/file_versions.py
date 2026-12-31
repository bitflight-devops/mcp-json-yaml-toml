"""Read the versions of a changed file, and find what a change broke in it."""

from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from fastmcp.exceptions import ToolError
from tomlkit.exceptions import TOMLKitError

from mcp_json_yaml_toml.backends.base import FormatType, YQExecutionError
from mcp_json_yaml_toml.formats.base import (
    detect_file_format,
    parse_content_for_validation,
    text_to_check,
)
from mcp_json_yaml_toml.formats.json_lines import parse_json_lines
from mcp_json_yaml_toml.json_text import OutsideJson
from mcp_json_yaml_toml.services.findings import Finding
from mcp_json_yaml_toml.services.language_attribute import (
    is_other_language,
    language_attribute,
    way_to_record,
)

if TYPE_CHECKING:
    from pathlib import Path

__all__ = ["Version", "find_break", "is_too_large", "read_version"]

# A hook has to answer in seconds, and it can need two versions of a file. A slow schema
# takes a second for 1,000 JSON lines. YAML and TOML take longest with many small values.
MAX_MB = {
    FormatType.JSON: 10,
    FormatType.JSONL: 1,
    FormatType.TOML: 1,
    FormatType.YAML: 1,
}

# GitHub's expressions stand in files that are not templates
GITHUB_EXPRESSION = re.compile(r"\$\{\{.*?\}\}", re.DOTALL)
TEMPLATE_MARK = re.compile(r"\{\{|\{%|<%|<\$")
REPEATED_KEY = "Invalid YAML: duplicate key"
YQ_PREFIX = "yq command failed: bad file '-': "


@dataclass(frozen=True, slots=True)
class Mark:
    """Text such as ``{{`` that a template has, and that a data file can hold too."""

    text: str
    line: int


@dataclass(frozen=True, slots=True)
class Fault:
    """Why a file, or one line of a JSON Lines file, cannot be parsed.

    Attributes:
        why: The reason, with the number of the line in JSON Lines.
        mark: The first template mark in the file, or in that line. None without any.
        known_by: What an earlier version with the same fault has too. Empty if the
            fault counts again after each change.
    """

    why: str
    mark: Mark | None = None
    known_by: str = ""


@dataclass(frozen=True, slots=True)
class Version:
    """What a file held at one time.

    Attributes:
        text: Its text, or None if it is not UTF-8 or was not read.
        data: The parsed value: JsonLines, MultiDocumentYaml, or a single document.
        faults: What cannot be parsed. Without any, the version can still be unread.
        unread: Why it was not parsed, if it is too large or yq did not work.
        outside_json: Where JSON text holds what the JSON standard has not.
    """

    text: str | None
    data: Any = None
    faults: tuple[Fault, ...] = ()
    unread: str = ""
    outside_json: OutsideJson = field(default_factory=OutsideJson)

    @property
    def is_blank(self) -> bool:
        """Whether the file is empty, apart from spaces and line breaks."""
        return self.text is not None and not self.text.strip()


def find_mark(text: str, first_line: int = 1) -> Mark | None:
    """Find the first template mark in a text that starts on a line of its file."""

    def line_breaks(expression: re.Match[str]) -> str:
        return "\n" * expression[0].count("\n")

    text = GITHUB_EXPRESSION.sub(line_breaks, text)
    found = TEMPLATE_MARK.search(text)
    return found and Mark(found[0], first_line + text.count("\n", 0, found.start()))


def in_template_folder(path: Path) -> bool:
    """Tell whether a path is made for templates, seen from the top of its repository."""
    folder = path.parent.resolve()
    top = next((f for f in (folder, *folder.parents) if (f / ".git").exists()), None)
    folders = folder.relative_to(top).parts if top else folder.parts
    return "templates" in folders or any("{{" in part for part in (*folders, path.name))


def is_too_large(content: bytes, file_format: FormatType) -> bool:
    """Tell whether a check would take too long to read a version of a file."""
    return len(content) > MAX_MB[file_format] * 1_000_000


def read_version(path: Path, content: bytes) -> Version:
    """Parse the content that a file has or had.

    The size comes first, because the text of a file takes several times its size in
    memory, and a file that is too large is not read at all.
    """
    file_format = detect_file_format(path)
    if is_too_large(content, file_format):
        size = f"It is over {MAX_MB[file_format]} MB"
        call = 'Check it with data_schema action="validate"'
        return Version(None, unread=f"{size}. {call}")
    if file_format == FormatType.JSONL:
        return read_lines(content)
    try:
        text = text_to_check(content, file_format)
    except ToolError as e:
        return Version(None, faults=(Fault(str(e), known_by="encoding"),))
    return read_documents(text, file_format)


def read_documents(text: str, file_format: FormatType) -> Version:
    """Parse JSON, YAML or TOML, where one fault makes the whole text unreadable."""
    try:
        data, outside = parse_content_for_validation(text, file_format)
        return Version(text, data, outside_json=outside)
    except ToolError as e:
        cause = e.__cause__
    # A code that is not positive means that yq did not run to its end
    is_fault = (
        cause.returncode > 0
        if isinstance(cause, YQExecutionError)
        else isinstance(cause, (ValueError, TOMLKitError))
    )
    why = " ".join(str(cause).removeprefix(YQ_PREFIX).split())
    if not is_fault:
        return Version(text, unread=why)
    return Version(text, faults=(Fault(why, find_mark(text)),))


def read_lines(content: bytes) -> Version:
    """Parse JSON Lines. A line without a fault is not affected by the others.

    Each line is decoded on its own, so that a byte that is not UTF-8 says what is
    wrong with its line and leaves the faults of the other lines to be seen.
    """
    data = parse_json_lines(content)
    lines = content.split(b"\n")
    faults = []
    for number, why in data.bad_lines.items():
        line = lines[number - 1].decode(errors="replace")
        faults.append(Fault(f"line {number}: {why}", find_mark(line, number), line))
    return Version(utf8_text(content), data, tuple(faults))


def utf8_text(content: bytes) -> str | None:
    """The text of the content, or None if it is not UTF-8."""
    try:
        return text_to_check(content, FormatType.JSONL)
    except ToolError:
        return None


def new_faults(now: Version, before: Version | None) -> list[Fault]:
    """Leave out the faults that a file had before.

    Args:
        now: What it holds now.
        before: What it held in the last commit, or None if it was not there.
    """
    old = before.faults if before else ()
    known = Counter(fault.known_by for fault in old if fault.known_by)
    found = []
    for fault in now.faults:
        if known[fault.known_by] > 0:
            known[fault.known_by] -= 1
        elif not (old and fault.why.startswith(REPEATED_KEY)):
            found.append(fault)
    return found


def template_note(path: Path, mark: Mark, language: str | None) -> str:
    """Say what looks like a template in a file, and what ends the reports if it is one.

    Args:
        path: The file, not a link to it.
        mark: What looks like a template.
        language: What Git says about the language of the file.
    """
    choices = [f"give the file a name that does not end in `{path.suffix}`"]
    if record := way_to_record(path, language, "Jinja"):
        choices.insert(
            0, f"{record}, with the language of the template in place of `Jinja`"
        )
    ends = "one of these ends" if len(choices) > 1 else "this ends"
    return (
        f" Line {mark.line} holds `{mark.text}`. If the file is a template, {ends} "
        f"the reports: {'; or '.join(choices)}."
    )


def find_break(path: Path, now: Version, before: Version | None) -> Finding | None:
    """Find what a change broke in a file. None if it can be parsed as before.

    Args:
        path: The file.
        now: What it holds now.
        before: What it held in the last commit, or None if it was not there.
    """
    if now.is_blank and before and not before.is_blank:
        return Finding(path, "is empty", ", and the last commit had content")
    faults = new_faults(now, before)
    note = full_note = ""
    if mark := next((fault.mark for fault in faults if fault.mark), None):
        file = path.resolve()
        language = language_attribute(file)
        if in_template_folder(path) or is_other_language(language):
            faults = [fault for fault in faults if not fault.mark]
        else:
            note = " It may be a template."
            full_note = template_note(file, mark, language)
    if not faults:
        return None
    file_format = detect_file_format(path)
    name = "JSON Lines" if file_format == FormatType.JSONL else file_format.upper()
    return Finding(
        path,
        f"cannot be parsed as {name}",
        problems=tuple(fault.why for fault in faults),
        note=note,
        full_note=full_note,
    )
