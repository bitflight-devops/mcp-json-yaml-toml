"""Reading JSON with comments and trailing commas."""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

from mcp_json_yaml_toml.json_utils import load_json

__all__ = [
    "OutsideJson",
    "load_json_with_comments",
    "read_json_with_comments",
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
class OutsideJson:
    """Where text first holds what the JSON standard has not.

    Attributes:
        comment_line: The line that the first comment starts on, or 0 for none.
        comma_line: The line that the first trailing comma stands on, or 0 for none.
    """

    comment_line: int = 0
    comma_line: int = 0

    def __bool__(self) -> bool:
        """Tell whether the text holds a comment or a trailing comma."""
        return bool(self.comment_line or self.comma_line)


def line_of(text: str, position: int) -> int:
    """Count the lines of the text up to a position, from 1. Zero for no position."""
    return 0 if position < 0 else text.count("\n", 0, position) + 1


def outside_strings(pattern: re.Pattern[str], text: str) -> int:
    """Find where a pattern first matches outside a string, or -1 if it does not."""
    return next((match.start() for match in pattern.finditer(text) if not match[1]), -1)


def read_json_with_comments(source: str | bytes) -> tuple[Any, OutsideJson]:
    """Parse JSON that can have comments and trailing commas, and say where they are.

    Text that the standard allows is not searched, because a comment or a trailing
    comma keeps text from parsing.

    Raises:
        ValueError: If the source is not valid JSON apart from those.
    """
    text = source if isinstance(source, str) else source.decode()
    try:
        return load_json(text), OutsideJson()
    except ValueError:
        # Only now, because looking for comments in a large file takes long
        start = without_byte_order_mark(text)
        no_comments = blank(COMMENT, start)
        plain = blank(TRAILING_COMMA, no_comments)
        if plain == text:
            raise
        data = load_json(plain)
    return data, OutsideJson(
        line_of(start, outside_strings(COMMENT, start)),
        line_of(no_comments, outside_strings(TRAILING_COMMA, no_comments)),
    )


def load_json_with_comments(source: str | bytes) -> Any:
    """Parse JSON text, or UTF-8 bytes, that can have comments and trailing commas.

    Raises:
        ValueError: If the source is not valid JSON apart from those.
    """
    return read_json_with_comments(source)[0]
