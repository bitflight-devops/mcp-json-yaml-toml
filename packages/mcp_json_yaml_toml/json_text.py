"""Reading JSON with comments and trailing commas."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from typing import Any

from mcp_json_yaml_toml.json_utils import load_json

__all__ = [
    "OutsideJson",
    "decode_json_values",
    "holds_comment",
    "holds_trailing_comma",
    "load_json_with_comments",
    "read_json_with_comments",
    "without_comments",
]

# An unterminated string is matched to the end of its line, which no string crosses, and
# an unterminated comment to the end of the text, so each is scanned only once
STRING = r'"(?:\\.|[^"\\\r\n])*+"?'
LINE_COMMENT = r"//[^\r\n]*"
BLOCK_COMMENT = r"/\*.*?(?:\*/|(?P<unterminated>\Z))"
COMMENT = re.compile(rf"({STRING})|{LINE_COMMENT}|{BLOCK_COMMENT}", re.DOTALL)
# A comma needs an item before it, so the one in "[,]" is left for the parser to refuse
TRAILING_COMMA = re.compile(
    rf"({STRING}|[{{\[][ \t\r\n]*,)|,(?=[ \t\r\n]*[}}\]])", re.DOTALL
)
NOT_LINE_BREAK = re.compile(r"[^\n]")
# Python counts more characters as space, such as U+00A0, which are not JSON
WHITESPACE = " \t\r\n"


def blank(pattern: re.Pattern[str], text: str) -> tuple[str, int | None]:
    """Replace what a pattern finds outside strings with as many spaces.

    A comment that never ends is left, so that the text is not JSON.

    Returns:
        The new text, and the line of the first place that was replaced, if any was.
    """
    first = None

    def replace(match: re.Match[str]) -> str:
        nonlocal first
        if match[1] or match.lastgroup == "unterminated":
            return match[0]
        if first is None:
            first = match.start()
        return NOT_LINE_BREAK.sub(" ", match[0])

    plain = pattern.sub(replace, text)
    return plain, None if first is None else text.count("\n", 0, first) + 1


def without_byte_order_mark(text: str) -> str:
    """Replace a byte order mark with a space."""
    return " " + text[1:] if text.startswith("\ufeff") else text


@dataclass(frozen=True, slots=True)
class OutsideJson:
    """The lines of the first comment and the first trailing comma."""

    comment_line: int | None = None
    comma_line: int | None = None

    def __bool__(self) -> bool:
        """Tell whether the text holds a comment or a trailing comma."""
        return self.comment_line is not None or self.comma_line is not None


def split_json(text: str) -> tuple[str, OutsideJson]:
    """Turn JSON with comments and trailing commas into JSON of the same length."""
    no_comments, comment_line = blank(COMMENT, without_byte_order_mark(text))
    plain, comma_line = blank(TRAILING_COMMA, no_comments)
    return plain, OutsideJson(comment_line, comma_line)


def without_comments(text: str) -> str:
    """Leave out the comments and trailing commas of JSON text, with spaces instead."""
    return split_json(text)[0]


def holds_comment(text: str) -> bool:
    """Tell whether text holds a comment, also if it cannot be parsed."""
    return any(not match[1] for match in COMMENT.finditer(text))


def holds_trailing_comma(text: str) -> bool:
    """Tell whether text holds a trailing comma, also if it cannot be parsed."""
    no_comments, _ = blank(COMMENT, text)
    return any(not match[1] for match in TRAILING_COMMA.finditer(no_comments))


def read_json_with_comments(source: str | bytes) -> tuple[Any, OutsideJson]:
    """Parse JSON that can have comments and trailing commas, and say where they are.

    Raises:
        ValueError: If the source is not valid JSON apart from those.
    """
    text = source if isinstance(source, str) else source.decode()
    try:
        return load_json(text), OutsideJson()
    except ValueError:
        # Only now, because looking for comments in a large file takes long
        plain, outside = split_json(text)
        if plain == text:
            raise
        return load_json(plain), outside


def load_json_with_comments(source: str | bytes) -> Any:
    """Parse JSON text, or UTF-8 bytes, that can have comments and trailing commas.

    Raises:
        ValueError: If the source is not valid JSON apart from those.
    """
    return read_json_with_comments(source)[0]


def decode_json_values(text: str, decoder: json.JSONDecoder | None = None) -> list[Any]:
    """Decode consecutive JSON values, as in JSON Lines and in the output of yq.

    Args:
        text: The JSON text.
        decoder: Decoder to use in place of the standard one.

    Raises:
        json.JSONDecodeError: If the text is not JSON.
    """
    decoder = decoder or json.JSONDecoder()
    values: list[Any] = []
    text = text.rstrip(WHITESPACE)
    position = 0
    while position < len(text):
        if text[position] in WHITESPACE:
            position += 1
            continue
        value, position = decoder.raw_decode(text, position)
        values.append(value)
    return values
