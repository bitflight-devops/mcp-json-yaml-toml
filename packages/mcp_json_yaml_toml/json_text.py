"""Editing JSON as text, so that a file keeps its layout and its comments."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from functools import cached_property
from typing import Any

from mcp_json_yaml_toml.data_edits import (
    Edits,
    apply_edits,
    in_new_containers,
    set_edits,
)
from mcp_json_yaml_toml.json_utils import (
    expand_small_floats,
    parse_finite_float,
    reject_constant,
)
from mcp_json_yaml_toml.key_paths import KeyPath, locate, locate_existing

__all__ = [
    "delete_json_value",
    "edit_document",
    "read_documents",
    "replace_document",
    "set_json_value",
    "without_comments",
]

# An unterminated string or comment is matched to the end, so it is scanned only once
STRING = r'"(?:\\.|[^"\\])*+"?'
LINE_COMMENT = r"//[^\r\n]*"
BLOCK_COMMENT = r"/\*.*?(?:\*/|(?P<unterminated>\Z))"
COMMENT = re.compile(rf"({STRING})|{LINE_COMMENT}|{BLOCK_COMMENT}", re.DOTALL)
# A comma needs an item before it, so the one in "[,]" is left for the parser to refuse
TRAILING_COMMA = re.compile(
    rf"({STRING}|[{{\[][ \t\r\n]*,)|,(?=[ \t\r\n]*[}}\]])", re.DOTALL
)
NOT_LINE_BREAK = re.compile(r"[^\n]")
SPACE = re.compile(r"[ \t\r\n]*")
REST_OF_LINE = re.compile(
    rf"(?:[ \t]|,|{LINE_COMMENT}|{BLOCK_COMMENT})*+(?=\n)", re.DOTALL
)
INDENT = re.compile(r"\n([ \t]+)\S")
DECODER = json.JSONDecoder(
    parse_constant=reject_constant, parse_float=parse_finite_float
)

# How much of the text is read to see whether it has spaces after colons
SAMPLE_CHARS = 5000


def blank(pattern: re.Pattern[str], text: str) -> str:
    """Replace what a pattern finds outside strings with as many spaces.

    A comment that never ends is left, so that the text is not JSON.
    """
    return pattern.sub(
        lambda match: (
            match[0]
            if match[1] or match.lastgroup == "unterminated"
            else NOT_LINE_BREAK.sub(" ", match[0])
        ),
        text,
    )


def without_byte_order_mark(text: str) -> str:
    """Replace a byte order mark with a space."""
    return " " + text[1:] if text.startswith("\ufeff") else text


def without_comments(text: str) -> str:
    """Turn JSON with comments and trailing commas into JSON of the same length."""
    return blank(TRAILING_COMMA, blank(COMMENT, without_byte_order_mark(text)))


@dataclass(frozen=True, slots=True)
class Member:
    """Where an item, or a key with its value, stands in the text."""

    key: str | int
    start: int
    value_start: int
    end: int


@dataclass(frozen=True)
class Document:
    """One JSON value, with the text around it.

    Attributes:
        text: The text as it is in the file.
        plain: The text as JSON, which has the same length.
        value: The data that the text holds.
    """

    text: str
    plain: str
    value: Any

    @cached_property
    def indent(self) -> str | None:
        """Indentation of one level, or None if the text has only one line."""
        for found in INDENT.finditer(self.plain):
            # A comment before the first item of a line is no indentation
            if self.text.startswith(found[1], found.start(1)):
                return found[1]
        found = INDENT.search(self.text)
        return found[1] if found else None

    @cached_property
    def separators(self) -> tuple[str, str]:
        """What the text has between items, and after a key."""
        compact = self.indent is None and '": ' not in self.plain[:SAMPLE_CHARS]
        return (",", ":") if compact else (", ", ": ")

    def members(self, start: int) -> tuple[list[Member], int]:
        """Find the members of the object or list at a position, and where it closes."""
        is_object = self.plain[start] == "{"
        found: list[Member] = []
        position = skip_space(self.plain, start + 1)
        while self.plain[position] not in "}]":
            member_start = position
            key: str | int = len(found)
            if is_object:
                key, position = DECODER.raw_decode(self.plain, position)
                position = skip_space(self.plain, position)
                position = skip_space(self.plain, position + 1)
            _, end = DECODER.raw_decode(self.plain, position)
            found.append(Member(key, member_start, position, end))
            position = skip_space(self.plain, end)
            if self.plain[position] == ",":
                position = skip_space(self.plain, position + 1)
        return found, position

    def new_line(self, position: int) -> str:
        """Get a line break with the indentation of the line that a position is in."""
        return last_line_break(
            self.text[self.text.rfind("\n", 0, position) + 1 : position]
        )

    def write(self, value: Any, new_line: str | None) -> str:
        """Write a value in the layout of the text, in one line if new_line is None."""
        if self.indent is None or new_line is None:
            written = json.dumps(value, ensure_ascii=False, separators=self.separators)
        else:
            written = json.dumps(value, ensure_ascii=False, indent=self.indent)
            written = written.replace("\n", new_line)
        return expand_small_floats(written)

    def with_root(self, value: Any) -> str:
        """Get the text with another value."""
        start = skip_space(self.plain, 0)
        _, end = DECODER.raw_decode(self.plain, start)
        written = self.write(value, self.new_line(start))
        return self.text[:start] + written + self.text[end:]

    def with_edits(self, edits: Edits) -> str:
        """Get the text after edits inside its value."""
        start = skip_space(self.plain, 0)
        edited, end = self.edit_container(start, edits)
        return self.text[:start] + edited + self.text[end:]

    def edit_container(self, start: int, edits: Edits) -> tuple[str, int]:
        """Get the new text of the object or list at a position, and its old end."""
        members, close = self.members(start)
        is_object = self.plain[start] == "{"
        starts = [*(member.start for member in members), close]
        gap = self.text[start + 1 : starts[0]]
        new_line = self.new_line(starts[0]) if members and "\n" in gap else None
        items = Items(self, start, new_line, gap)
        # Of a repeated key, the last one counts
        last = {member.key: index for index, member in enumerate(members)}
        added = {} if is_object else edits.added_before()
        for index, member in enumerate(members):
            for value in added.get(index, ()):
                items.add(index, value, has_next=True)
            after = self.text[member.end : starts[index + 1]]
            if member.key in edits.removed:
                items.remove(after, has_next=index + 1 < len(members))
                continue
            text = self.text[member.start : member.value_start]
            if index == last[member.key] and member.key in edits.inside:
                text += self.edit_container(
                    member.value_start, edits.inside[member.key]
                )[0]
            elif index == last[member.key] and member.key in edits.replaced:
                old = self.text[member.value_start : member.end]
                is_one_line = old[0] in "{[" and len(old) > len("{}")
                text += self.write(
                    edits.replaced[member.key],
                    None if is_one_line and "\n" not in old else new_line,
                )
            else:
                text = self.text[member.start : member.end]
            items.keep(text, after)
        for key, value in edits.added:
            if is_object or key == len(members):
                items.add(key, value, has_next=False)
        text = "".join([self.text[start], *items.parts, items.gap, self.text[close]])
        return text, close + 1

    def write_member(self, key: str | int, value: Any, new_line: str | None) -> str:
        """Write an item, or a key with its value."""
        written = self.write(value, new_line)
        if isinstance(key, int):
            return written
        name = json.dumps(key, ensure_ascii=False)
        return f"{name}{self.separators[1]}{written}"


@dataclass
class Items:
    """The text inside an object or list while it is edited, from left to right.

    A gap is the text between two members, or between one and a bracket. It holds the
    comma, the comments and the line breaks.

    Attributes:
        document: The text around it.
        start: Where the object or list starts.
        new_line: The line break before each member, or None if they share a line.
        gap: The gap that comes next.
        parts: The text before that gap, which ends with a member if there is any.
    """

    document: Document
    start: int
    new_line: str | None
    gap: str
    parts: list[str] = field(default_factory=list)

    def keep(self, member: str, after: str) -> None:
        """Take over a member, and the gap after it."""
        self.parts += [self.gap, member]
        self.gap = after

    def add(self, key: str | int, value: Any, *, has_next: bool) -> None:
        """Put a new member into the gap."""
        separator = self.document.separators[0]
        if not self.parts and not has_next:
            self.add_only(key, value)
            return
        added = self.document.write_member(key, value, self.new_line)
        if not self.parts:
            comma = separator if self.new_line is None else f",{self.new_line}"
            self.keep(added, comma)
            return
        if self.new_line is None:
            self.parts += [separator, added]
            return
        # A comment at the end of the line belongs to the member before
        end = end_of_line(self.gap)
        rest, after = self.gap[:end], self.gap[end:]
        if find_comma(rest) >= 0:
            self.parts += [f"{rest}{self.new_line}", added]
            self.gap = f",{after}"
        else:
            self.parts += [f",{rest}{self.new_line}", added]
            self.gap = after

    def add_only(self, key: str | int, value: Any) -> None:
        """Put a member into an empty object or list."""
        comments = self.gap.rstrip()
        document = self.document
        if document.indent is None and "\n" not in self.gap:
            added = document.write_member(key, value, None)
            self.parts, self.gap = [comments, added], ""
            return
        outer = (
            last_line_break(self.gap)
            if "\n" in self.gap
            else document.new_line(self.start)
        )
        self.new_line = outer + (document.indent or "")
        added = document.write_member(key, value, self.new_line)
        self.parts, self.gap = [f"{comments}{self.new_line}", added], outer

    def remove(self, after: str, *, has_next: bool) -> None:
        """Leave out the member after the gap, and join the gap with the one after it.

        Comments on the member's own line go with it. Those above it, and those between
        it and a comma on a later line, stay, because they can be about others.
        """
        end = end_of_line(after)
        comma = find_comma(after)
        ends_line = after[end : end + 1] == "\n"
        comma_is_below = comma > end and ends_line
        rest = after[max(end, comma + 1) :]
        if comma_is_below:
            rest = after[end:comma] + after[comma + 1 :].lstrip(" \t")
        if not has_next:
            self.remove_last(rest, has_comma=comma >= 0)
        elif self.parts and comma_is_below:
            # The comma before the member goes, and the one below it stays
            self.gap = without_comma(self.gap).rstrip() + after[end:]
        elif self.parts and "\n" not in self.gap and ends_line:
            self.gap = self.gap.rstrip() + after[end:]
        else:
            self.gap += rest.lstrip()

    def remove_last(self, rest: str, *, has_comma: bool) -> None:
        """Leave out the last member. ``rest`` is what stays of the gap after it."""
        before = self.gap.rstrip()
        if self.parts and not has_comma:
            before = without_comma(self.gap).rstrip()
        if not self.parts and not before and not rest.strip():
            self.gap = ""
            return
        on_own_line = "\n" in self.gap[len(before) :]
        if on_own_line and not rest.lstrip(" \t").startswith("\n"):
            rest = self.document.new_line(self.start) + rest.lstrip(" \t")
        self.gap = before + rest


def end_of_line(gap: str) -> int:
    """Get where the line ends if only a comma and comments come before that, or 0."""
    match = REST_OF_LINE.match(gap)
    return match.end() if match else 0


def last_line_break(text: str) -> str:
    """Get a line break with the indentation of the last line of a text."""
    line = text[text.rfind("\n") + 1 :]
    return "\n" + line[: len(line) - len(line.lstrip(" \t"))]


def find_comma(gap: str) -> int:
    """Get the position of the comma in a gap, or -1. Those in comments do not count."""
    return blank(COMMENT, gap).find(",")


def without_comma(gap: str) -> str:
    """Get a gap without its comma."""
    comma = find_comma(gap)
    return gap[:comma] + gap[comma + 1 :]


def skip_space(text: str, position: int) -> int:
    """Get the position of the next character that is not a space."""
    match = SPACE.match(text, position)
    return match.end() if match else position


def read_documents(text: str) -> list[Document]:
    """Split JSON text into its documents. A file usually has only one.

    Raises:
        ValueError: If it is not JSON, also without comments and trailing commas.
    """
    plain = without_byte_order_mark(text)
    try:
        values = read_values(plain)
    except ValueError:
        plain = without_comments(text)
        values = read_values(plain)
    starts = [0, *(end for _, end in values[:-1])]
    ends = [*starts[1:], len(text)]
    return [
        Document(text[start:end], plain[start:end], value)
        for start, end, (value, _) in zip(starts, ends, values, strict=False)
    ]


def read_values(plain: str) -> list[tuple[Any, int]]:
    """Read the values in JSON text, and where each one ends."""
    values = []
    position = skip_space(plain, 0)
    while position < len(plain):
        try:
            value, end = DECODER.raw_decode(plain, position)
        except RecursionError as e:
            raise ValueError("JSON is nested too deeply") from e
        values.append((value, end))
        position = skip_space(plain, end)
    return values


def check_edit(text: str, expected: Any) -> str:
    """Return edited text if it holds the expected data. Comments are not compared.

    Raises:
        ValueError: If it does not.
    """
    documents = read_documents(text)
    if len(documents) != 1 or json.dumps(documents[0].value) != json.dumps(expected):
        raise ValueError("The file has a layout that this edit cannot keep")
    return text


def edit_document(document: Document, edits: Edits) -> tuple[str, Any]:
    """Get the text and the data of a document after edits."""
    value = apply_edits(document.value, edits)
    return check_edit(document.with_edits(edits), value), value


def replace_document(document: Document, value: Any) -> tuple[str, Any]:
    """Get the text and the data of a document with another value."""
    return check_edit(document.with_root(value), value), value


def set_in_document(document: Document, key_path: KeyPath, value: Any) -> str:
    """Get the text of a document after a set."""
    location = locate(document.value, key_path)
    edits = set_edits(document.value, location, value)
    if edits is None:
        new = in_new_containers(location.found + location.missing, value)
        return replace_document(document, new)[0]
    return edit_document(document, edits)[0]


def set_json_value(text: str, key_path: KeyPath, value: Any) -> str:
    """Set a value in JSON text, and leave the rest of the text as it is.

    Args:
        text: JSON, which may have comments and trailing commas.
        key_path: Where to set the value. Missing parents are created.
        value: The new value.

    Raises:
        KeyError: If a list has no such position, not even as the next one.
        TypeError: If the path goes through a value.
        ValueError: If the text is not JSON, or the path names the whole file.
    """
    documents = read_documents(text)
    if not documents:
        comments = f"{text.rstrip()}\n" if text.strip() else ""
        new = in_new_containers(locate(None, key_path).missing, value)
        written = expand_small_floats(json.dumps(new, ensure_ascii=False, indent=2))
        return check_edit(f"{comments}{written}\n", new)
    return "".join(set_in_document(each, key_path, value) for each in documents)


def delete_json_value(text: str, key_path: KeyPath) -> str:
    """Delete a value from JSON text, and leave the rest of the text as it is.

    Raises:
        KeyError: If no document has the value.
        TypeError: If the path goes through a value, and no document has the value.
        ValueError: If the text is not JSON, or the path names the whole file.
    """
    parts: list[str] = []
    errors: list[Exception] = []
    documents = read_documents(text)
    for document in documents:
        try:
            found = locate_existing(document.value, key_path)
        except (KeyError, TypeError) as e:
            errors.append(e)
            parts.append(document.text)
        else:
            edits = Edits(removed={found[-1]}).within(found[:-1])
            parts.append(edit_document(document, edits)[0])
    if len(errors) == len(documents):
        raise errors[0] if errors else KeyError(f"'{key_path.text}' not found")
    return "".join(parts)
