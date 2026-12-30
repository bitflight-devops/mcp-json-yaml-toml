"""Keep integers above 2^53 exact in JSON that yq reads.

yq's JSON reader turns every number into a 64-bit float. So these integers are given to
yq as marked strings, and are turned back into numbers afterwards.
"""

from __future__ import annotations

import re
import secrets
from dataclasses import dataclass

from mcp_json_yaml_toml.backends.base import FormatType
from mcp_json_yaml_toml.json_text import BLOCK_COMMENT, LINE_COMMENT, STRING

__all__ = ["MarkedJson", "first_long_integer", "is_path_expression", "mark_integers"]

MAX_FLOAT_INTEGER = 2**53
# From 16 digits that start with 9. A fraction, an exponent, or quotes make it no integer.
LONG = r'(?<![\w.+"-])-?(?:9[0-9]{15}|[1-9][0-9]{16,999})(?![\w.+-])'
# Quick to run, so that the slower search below only runs on text that can hold one
LONG_NUMBER = re.compile(LONG)
# A number used as a key is left as it is, so that yq still refuses the file
LONG_INTEGER = re.compile(
    rf"{STRING}|{LINE_COMMENT}|{BLOCK_COMMENT}"
    rf"|(?P<integer>{LONG})(?!(?:\s|{LINE_COMMENT}|/\*.*?\*/)*+:)",
    re.DOTALL,
)

# yq reads the expression from this variable of its process
EXPRESSION_VARIABLE = "MCP_YQ_EXPRESSION"

NAME = r'"(?:[^"\\*?]|\\["\\])*"'
PATH = re.compile(
    rf"\[*(?:\.(?:[A-Za-z_][\w-]*|{NAME})?(?:\[(?:-?[0-9]+|{NAME})?\])*)+\]*"
)


@dataclass(frozen=True, slots=True)
class MarkedJson:
    """JSON text in which the integers above 2^53 are marked strings.

    Attributes:
        text: The text for yq.
        expression: The expression for that text.
        variables: The environment variables that this expression reads.
        mark: What each marked string starts with.
        first: The first integer above 2^53.
        rounded: The first integer that is not marked, because yq has to round it.
        is_path: Whether the expression only finds values.
    """

    text: str
    expression: str
    variables: dict[str, str]
    mark: str
    first: str
    rounded: str | None
    is_path: bool

    def restore(self, output: str, output_format: FormatType) -> str:
        """Turn the marked strings that a path found into integers."""
        # In XML, the quotes belong to an attribute
        quote = "" if output_format == FormatType.XML else '"?'
        return re.sub(rf"{quote}{self.mark}(-?[0-9]+){quote}", r"\1", output)


def is_path_expression(expression: str) -> bool:
    """Tell whether an expression only finds values, and changes none of them."""
    return PATH.fullmatch(expression) is not None


def first_long_integer(text: str) -> str | None:
    """Return the first integer above 2^53 that JSON text holds as a value.

    The search stops at that integer, so it reads no more of the text than it must.
    """
    if not LONG_NUMBER.search(text):
        return None
    for match in LONG_INTEGER.finditer(text):
        digits = match["integer"]
        if digits is not None and abs(int(digits)) > MAX_FLOAT_INTEGER:
            return digits
    return None


def mark_integers(text: str, expression: str) -> MarkedJson | None:
    """Mark the integers above 2^53, or return None if there are none.

    A path only finds values, so they can stay marked until yq is done, whatever their
    size. Any other expression needs numbers, and yq has exact ones up to 64 bits.
    """
    if not LONG_NUMBER.search(text):
        return None
    # Random, because the text can have any fixed mark, also in escaped form
    mark = f"i{secrets.token_hex(4)}:"
    is_path = is_path_expression(expression)
    first = rounded = None

    def replace(match: re.Match[str]) -> str:
        nonlocal first, rounded
        digits = match["integer"]
        if digits is None or abs(int(digits)) <= MAX_FLOAT_INTEGER:
            return match[0]
        first = first or digits
        if not is_path and not -(2**63) <= int(digits) < 2**63:
            rounded = rounded or digits
            return digits
        return f'"{mark}{digits}"'

    marked = LONG_INTEGER.sub(replace, text)
    if first is None:
        return None
    variables = {}
    if not is_path:
        restore = f'(.. | select(. == "{mark}*")) |= (sub("^{mark}", "") | to_number)'
        # Behind a plain pipe, yq gives max, min and first the text before it as input
        variables[EXPRESSION_VARIABLE] = expression
        expression = f"{restore} | eval(strenv({EXPRESSION_VARIABLE}))"
    return MarkedJson(marked, expression, variables, mark, first, rounded, is_path)
