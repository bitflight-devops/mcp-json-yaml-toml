"""Outline of a data structure: each path once, however large the data is."""

from __future__ import annotations

import re
from collections import Counter, defaultdict
from typing import TYPE_CHECKING, Any

from mcp_json_yaml_toml.json_utils import dump_json

if TYPE_CHECKING:
    from collections.abc import Iterator

__all__ = ["outline"]

PLAIN_KEY = re.compile(r"[A-Za-z_][\w-]*")

# Paths that can lead to a credential. Their values stay out of the outline.
SECRET = re.compile(
    r"env|token|secret|passw|auth(?!ors?\b)|key|credential|header|cookie|\bpin\b",
    re.IGNORECASE,
)

MAX_NAMES = 6
MAX_VALUES = 6
MAX_VALUE_CHARS = 40

# More keys than this with values of one type are entries of a collection
MAX_FIELDS = 20

TYPE_NAMES = {
    dict: "object",
    list: "list",
    str: "string",
    bool: "boolean",
    int: "number",
    float: "number",
    type(None): "null",
}


def step(key: str) -> str:
    """Write a key as a step of a yq path."""
    return f".{key}" if PLAIN_KEY.fullmatch(key) else f".[{dump_json(key)}]"


def describe_values(path: str, values: list[Any]) -> str:
    """List the distinct values at a path if there are only a few short ones."""
    scalars = [v for v in values if not isinstance(v, (dict, list))]
    if SECRET.search(path):
        return ""
    counts = Counter(dump_json(v) for v in scalars)
    repeats = len(values) == 1 or len(counts) < len(scalars)
    if (
        not repeats
        or not 0 < len(counts) <= MAX_VALUES
        or any(len(text) > MAX_VALUE_CHARS for text in counts)
    ):
        return ""
    shown = [
        text if len(values) == 1 else f"{text} ({count}x)"
        for text, count in counts.most_common()
    ]
    return f", values: {', '.join(shown)}"


def are_entries(fields: dict[str, list[Any]], values: list[Any]) -> bool:
    """Tell whether objects are collections of similar entries, not records.

    The keys of a collection are names, such as the projects in a settings file. Its
    entries are described together.
    """
    several = len(fields) > 1
    if several and all(isinstance(v, dict) for v in values):
        return bool(set.intersection(*(set(v) for v in values)))
    return len(fields) > MAX_FIELDS and len({type(v) for v in values}) == 1


def describe(path: str, values: list[Any]) -> Iterator[str]:
    """Describe the values at a path, then everything below them.

    Yields:
        One line for each path.
    """
    types = " or ".join(dict.fromkeys(TYPE_NAMES[type(v)] for v in values))
    chars = sum(len(dump_json(v)) for v in values)
    objects = [v for v in values if isinstance(v, dict)]
    items = [item for v in values if isinstance(v, list) for item in v]
    fields: defaultdict[str, list[Any]] = defaultdict(list)
    for o in objects:
        for key, value in o.items():
            fields[key].append(value)
    members = [v for found in fields.values() for v in found]
    entries = are_entries(fields, members)

    names = ""
    if entries:
        more = len(fields) - MAX_NAMES
        names = f", entries: {', '.join(list(fields)[:MAX_NAMES])}" + (
            f" and {more} more" if more > 0 else ""
        )
    yield (
        f"{path or '.'}  {types}, {len(values)}x, {chars} chars"
        f"{names}{describe_values(path, values)}"
    )
    if items:
        yield from describe(f"{path}[]", items)
    if entries:
        yield from describe(f"{path}[]", members)
        return
    for key, found in fields.items():
        yield from describe(path + step(key), found)


def outline(data: Any) -> str:
    """Describe JSON data with one line for each path.

    A line has the path, its types, how often it occurs, its size as JSON, and its
    values if there are only a few. ``[]`` stands for all items of a list, and for all
    entries of an object whose entries are alike. The paths work in yq.
    """
    return "\n".join(describe("", [data]))
