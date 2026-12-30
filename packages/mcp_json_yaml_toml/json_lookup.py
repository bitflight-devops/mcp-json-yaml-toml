"""Answer a plain path on JSON without yq, which keeps every integer exact.

A plain path is keys, quoted keys, indexes, ``[]``, and ``.``, with the brackets that
collect results that ``data`` writes around it. Python's JSON reader keeps an integer of
any size, where yq's makes a 64-bit float of it. Anything this module cannot answer the
same way yq would goes to yq instead, so an error, a file yq reads differently, and a
value Python writes differently all keep yq's answer.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from typing import Any

from mcp_json_yaml_toml.backends.base import FormatType
from mcp_json_yaml_toml.json_text import decode_json_values, without_comments
from mcp_json_yaml_toml.json_utils import (
    ESCAPED_SURROGATE_RE,
    parse_finite_float,
    reject_constant,
    reject_unpaired_surrogates,
)

__all__ = ["LOOKUP_FORMATS", "MAX_INT64", "look_up_path", "plain_path"]

LOOKUP_FORMATS = {FormatType.JSON, FormatType.JSONL}

# yq prints a whole float as an integer while int64 holds it, and in exponent form above
MAX_INT64 = 2**63
# yq escapes these two, which many readers take as the end of a line
LINE_SEPARATORS = {"\u2028": r"\u2028", "\u2029": r"\u2029"}

NAME = r"[A-Za-z_][\w-]*"
# In a quoted key, yq takes * and ? as wildcards, reads two backslashes in a row as one,
# and does not know the escapes \u and \/
TEXT = r'"(?:[^"\\*?\x00-\x1f]|\\["bfnrt]|\\\\(?!\\\\))*"'
# yq looks up [01] and [-0] in a mapping as the keys "01" and "-0"
INDEX = "0|-?[1-9][0-9]{0,18}"
SUBSCRIPT = rf"\[(?:{INDEX}|{TEXT})?\]"
# yq takes .a and .["a"], but its lexer refuses a quoted key behind the dot
STEP = rf"\.{NAME}(?:{SUBSCRIPT})*|\.(?:{SUBSCRIPT})+"
# data asks for [[.a.b]], which collects the results in two brackets
PLAIN_PATH = re.compile(rf"(?P<open>\[*)(?P<path>\.|(?:{STEP})+)(?P<close>\]*)")
# A dot with nothing behind it starts the path, as in .[0]
PART = re.compile(
    rf"\.(?P<name>{NAME})?"
    rf"|(?P<every>\[\])|\[(?P<index>{INDEX})\]|\[(?P<key>{TEXT})\]"
)


class NeedsYQError(Exception):
    """This lookup has no answer that is certainly yq's, so yq must give it."""


@dataclass(frozen=True, slots=True)
class PlainPath:
    """A path that yq would walk, and how often it collects the results.

    Attributes:
        parts: A key, an index, or None for ``[]``, in the order they are walked.
        collect: How many brackets stand around the path.
    """

    parts: tuple[str | int | None, ...]
    collect: int


def read_number(text: str) -> int | float:
    """Read a JSON number as yq writes it, which is a whole float as an integer.

    Raises:
        ValueError: If a 64-bit float cannot hold it, which makes yq refuse the file.
    """
    number = parse_finite_float(text)
    if -MAX_INT64 <= number < MAX_INT64 and number == int(number):
        return int(number)
    return number


def is_index(text: str) -> bool:
    """Check whether text is an index in its usual form, and fits in yq's 64 bits."""
    return re.fullmatch(INDEX, text) is not None and -MAX_INT64 <= int(text) < MAX_INT64


