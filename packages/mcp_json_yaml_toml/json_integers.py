"""Find an integer in JSON that yq or a client rounds.

yq's JSON reader turns every number into a 64-bit float, so it rounds an integer above
2^53. ``json_lookup`` answers a plain path without yq, and keeps those integers exact.
Any other expression goes to yq, and the result says which integer it may have rounded.

A client that is written in JavaScript, such as Claude Code, turns the numbers of a
response into the same floats. It leaves the digits in a string as they are.
"""

from __future__ import annotations

import re
from typing import Any

from mcp_json_yaml_toml.json_text import BLOCK_COMMENT, LINE_COMMENT, STRING

__all__ = ["first_long_integer", "long_integers_as_text", "shorten_digits"]

MAX_DIGITS = 40
MAX_FLOAT_INTEGER = 2**53
# From 16 digits that start with 9. A fraction, an exponent, or quotes make it no integer.
LONG = r'(?<![\w.+"-])-?(?:9[0-9]{15}|[1-9][0-9]{16,}+)(?![\w.+-])'
# Quick to run, so that the slower search below only runs on text that can hold one
LONG_NUMBER = re.compile(LONG)
# A number used as a key is left as it is, so that yq still refuses the file
LONG_INTEGER = re.compile(
    rf"{STRING}|{LINE_COMMENT}|{BLOCK_COMMENT}"
    rf"|(?P<integer>{LONG})(?!(?:\s|{LINE_COMMENT}|/\*.*?\*/)*+:)",
    re.DOTALL,
)


def first_long_integer(text: str) -> str | None:
    """Return the first integer above 2^53 that JSON text holds as a value.

    The search stops at that integer, so it reads no more of the text than it must.
    """
    if not LONG_NUMBER.search(text):
        return None
    for match in LONG_INTEGER.finditer(text):
        digits = match["integer"]
        if digits is None:
            continue
        # Python refuses to read an integer of more than 4,300 digits
        if len(digits) > MAX_DIGITS or abs(int(digits)) > MAX_FLOAT_INTEGER:
            return digits
    return None


def long_integers_as_text(value: Any) -> Any:
    """Copy a value, with every integer above 2^53 in it as a string."""
    if isinstance(value, dict):
        return {key: long_integers_as_text(item) for key, item in value.items()}
    if isinstance(value, list):
        return [long_integers_as_text(item) for item in value]
    if isinstance(value, int) and abs(value) > MAX_FLOAT_INTEGER:
        return str(value)
    return value


def shorten_digits(digits: str) -> str:
    """Return an integer for a message, cut if it is very long."""
    return digits if len(digits) <= MAX_DIGITS else f"{digits[:MAX_DIGITS]}..."
