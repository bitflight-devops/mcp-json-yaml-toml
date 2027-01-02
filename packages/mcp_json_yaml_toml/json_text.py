"""Reading JSON with comments and trailing commas."""

from __future__ import annotations

import re
from typing import Any

from mcp_json_yaml_toml.json_utils import load_json

__all__ = ["load_json_with_comments"]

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


def blank(pattern: re.Pattern[str], text: str) -> str:
    """Replace what a pattern finds outside strings with as many spaces.

    A comment that never ends is left, so that the text is not JSON.
    """

    def replace(match: re.Match[str]) -> str:
        if match[1] or match.lastgroup == "unterminated":
            return match[0]
        return NOT_LINE_BREAK.sub(" ", match[0])

    return pattern.sub(replace, text)


def without_byte_order_mark(text: str) -> str:
    """Replace a byte order mark with a space."""
    return " " + text[1:] if text.startswith("\ufeff") else text


def load_json_with_comments(source: str | bytes) -> Any:
    """Parse JSON text, or UTF-8 bytes, that can have comments and trailing commas.

    Raises:
        ValueError: If the source is not valid JSON apart from those.
    """
    text = source if isinstance(source, str) else source.decode()
    try:
        return load_json(text)
    except ValueError:
        # Only now, because looking for comments in a large file takes long
        plain = blank(TRAILING_COMMA, blank(COMMENT, without_byte_order_mark(text)))
        if plain == text:
            raise
        return load_json(plain)
