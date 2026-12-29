"""Editing JSON as text, so that a file keeps its layout and its comments."""

from __future__ import annotations

import itertools
import json
import operator
import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any

from mcp_json_yaml_toml.json_utils import expand_small_floats

__all__ = ["change_json_text", "without_comments"]

# An unterminated string is matched to the end, so that it is scanned only once
STRING = r'"(?:\\.|[^"\\])*+"?'
COMMENT = re.compile(rf"({STRING})|//[^\n]*|/\*.*?\*/", re.DOTALL)
TRAILING_COMMA = re.compile(rf"({STRING})|,(?=\s*[}}\]])", re.DOTALL)
NOT_LINE_BREAK = re.compile(r"[^\n]")
SPACE = re.compile(r"\s*")
INDENT = re.compile(r"\n([ \t]+)\S")

# How much of the text is read to see whether it has spaces after colons
SAMPLE_CHARS = 5000


def blank(pattern: re.Pattern[str], text: str) -> str:
    """Replace what a pattern finds outside strings with as many spaces."""
    return pattern.sub(
        lambda match: match[1] or NOT_LINE_BREAK.sub(" ", match[0]), text
    )


def blank_comments(text: str) -> str:
    """Replace a byte order mark and comments with as many spaces."""
    text = text.replace("\ufeff", " ", 1) if text.startswith("\ufeff") else text
    return blank(COMMENT, text) if "//" in text or "/*" in text else text


def without_comments(text: str) -> str:
    """Turn JSON with comments and trailing commas into JSON of the same length."""
    return blank(TRAILING_COMMA, blank_comments(text))


def same(old: Any, new: Any) -> bool:
    """Compare JSON data, where 1, 1.0 and true all differ."""
    if isinstance(old, dict) and isinstance(new, dict):
        return old.keys() == new.keys() and all(
            same(value, new[key]) for key, value in old.items()
        )
    if isinstance(old, list) and isinstance(new, list):
        return len(old) == len(new) and all(map(same, old, new))
    return type(old) is type(new) and old == new


def kept_items(old: list[Any], new: list[Any]) -> list[int] | None:
    """Find which items are left if others were only removed. None if not only that."""
    kept: list[int] = []
    for index, item in enumerate(old):
        if len(kept) < len(new) and same(item, new[len(kept)]):
            kept.append(index)
    return kept if len(kept) == len(new) else None


@dataclass(frozen=True, slots=True)
class Member:
    """Where an item, or a key with its value, stands in the text."""

    key: str | None
    start: int
    value_start: int
    end: int


