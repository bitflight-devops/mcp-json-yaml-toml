"""Outline of a data structure: each path once, however large the data is."""

from __future__ import annotations

import re
from collections import Counter, defaultdict, deque
from dataclasses import dataclass, field
from itertools import accumulate, starmap
from typing import Any

from mcp_json_yaml_toml.backends.core import run_core
from mcp_json_yaml_toml.json_utils import dump_json

__all__ = ["outline", "outline_in_python"]

# An outline has to fit on one page of a response
MAX_CHARS = 9500

# Which other letters count as letters depends on the version of Python
PLAIN_KEY = re.compile(r"[A-Za-z_][\w-]*", re.ASCII)

MAX_TEXT_CHARS = 24
MAX_NUMBER_CHARS = 100

MAX_NAMES = 10
MAX_NAME_CHARS = 60
MAX_VALUES = 6

# An object with more keys than this can be a collection of entries
MAX_SECTIONS = 8
# With more keys than this, it is a collection whatever it holds
MAX_KEYS = 300
# This share of the entries has to be objects, or lists of objects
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
    """A value in the data.

    Attributes:
        value: The value.
        path: The path that leads only to it.
    """

    value: Any
    path: str

    @property
    def has_children(self) -> bool:
        """Whether there are values inside this one."""
        return isinstance(self.value, dict | list) and len(self.value) > 0

    def child(self, key: str | int, value: Any) -> Found:
        """Get a value inside this one."""
        return Found(value, step(self.path, key))

    def children(self) -> list[Found]:
        """Get all values inside this one."""
        if isinstance(self.value, dict):
            return list(starmap(self.child, self.value.items()))
        return list(starmap(self.child, enumerate(self.value)))


def step(path: str, key: str | int) -> str:
    """Add a key or a list position to a path."""
    if isinstance(key, str) and PLAIN_KEY.fullmatch(key):
        return f"{path}.{key}"
    return f"{path}{'' if path and not path.endswith(' ') else '.'}[{dump_json(key)}]"


def each(path: str) -> str:
    """Add all items or entries to a yq path."""
    return f"{path}[]" if path and not path.endswith(" ") else f"{path}.[]"


def describe_values(found: list[Found]) -> str:
    """List the distinct values at a path if there are only a few short ones."""
    scalars = [f.value for f in found if not isinstance(f.value, (dict, list))]
    if any(isinstance(v, str) and len(v) > MAX_TEXT_CHARS for v in scalars):
        return ""
    counts = Counter(dump_json(v) for v in scalars)
    if any(len(text) > MAX_NUMBER_CHARS for text in counts if text[0] != '"'):
        return ""
    repeats = len(found) == 1 or len(counts) < len(scalars)
    if not repeats or not 0 < len(counts) <= MAX_VALUES:
        return ""
    texts = [
        text if len(found) == 1 else f"{text} ({count}x)"
        for text, count in counts.most_common()
    ]
    return f", values: {', '.join(texts)}"


def inner_keys(value: Any) -> set[str]:
    """Get the keys of an object, or of the objects in a list."""
    objects = value if isinstance(value, list) else [value]
    return {key for item in objects if isinstance(item, dict) for key in item}


def is_collection(fields: dict[str, list[Found]]) -> bool:
    """Tell whether objects hold similar entries, and are not records.

    The keys of a collection are names, such as the packages in a lock file. Its
    entries are described together. They are alike if most of the keys in them are keys
    that at least half of them have. Plain values have no keys. A few odd entries do
    not matter.
    """
    if len(fields) <= MAX_SECTIONS or len(fields) > MAX_KEYS:
        return len(fields) > MAX_KEYS
    values = [f.value for found in fields.values() for f in found]
    filled = [v for v in values if v is not None and v not in ({}, [])]
    entries = [keys for v in filled if (keys := inner_keys(v))]
    if not entries or len(entries) < ALIKE * len(filled):
        return False
    seen = Counter(key for keys in entries for key in keys)
    common = sum(times for times in seen.values() if times * 2 >= len(entries))
    return common * 2 > seen.total()


def describe_names(names: list[str], limit: int) -> str:
    """List the first keys of an object whose keys get no lines of their own."""
    if not names:
        return ""
    first = [
        dump_json(name[:MAX_NAME_CHARS])[1:-1]
        + ("..." if len(name) > MAX_NAME_CHARS else "")
        for name in names[:limit]
    ]
    more = len(names) - limit
    return f", keys: {', '.join(first)}" + (f" and {more} more" if more > 0 else "")


