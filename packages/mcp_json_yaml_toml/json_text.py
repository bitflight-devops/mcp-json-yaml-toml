"""Editing JSON as text, so that a file keeps its layout and its comments."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from typing import Any

from mcp_json_yaml_toml.json_utils import (
    expand_small_floats,
    parse_finite_float,
    reject_constant,
)
from mcp_json_yaml_toml.key_paths import KeyPath, locate, locate_existing

__all__ = ["delete_json_value", "set_json_value", "without_comments"]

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
        commented: The text without comments, where trailing commas are left.
        plain: The text as JSON. All three have the same length.
        value: The data that the text holds.
    """

    text: str
    commented: str
    plain: str
    value: Any

    @property
    def indent(self) -> str | None:
        """Indentation of one level, or None if the text has only one line."""
        for found in INDENT.finditer(self.plain):
            # A comment before the first item of a line is no indentation
            if self.text.startswith(found[1], found.start(1)):
                return found[1]
        found = INDENT.search(self.text)
        return found[1] if found else None

    @property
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

    def find(self, parts: tuple[str | int, ...]) -> tuple[Any, int]:
        """Get the value that parts lead to, and where it starts."""
        value = self.value
        start = skip_space(self.plain, 0)
        for part in parts:
            members, _ = self.members(start)
            value = value[part]
            # Of a repeated key, the last one counts
            start = next(m.value_start for m in reversed(members) if m.key == part)
        return value, start

    def end_of_line(self, position: int) -> int:
        """Get the line's end if only a comma and comments follow. Or the position."""
        match = REST_OF_LINE.match(self.text, position)
        return match.end() if match else position

    def new_line(self, position: int) -> str:
        """Get a line break with the indentation of the line that a position is in."""
        line = self.text[self.text.rfind("\n", 0, position) + 1 : position]
        return "\n" + line[: len(line) - len(line.lstrip(" \t"))]

    def write(self, value: Any, new_line: str | None) -> str:
        """Write a value in the layout of the text, in one line if new_line is None."""
        if self.indent is None or new_line is None:
            written = json.dumps(value, ensure_ascii=False, separators=self.separators)
        else:
            written = json.dumps(value, ensure_ascii=False, indent=self.indent)
            written = written.replace("\n", new_line)
        return expand_small_floats(written)

    def replace(self, start: int, end: int, new: str) -> str:
        """Get the text with other text in place of a part."""
        return self.text[:start] + new + self.text[end:]

    def with_root(self, value: Any) -> str:
        """Get the text with another value."""
        start = skip_space(self.plain, 0)
        _, end = DECODER.raw_decode(self.plain, start)
        return self.replace(start, end, self.write(value, self.new_line(start)))

    def with_member(self, start: int, key: str | int, value: Any) -> str:
        """Get the text with a member of an object or list set to a value."""
        members, close = self.members(start)
        if not members:
            return self.with_first_member(start, close, key, value)
        first = members[0].start
        new_line = self.new_line(first) if "\n" in self.text[start:first] else None
        for member in reversed(members):
            if member.key == key:
                old = self.text[member.value_start : member.end]
                if old[0] in "{[" and len(old) > len("{}") and "\n" not in old:
                    new_line = None
                written = self.write(value, new_line)
                return self.replace(member.value_start, member.end, written)

        added = self.write_member(key, value, new_line)
        last = members[-1].end
        if new_line is None:
            return self.replace(last, last, self.separators[0] + added)
        # A comment at the end of the line belongs to the member before
        end = self.end_of_line(last)
        rest = self.text[last:end]
        if "," in self.commented[last:end]:
            return self.replace(last, end, f"{rest}{new_line}{added},")
        return self.replace(last, end, f",{rest}{new_line}{added}")

    def with_first_member(
        self, start: int, close: int, key: str | int, value: Any
    ) -> str:
        """Get the text with a member in an empty object or list."""
        comments = self.text[start + 1 : close].rstrip()
        if self.indent is None and "\n" not in self.text[start:close]:
            added = self.write_member(key, value, None)
            return self.replace(start + 1, close, comments + added)
        outer = self.new_line(close if "\n" in self.text[start:close] else start)
        new_line = outer + (self.indent or "")
        added = self.write_member(key, value, new_line)
        return self.replace(start + 1, close, f"{comments}{new_line}{added}{outer}")

    def write_member(self, key: str | int, value: Any, new_line: str | None) -> str:
        """Write an item, or a key with its value."""
        written = self.write(value, new_line)
        if isinstance(key, int):
            return written
        name = json.dumps(key, ensure_ascii=False)
        return f"{name}{self.separators[1]}{written}"

    def without_member(self, start: int, key: str | int) -> str:
        """Get the text without the last member of an object or list that has a key.

        Comments on the member's own line go with it. Those above it, and those between
        it and a comma on a later line, stay, because they can be about others.
        """
        members, close = self.members(start)
        index = max(i for i, member in enumerate(members) if member.key == key)
        member = members[index]
        end = self.end_of_line(member.end)
        comma = self.commented.find(",", member.end, close)
        comma_is_below = comma > end and self.text[end] == "\n"
        if comma_is_below:
            rest = self.text[end:comma] + self.text[comma + 1 :].lstrip(" \t")
        else:
            rest = self.text[max(end, comma + 1) :]
        if index + 1 == len(members):
            after = rest[: len(rest) - (len(self.text) - close)]
            return self.without_last_member(start, members, close, after, comma)

        if index == 0:
            return self.text[: member.start] + rest.lstrip()
        if comma_is_below:
            # The comma before the member goes, and the one below it stays
            before = self.without_comma_after(members[index - 1])[: member.start - 1]
            return before.rstrip() + self.text[end:]
        shares_line = "\n" not in self.text[members[index - 1].end : member.start]
        if shares_line and self.text[end] == "\n":
            return self.text[: member.start].rstrip() + self.text[end:]
        return self.text[: member.start] + rest.lstrip()

    def without_last_member(
        self, start: int, members: list[Member], close: int, after: str, comma: int
    ) -> str:
        """Get the text without the last member of an object or list.

        Args:
            start: Where the object or list starts.
            members: Its members.
            close: Where it closes.
            after: What stays between the member and the end.
            comma: Position of the comma after the member, or -1.
        """
        member = members[-1]
        before = self.text[start + 1 : member.start].rstrip()
        if comma < 0 and len(members) > 1:
            text = self.without_comma_after(members[-2])
            before = text[start + 1 : member.start - 1].rstrip()
        if not before and not after.strip():
            return self.replace(start + 1, close, "")
        on_own_line = "\n" in self.text[start + 1 + len(before) : member.start]
        if on_own_line and not after.lstrip(" \t").startswith("\n"):
            after = self.new_line(start) + after.lstrip(" \t")
        return self.replace(start + 1, close, before + after)

    def without_comma_after(self, member: Member) -> str:
        """Get the text without the comma that follows a member."""
        comma = self.commented.index(",", member.end)
        return self.replace(comma, comma + 1, "")


