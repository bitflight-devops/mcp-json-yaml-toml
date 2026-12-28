"""JSON reading and writing shared by the tools.

The standard library reads and writes some text that is not JSON, such as ``NaN``,
and strings that cannot be stored as UTF-8. These functions raise ValueError instead.
"""

from __future__ import annotations

import json
import math
import re
from decimal import Decimal
from typing import Any, NoReturn

# For values to store: yq needs seconds to write 1,000 levels, and Python cannot
# recurse much deeper. Files that are already deeper stay readable.
MAX_NESTING = 300

ESCAPED_SURROGATE_RE = re.compile(r"\\u[dD][89a-fA-F]")

STRING_OR_SMALL_FLOAT_RE = re.compile(
    r'"(?:\\.|[^"\\])*+"|(?P<small_float>-?\d(?:\.\d+)?e-05)'
)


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


def reject_deep_nesting(value: Any) -> None:
    """Reject lists and mappings nested deeper than MAX_NESTING.

    Raises:
        ValueError: If the value is nested too deeply.
    """
    level = [value]
    for _ in range(MAX_NESTING):
        level = [
            child
            for parent in level
            if isinstance(parent, dict | list)
            for child in (parent.values() if isinstance(parent, dict) else parent)
            if isinstance(child, dict | list)
        ]
        if not level:
            return
    raise ValueError(f"JSON is nested more than {MAX_NESTING} levels deep")


def load_json(source: str | bytes) -> Any:
    """Parse JSON text, or bytes that hold UTF-8 without a byte order mark.

    Raises:
        ValueError: If the source is not valid JSON or is nested too deeply.
    """
    text = source if isinstance(source, str) else source.decode()
    try:
        value = json.loads(
            text, parse_constant=reject_constant, parse_float=parse_finite_float
        )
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


def expand_small_floats(json_text: str) -> str:
    """Write numbers such as ``5e-05`` in JSON text as ``0.00005``.

    YAML 1.1 readers such as PyYAML take ``5e-05`` for a string.
    """
    return STRING_OR_SMALL_FLOAT_RE.sub(
        lambda match: (
            format(Decimal(match["small_float"]), "f")
            if match["small_float"]
            else match[0]
        ),
        json_text,
    )
