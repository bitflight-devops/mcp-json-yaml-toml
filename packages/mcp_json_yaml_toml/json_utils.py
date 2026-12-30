"""JSON reading and writing shared by the tools.

The standard library reads and writes some text that is not JSON, such as ``NaN``,
and strings that cannot be stored as UTF-8. These functions raise ValueError instead.
"""

from __future__ import annotations

import json
import math
import re
from typing import Any, NoReturn

ESCAPED_SURROGATE_RE = re.compile(r"\\u[dD][89a-fA-F]")


def reject_constant(name: str) -> NoReturn:
    """Reject the NaN and Infinity literals."""
    raise ValueError(f"{name} is not valid JSON")


def parse_finite_float(text: str) -> float:
    """Convert a JSON number that has a fraction or an exponent."""
    number = float(text)
    if math.isinf(number):
        raise ValueError("Number is too large for a 64-bit float")
    return number


def reject_unpaired_surrogates(value: Any) -> None:
    """Reject strings that UTF-8 cannot store.

    Raises:
        ValueError: If a string holds half of a surrogate pair.
    """
    json.dumps(value, ensure_ascii=False).encode()


# Shared, because a JSON Lines file calls load_json for each of its lines
DECODER = json.JSONDecoder(
    parse_constant=reject_constant, parse_float=parse_finite_float
)


def load_json(source: str | bytes) -> Any:
    """Parse JSON text, or bytes that hold UTF-8 without a byte order mark.

    Raises:
        ValueError: If the source is not valid JSON or is nested too deeply.
    """
    text = source if isinstance(source, str) else source.decode()
    try:
        # For a byte order mark, json.loads has an error of its own
        value = (json.loads if text.startswith("\ufeff") else DECODER.decode)(text)
        if ESCAPED_SURROGATE_RE.search(text):
            reject_unpaired_surrogates(value)
    except RecursionError as e:
        raise ValueError("JSON is nested too deeply") from e
    return value


def dump_json(value: Any, *, indent: int | None = None) -> str:
    """Serialize a value as JSON, without spaces unless an indent is given.

    Raises:
        TypeError: If the value holds a type that JSON cannot represent.
        ValueError: If the value holds NaN or infinity, or is nested too deeply.
    """
    separators = (",", ":") if indent is None else None
    try:
        return json.dumps(
            value,
            ensure_ascii=False,
            allow_nan=False,
            indent=indent,
            separators=separators,
        )
    except RecursionError as e:
        raise ValueError("Data is nested too deeply to write as JSON") from e
