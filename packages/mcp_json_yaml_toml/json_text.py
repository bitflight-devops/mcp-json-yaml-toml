"""Reading JSON with comments and trailing commas."""

from __future__ import annotations

import json
import re
from typing import Any

from mcp_json_yaml_toml.json_utils import load_json

__all__ = ["decode_json_values", "load_json_with_comments", "without_comments"]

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
# Python counts more characters as space, such as U+00A0, which are not JSON
WHITESPACE = " \t\r\n"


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
        plain = without_comments(text)
        if plain == text:
            raise
        return load_json(plain)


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