def skip_space(text: str, position: int) -> int:
    """Get the position of the next character that is not a space."""
    match = SPACE.match(text, position)
    return match.end() if match else position


def read_documents(text: str) -> list[Document]:
    """Split JSON text into its documents. A file usually has only one.

    Raises:
        ValueError: If it is not JSON, also without comments and trailing commas.
    """
    commented = plain = without_byte_order_mark(text)
    try:
        values = read_values(plain)
    except ValueError:
        commented = blank(COMMENT, commented)
        plain = blank(TRAILING_COMMA, commented)
        values = read_values(plain)
    starts = [0, *(end for _, end in values[:-1])]
    ends = [*starts[1:], len(text)]
    return [
        Document(text[start:end], commented[start:end], plain[start:end], value)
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


def in_new_containers(parts: tuple[str | int, ...], value: Any) -> Any:
    """Get a value in a new container for each part."""
    for part in reversed(parts):
        value = [value] if isinstance(part, int) else {part: value}
    return value


def set_in_document(document: Document, key_path: KeyPath, value: Any) -> str:
    """Get the text of a document after a set."""
    location = locate(document.value, key_path)
    parts = location.found + location.missing
    depth = min(len(location.found), len(parts) - 1)
    container, start = document.find(parts[:depth])
    if container is None:
        # A null has no members, so all of it is replaced
        if depth == 0:
            value = in_new_containers(parts, value)
            return check_edit(document.with_root(value), value)
        depth -= 1
        container, start = document.find(parts[:depth])
    name = parts[depth]
    value = in_new_containers(parts[depth + 1 :], value)
    text = document.with_member(start, name, value)
    if isinstance(container, list) and name == len(container):
        container.append(value)
    else:
        container[name] = value
    return check_edit(text, document.value)


def delete_in_document(document: Document, found: tuple[str | int, ...]) -> str:
    """Get the text of a document after a delete."""
    *parents, name = found
    container, start = document.find(tuple(parents))
    text = document.without_member(start, name)
    if isinstance(name, str):
        while name in (again := read_documents(text)[0]).find(tuple(parents))[0]:
            text = again.without_member(again.find(tuple(parents))[1], name)
    del container[name]
    return check_edit(text, document.value)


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
            parts.append(delete_in_document(document, found))
    if len(errors) == len(documents):
        raise errors[0] if errors else KeyError(f"'{key_path.text}' not found")
    return "".join(parts)