@dataclass
class Entry:
    """All values at one path, with the line that describes them.

    Attributes:
        path: The yq path.
        found: The values.
        types: Names of their types.
        fields: The values below each key of those that are objects.
        folded: Whether the keys are named in the line, and get no lines of their own.
        max_names: How many keys the line names if it is folded.
        below: What the outline shows below this path.
        values: The part of the line that lists the values, which can be left out.
    """

    path: str
    found: list[Found]
    types: list[str] = field(init=False)
    fields: dict[str, list[Found]] = field(init=False)
    folded: bool = field(default=True, init=False)
    max_names: int = field(default=MAX_NAMES, init=False)
    below: list[Entry] = field(default_factory=list, init=False)
    line_start: str = field(init=False)
    values: str = field(init=False)

    def __post_init__(self) -> None:
        """Describe the values."""
        self.types = list(dict.fromkeys(TYPE_NAMES[type(f.value)] for f in self.found))
        fields: defaultdict[str, list[Found]] = defaultdict(list)
        for f in self.found:
            if isinstance(f.value, dict):
                for key, child in zip(f.value, f.children(), strict=True):
                    fields[key].append(child)
        self.fields = fields
        chars = sum(len(dump_json(f.value)) for f in self.found)
        self.line_start = (
            f"{self.path or '.'}  {' or '.join(self.types)}, {len(self.found)}x, "
            f"{chars} chars"
        )
        self.values = describe_values(self.found)

    @property
    def line(self) -> str:
        """The line that describes the values."""
        names = describe_names(list(self.fields), self.max_names) if self.folded else ""
        return self.line_start + self.values + names

    def items(self, *, folded: bool) -> list[Entry]:
        """Get what is one level below this path."""
        # yq cannot take a key from a list, so a path into mixed values has to select
        mixed = "object" in self.types and "list" in self.types
        objects = lists = self.path
        if mixed:
            objects = f'{self.path or "."} | select(kind == "map") | '
            lists = f'{self.path or "."} | select(kind == "seq") | '
        items = [
            child
            for f in self.found
            if isinstance(f.value, list)
            for child in f.children()
        ]
        below = [Entry(each(lists), items)] if items else []
        if folded and self.fields:
            entries = [f for found in self.fields.values() for f in found]
            return [*below, Entry(each(objects), entries)]
        return below + [Entry(step(objects, k), v) for k, v in self.fields.items()]

    def lines(self) -> list[str]:
        """Get the line of this path and of all paths below it."""
        return [self.line, *(line for entry in self.below for line in entry.lines())]


def outline(
    documents: list[Any], key_path: tuple[str | int, ...] = ()
) -> tuple[str, str | None]:
    """Describe JSON data with one line for each path.

    A line has the path, its types, how often it occurs, its size as JSON, and its
    values if there are only a few. ``[]`` stands for all items of a list, and for all
    entries of an object whose entries are alike. The paths work in yq.

    What is deeper is left out if the outline would get longer than a page.

    Args:
        documents: The data. A YAML file can have several documents.
        key_path: The keys that lead to the data.

    Returns:
        The outline, and the path of a value to go on from if anything was left out.
    """
    answer = run_core("outline", [documents, key_path])
    if answer is None:
        return outline_in_python(documents, key_path)
    return answer["text"], answer["deeper"]


def outline_in_python(
    documents: list[Any], key_path: tuple[str | int, ...] = ()
) -> tuple[str, str | None]:
    """Do what ``blood/outline.blood`` does, for a system without that program.

    Both have to give the same answer, so change them together.
    """
    values = [Found(document, "") for document in documents]
    for key in key_path:
        values = [value.child(key, value.value) for value in values]
    root = Entry(values[0].path, values)
    room = MAX_CHARS - len(root.line)
    deeper = None
    # Each level comes before the next, so that the outline is as wide as possible
    waiting = deque([root])
    while waiting:
        entry = waiting.popleft()
        folded = is_collection(entry.fields)
        below = entry.items(folded=folded)
        size = sum(len(item.line) + 1 for item in below)
        if size > room:
            # A path is worth more than the values at it
            for item in below:
                item.values = ""
            size = sum(len(item.line) + 1 for item in below)
        if below and size > room:
            parts = [f for f in entry.found if f.has_children]
            if entry is root:
                parts = [child for f in parts for child in f.children()]
                parts.sort(key=lambda child: not child.has_children)
                # Its other keys can be found nowhere else
                sizes = accumulate(
                    len(dump_json(name[:MAX_NAME_CHARS])) + 3 for name in root.fields
                )
                root.max_names = sum(size <= room for size in sizes)
            deeper = deeper or parts[0].path
            continue
        room -= size
        entry.folded = folded
        entry.below = below
        waiting.extend(below)
    return "\n".join(root.lines()), deeper