def plain_path(expression: str) -> PlainPath | None:
    """Split an expression into the parts of a path, or return None if it is no path."""
    match = PLAIN_PATH.fullmatch(expression)
    if match is None or len(match["open"]) != len(match["close"]):
        return None
    parts: list[str | int | None] = []
    read = 0
    for part in PART.finditer(match["path"]):
        read += len(part[0])
        if part["index"] is not None:
            if not is_index(part["index"]):
                return None
            parts.append(int(part["index"]))
        elif part["every"] is not None:
            parts.append(None)
        elif part["name"] is not None:
            parts.append(part["name"])
        elif part["key"] is not None:
            parts.append(json.loads(part["key"]))
    if read != len(match["path"]):
        return None
    return PlainPath(tuple(parts), len(match["open"]))


def walk(value: Any, part: str | int | None) -> list[Any]:
    """Return what yq finds at one part of a path.

    A missing key is null, a scalar has nothing behind it, and a list takes only an
    index, while a mapping takes an index as the key that its digits spell.

    Raises:
        NeedsYQError: If yq answers with an error.
    """
    if part is None:
        if isinstance(value, dict):
            return list(value.values())
        return list(value) if isinstance(value, list) else []
    if isinstance(value, dict):
        # An index of a mapping is the key that its digits spell
        return [value.get(part if isinstance(part, str) else str(part))]
    if isinstance(value, list):
        if isinstance(part, str) and not is_index(part):
            # yq reads a key such as "0x1" as an index too, and refuses the others
            raise NeedsYQError
        index = int(part)
        if index < -len(value):
            raise NeedsYQError
        return [value[index]] if index < len(value) else [None]
    if value is None:
        if isinstance(part, int) and part < 0:
            raise NeedsYQError
        return [None]
    return []


def read_object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    """Make the mapping of an object.

    Raises:
        ValueError: If a key repeats, because yq keeps both and a mapping cannot.
    """
    mapping = dict(pairs)
    if len(mapping) != len(pairs):
        raise ValueError("an object holds the same key twice")
    return mapping


def read_json(text: str) -> list[Any]:
    """Read every JSON value in the text, with comments left out if yq needs that too.

    Raises:
        ValueError: If the text is not JSON that yq reads the same way.
    """
    decoder = json.JSONDecoder(
        parse_constant=reject_constant,
        parse_float=read_number,
        object_pairs_hook=read_object,
    )
    try:
        values = decode_json_values(text, decoder)
    except ValueError:
        values = decode_json_values(without_comments(text), decoder)
    if ESCAPED_SURROGATE_RE.search(text):
        # yq reads half of a surrogate pair as the replacement character
        reject_unpaired_surrogates(values)
    return values


def write_json(value: Any, output_format: FormatType) -> str:
    """Write a value the way yq prints it.

    Raises:
        ValueError: If yq would not print it, because the number is not finite or the
            text has half of a surrogate pair, which yq reads as another character.
    """
    if output_format == FormatType.JSONL:
        text = json.dumps(
            value, ensure_ascii=False, allow_nan=False, separators=(",", ":")
        )
    else:
        text = json.dumps(value, ensure_ascii=False, allow_nan=False, indent=2)
    text.encode("utf-8")
    for separator, escape in LINE_SEPARATORS.items():
        text = text.replace(separator, escape)
    return f"{text}\n"


def look_up_path(expression: str, text: str, output_format: FormatType) -> str | None:
    """Return yq's output for a plain path on JSON text, or None if yq must run.

    Only JSON and JSON Lines output is written here. yq writes every other format, and
    its YAML writer is what the formats go through, so they keep its 64-bit integers.
    """
    if output_format not in LOOKUP_FORMATS:
        return None
    path = plain_path(expression)
    if path is None:
        return None
    output = []
    try:
        # yq reads an empty file as one null document, and walks each of several
        for document in read_json(text) or [None]:
            values = [document]
            for part in path.parts:
                values = [found for value in values for found in walk(value, part)]
            for _ in range(path.collect):
                values = [values]
            output.extend(write_json(value, output_format) for value in values)
    except (NeedsYQError, ValueError, RecursionError):
        return None
    return "".join(output)