@dataclass
class TextChange:
    """Collects the replacements that turn JSON text into other data.

    Attributes:
        text: The text as it is in the file.
        commented: The text without comments, where trailing commas are left.
        plain: The text as JSON. All three have the same length.
        indent: Indentation of one level, or None if the text has only one line.
        separators: What the text has between items, and after a key.
        replacements: Start, end, and new text of each change.
    """

    text: str
    commented: str = field(init=False)
    plain: str = field(init=False)
    indent: str | None = field(init=False)
    separators: tuple[str, str] = field(init=False)
    replacements: list[tuple[int, int, str]] = field(default_factory=list, init=False)
    decoder: json.JSONDecoder = field(default_factory=json.JSONDecoder, init=False)

    def __post_init__(self) -> None:
        """Read the layout of the text."""
        self.commented = blank_comments(self.text)
        self.plain = blank(TRAILING_COMMA, self.commented)
        found = INDENT.search(self.plain) or INDENT.search(self.text)
        self.indent = found[1] if found else None
        compact = self.indent is None and '": ' not in self.plain[:SAMPLE_CHARS]
        self.separators = (",", ":") if compact else (", ", ": ")

    def skip_space(self, position: int) -> int:
        """Get the position of the next character that is not a space."""
        match = SPACE.match(self.plain, position)
        return match.end() if match else position

    def write(self, value: Any, depth: int) -> str:
        """Write a value in the layout of the text."""
        written = json.dumps(
            value,
            ensure_ascii=False,
            indent=self.indent,
            separators=(",", ": ") if self.indent else self.separators,
        )
        if self.indent:
            written = written.replace("\n", "\n" + self.indent * depth)
        return expand_small_floats(written)

    def members(self, start: int) -> tuple[list[Member], int]:
        """Find the members of the object or list at a position, and where it closes."""
        is_object = self.plain[start] == "{"
        found = []
        position = self.skip_space(start + 1)
        while self.plain[position] not in "}]":
            member_start = position
            key = None
            if is_object:
                key, position = self.decoder.raw_decode(self.plain, position)
                position = self.skip_space(self.skip_space(position) + 1)
            _, end = self.decoder.raw_decode(self.plain, position)
            found.append(Member(key, member_start, position, end))
            position = self.skip_space(end)
            if self.plain[position] == ",":
                position = self.skip_space(position + 1)
        return found, position

    def change(self, start: int, old: Any, new: Any, depth: int = 0) -> None:
        """Change the value at a position from old to new."""
        if same(old, new):
            return
        if isinstance(old, dict) and isinstance(new, dict):
            members, close = self.members(start)
            # Of a repeated key, the last one counts
            by_key = {member.key: member for member in members}
            for key, member in by_key.items():
                if key in new:
                    self.change(member.value_start, old[key], new[key], depth + 1)
            kept = [member for member in members if member.key in new]
            added = {key: value for key, value in new.items() if key not in old}
        elif isinstance(old, list) and isinstance(new, list):
            members, close = self.members(start)
            indexes = kept_items(old, new) if len(new) < len(old) else None
            if len(new) < len(old) and indexes is None:
                self.replace_value(start, new, depth)
                return
            kept = members if indexes is None else [members[i] for i in indexes]
            if indexes is None:
                for member, value, item in zip(members, old, new, strict=False):
                    self.change(member.value_start, value, item, depth + 1)
            added = new[len(old) :]
        else:
            self.replace_value(start, new, depth)
            return
        self.change_members(start, close, members, kept, self.entries(added, depth + 1))

    def replace_value(self, start: int, new: Any, depth: int) -> None:
        """Write another value at a position."""
        _, end = self.decoder.raw_decode(self.plain, start)
        self.replacements.append((start, end, self.write(new, depth)))

    def entries(self, added: Mapping[str, Any] | list[Any], depth: int) -> list[str]:
        """Write new members of an object or a list."""
        if isinstance(added, Mapping):
            return [
                f"{json.dumps(key, ensure_ascii=False)}{self.separators[1]}"
                f"{self.write(value, depth)}"
                for key, value in added.items()
            ]
        return [self.write(value, depth) for value in added]

    def change_members(
        self,
        start: int,
        close: int,
        members: list[Member],
        kept: list[Member],
        added: list[str],
    ) -> None:
        """Remove members of the object or list at a position, and add others."""
        if not kept:
            if members or added:
                self.replace_members(start, close, members, added)
            return

        end_of_kept = kept[-1].end
        for member, following in itertools.pairwise(members):
            if member not in kept and member.start < end_of_kept:
                self.replacements.append((member.start, following.start, ""))
        if members[-1] is not kept[-1]:
            if not added:
                self.remove_last(kept[-1], members, close)
                return
            self.replacements.append((end_of_kept, members[-1].end, ""))
        if not added:
            return

        before = self.plain[start + 1 : members[0].start]
        glue = self.separators[0]
        if "\n" in before:
            glue = ",\n" + before.rsplit("\n", 1)[1]
        self.add_after(kept[-1], members[-1], close, glue, added)

    def replace_members(
        self, start: int, close: int, members: list[Member], added: list[str]
    ) -> None:
        """Remove all members, if there are any, and add others."""
        first = members[0].start if members else close
        # A comment before the first member may be about the whole object
        kept = self.text[start + 1 : first].rstrip()
        own_lines = bool(kept) or (
            self.indent is not None and (not members or "\n" in self.plain[start:first])
        )
        line = self.line_before(start, close) if own_lines else ""
        before = f"{line}{self.indent or ''}" if own_lines else ""
        glue = f",{before}" if own_lines else self.separators[0]
        body = before + glue.join(added) + line if added else line if kept else ""
        self.replacements.append((start + 1 + len(kept), close, body))

    def remove_last(self, last: Member, members: list[Member], close: int) -> None:
        """Remove all members after the last one that is kept."""
        end = members[-1].end
        removed = members[members.index(last) + 1]
        line_end = self.text.rfind("\n", last.end, removed.start)
        if line_end < 0:
            self.replacements.append((last.end, end, ""))
            return
        # A comment at the end of the line belongs to the member that is kept
        trailing_comma = self.commented.find(",", end, close)
        if trailing_comma < 0:
            comma = self.plain.index(",", last.end)
            self.replacements.append((comma, comma + 1, ""))
        else:
            end = trailing_comma + 1
        self.replacements.append((line_end, end, ""))

    def add_after(
        self,
        last: Member,
        last_removed: Member,
        close: int,
        glue: str,
        added: list[str],
    ) -> None:
        """Add members after the last one that is kept."""
        line_end = self.text.find("\n", last_removed.end, close)
        comment = line_end > 0 and "/" in self.text[last_removed.end : line_end]
        if not comment or "\n" not in glue:
            self.replacements.append((last.end, last.end, glue + glue.join(added)))
            return
        # The comment at the end of the line belongs to the member before
        if "," not in self.commented[last_removed.end : close]:
            self.replacements.append((last.end, last.end, ","))
        position = len(self.text[:line_end].rstrip())
        body = glue.removeprefix(",") + glue.join(added)
        self.replacements.append((position, position, body))

    def line_before(self, start: int, close: int) -> str:
        """Get a line break with the indentation of the line that holds a position."""
        if "\n" in self.plain[start:close]:
            line = self.plain[:close].rsplit("\n", 1)[1]
        else:
            line = self.plain[:start].rsplit("\n", 1)[-1]
        return "\n" + line[: len(line) - len(line.lstrip())]

    def result(self) -> str:
        """Get the text with all replacements made."""
        parts = []
        position = 0
        for start, end, new in sorted(
            self.replacements, key=operator.itemgetter(slice(2))
        ):
            parts += [self.text[position:start], new]
            position = end
        return "".join(parts) + self.text[position:]


def change_json_text(text: str, old: Any, new: Any) -> str:
    """Change JSON text so that it holds other data, and leave the rest as it is.

    Args:
        text: JSON, which may have comments and trailing commas.
        old: The data that the text holds.
        new: The data that it has to hold.

    Raises:
        ValueError: If the data is nested too deeply.
    """
    change = TextChange(text)
    try:
        change.change(change.skip_space(0), old, new)
    except RecursionError as e:
        raise ValueError("JSON is nested too deeply") from e
    return change.result()
