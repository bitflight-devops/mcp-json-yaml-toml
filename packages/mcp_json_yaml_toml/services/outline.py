"""Outline of a data structure: each path once, however large the data is."""

from __future__ import annotations

import re
from collections import Counter, defaultdict
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from mcp_json_yaml_toml.json_utils import dump_json

if TYPE_CHECKING:
    from collections.abc import Iterator

__all__ = ["outline"]

PLAIN_KEY = re.compile(r"[A-Za-z_][\w-]*")

# Keys that can lead to a credential. The values below them stay out of the outline.
SECRET = re.compile(
    r"env|token|secret|pass|pwd|auth(?!ors?\b)|key|credential|header|cookie|session"
    r"|private|bearer|jwt|signature|connection|webhook|cert|mnemonic"
    r"|\b(?:pin|otp|dsn|sas)\b",
    re.IGNORECASE,
)

# Text of any other form could be a credential, also under a harmless key
WORD = re.compile(r"[A-Za-z]+(?:[ _-][A-Za-z]+)*")
MAX_WORD_CHARS = 24

MAX_NAMES = 6
MAX_NAME_CHARS = 60
MAX_VALUES = 6

# An object with more keys than this is a collection of entries if they are alike
MAX_SECTIONS = 8
# With more keys than this, the entries are alike if they have the same type
MAX_FIELDS = 50
# With more keys than this, it is a collection whatever it holds
MAX_KEYS = 300
# This share of the entries has to have the same type
ALIKE = 0.8

TYPE_NAMES = {
    dict: "object",
    list: "list",
    str: "string",
    bool: "boolean",
    int: "number",
    float: "number",
    type(None): "null",
}


@dataclass(frozen=True, slots=True)
class Found:
    """A value at a path, and whether a key that leads to it names a credential."""

    value: Any
    secret: bool = False


def step(path: str, key: str) -> str:
    """Add a key to a yq path."""
    if PLAIN_KEY.fullmatch(key):
        return f"{path}.{key}"
    return f"{path}{'' if path and not path.endswith(' ') else '.'}[{dump_json(key)}]"


def each(path: str) -> str:
    """Add all items or entries to a yq path."""
    return f"{path}[]" if path and not path.endswith(" ") else f"{path}.[]"


def describe_values(found: list[Found]) -> str:
    """List the distinct values at a path if there are only a few harmless ones."""
    scalars = [f for f in found if not isinstance(f.value, (dict, list))]
    shown = [f.value for f in scalars if not f.secret]
    if any(
        isinstance(v, str) and not (WORD.fullmatch(v) and len(v) <= MAX_WORD_CHARS)
        for v in shown
    ):
        return ""
    counts = Counter(dump_json(v) for v in shown)
    repeats = len(found) == 1 or len(counts) < len(shown)
    if not repeats or not 0 < len(counts) <= MAX_VALUES:
        return ""
    texts = [
        text if len(found) == 1 else f"{text} ({count}x)"
        for text, count in counts.most_common()
    ]
    hidden = len(scalars) - len(shown)
    return f", values: {', '.join(texts)}" + (f", hidden ({hidden}x)" if hidden else "")


def is_collection(fields: dict[str, list[Found]]) -> bool:
    """Tell whether objects hold similar entries, and are not records.

    The keys of a collection are names, such as the projects in a settings file. Its
    entries are described together. A few odd entries do not matter.
    """
    values = [f.value for found in fields.values() for f in found]
    types = Counter(TYPE_NAMES[type(v)] for v in values if v is not None)
    if len(fields) <= MAX_SECTIONS:
        return False
    if len(fields) > MAX_KEYS or not types:
        return len(fields) > MAX_FIELDS
    name, count = types.most_common(1)[0]
    if count < ALIKE * types.total():
        return False
    if len(fields) > MAX_FIELDS:
        return True
    entries = [v for v in values if isinstance(v, dict) and v]
    shared = Counter(key for entry in entries for key in entry).most_common(1)
    return name == "object" and bool(shared) and shared[0][1] * 2 >= len(entries)


def describe_names(names: list[str]) -> str:
    """List the first few keys of a collection."""
    first = [dump_json(name[:MAX_NAME_CHARS])[1:-1] for name in names[:MAX_NAMES]]
    more = len(names) - MAX_NAMES
    return f", entries: {', '.join(first)}" + (f" and {more} more" if more > 0 else "")


def describe(path: str, found: list[Found]) -> Iterator[str]:
    """Describe the values at a path, then everything below them.

    Yields:
        One line for each path.
    """
    types = dict.fromkeys(TYPE_NAMES[type(f.value)] for f in found)
    chars = sum(len(dump_json(f.value)) for f in found)
    items = [
        Found(item, f.secret)
        for f in found
        if isinstance(f.value, list)
        for item in f.value
    ]
    fields: defaultdict[str, list[Found]] = defaultdict(list)
    for f in found:
        if isinstance(f.value, dict):
            for key, value in f.value.items():
                secret = f.secret or SECRET.search(key) is not None
                fields[key].append(Found(value, secret))
    collection = is_collection(fields)

    yield (
        f"{path or '.'}  {' or '.join(types)}, {len(found)}x, {chars} chars"
        f"{describe_names(list(fields)) if collection else ''}{describe_values(found)}"
    )
    # yq cannot take a key from a list, so a path into mixed values has to select
    mixed = "object" in types and "list" in types
    if items:
        lists = f'{path or "."} | select(kind == "seq") | ' if mixed else path
        yield from describe(each(lists), items)
    objects = f'{path or "."} | select(kind == "map") | ' if mixed else path
    if collection:
        yield from describe(each(objects), [f for v in fields.values() for f in v])
        return
    for key, values in fields.items():
        yield from describe(step(objects, key), values)


def outline(documents: list[Any], path: str = "") -> str:
    """Describe JSON data with one line for each path.

    A line has the path, its types, how often it occurs, its size as JSON, and its
    values if there are only a few. ``[]`` stands for all items of a list, and for all
    entries of an object whose entries are alike. The paths work in yq.

    Args:
        documents: The data. A YAML file can have several documents.
        path: The yq path that leads to the data.
    """
    secret = SECRET.search(path) is not None
    return "\n".join(describe(path, [Found(d, secret) for d in documents]))
