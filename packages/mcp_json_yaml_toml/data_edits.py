"""What changes inside parsed data, for the editors that keep a file's layout."""

from __future__ import annotations

import json
from collections import defaultdict
from dataclasses import dataclass, field
from difflib import SequenceMatcher
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from mcp_json_yaml_toml.key_paths import Location

__all__ = ["Edits", "apply_edits", "find_edits", "in_new_containers", "set_edits"]


@dataclass(frozen=True)
class Edits:
    """The changes inside one list or mapping.

    A list position is always one of the list before the change.

    Attributes:
        replaced: New values, by key or position.
        inside: The changes inside values that stay, by key or position.
        removed: Keys or positions to remove.
        added: New members, in order. In a mapping, each has a new key. In a list, each
            has the position of the item that it goes before, or the list's length.
    """

    replaced: dict[str | int, Any] = field(default_factory=dict)
    inside: dict[str | int, Edits] = field(default_factory=dict)
    removed: set[str | int] = field(default_factory=set)
    added: list[tuple[str | int, Any]] = field(default_factory=list)

    def __bool__(self) -> bool:
        """Whether anything changes."""
        return bool(self.replaced or self.inside or self.removed or self.added)

    def within(self, parents: tuple[str | int, ...]) -> Edits:
        """Get these edits as seen from a container further out."""
        edits = self
        for part in reversed(parents):
            edits = Edits(inside={part: edits})
        return edits

    def added_before(self) -> defaultdict[str | int, list[Any]]:
        """Get the new list items by the position that they go before."""
        found: defaultdict[str | int, list[Any]] = defaultdict(list)
        for position, value in self.added:
            found[position].append(value)
        return found


def is_same(old: Any, new: Any) -> bool:
    """Check that two values are equal and have the same types and key order."""
    # Python takes 1, 1.0 and true for equal
    return old is new or (
        old == new and json.dumps(old, default=repr) == json.dumps(new, default=repr)
    )


def is_same_kind(old: Any, new: Any) -> bool:
    """Check that both values are mappings, or both are lists."""
    return any(isinstance(old, kind) and isinstance(new, kind) for kind in (dict, list))


def align(old: list[Any], new: list[Any]) -> list[tuple[int, int, int, int]]:
    """Find the parts of two lists that differ, as ranges of each."""
    first = 0
    while first < min(len(old), len(new)) and is_same(old[first], new[first]):
        first += 1
    old_texts, new_texts = (
        [json.dumps(item, sort_keys=True, default=repr) for item in items[first:]]
        for items in (old, new)
    )
    matcher = SequenceMatcher(None, old_texts, new_texts)
    return [
        (start + first, end + first, new_start + first, new_end + first)
        for tag, start, end, new_start, new_end in matcher.get_opcodes()
        if tag != "equal"
    ]


def find_edits(old: Any, new: Any) -> Edits:
    """Find what turns one container into another one of the same kind.

    The order of the keys in a mapping does not count.
    """
    edits = Edits()

    def compare(key: str | int, before: Any, after: Any) -> None:
        if is_same(before, after):
            return
        if not is_same_kind(before, after):
            if repr(before) != repr(after):  # NaN is not equal to itself
                edits.replaced[key] = after
        elif inside := find_edits(before, after):
            edits.inside[key] = inside

    if isinstance(old, dict):
        for key, value in old.items():
            if key in new:
                compare(key, value, new[key])
            else:
                edits.removed.add(key)
        edits.added.extend((key, new[key]) for key in new if key not in old)
        return edits

    for start, end, new_start, new_end in align(old, new):
        shared = min(end - start, new_end - new_start)
        for offset in range(shared):
            compare(start + offset, old[start + offset], new[new_start + offset])
        edits.removed.update(range(start + shared, end))
        edits.added.extend((end, item) for item in new[new_start + shared : new_end])
    return edits


def apply_edits(old: Any, edits: Edits) -> Any:
    """Get a container after the edits. Values that stay are not copied."""

    def edited(key: str | int, value: Any) -> Any:
        if key in edits.inside:
            return apply_edits(value, edits.inside[key])
        return edits.replaced.get(key, value)

    if isinstance(old, dict):
        kept = {k: edited(k, v) for k, v in old.items() if k not in edits.removed}
        return kept | {str(key): value for key, value in edits.added}
    added = edits.added_before()
    new = []
    for position, item in enumerate(old):
        new += added[position]
        if position not in edits.removed:
            new.append(edited(position, item))
    return new + added[len(old)]


def in_new_containers(parts: tuple[str | int, ...], value: Any) -> Any:
    """Get a value in a new container for each part."""
    for part in reversed(parts):
        value = [value] if isinstance(part, int) else {part: value}
    return value


def set_edits(data: Any, location: Location, value: Any) -> Edits | None:
    """Get the edits that set a value, or None if they replace all of the data."""
    parts = location.found + location.missing
    depth = min(len(location.found), len(parts) - 1)
    container = data
    for part in parts[:depth]:
        container = container[part]
    exists = depth < len(location.found)
    if container is None:
        # A null has no members, so all of it is replaced
        if depth == 0:
            return None
        depth -= 1
        exists = True
    name = parts[depth]
    value = in_new_containers(parts[depth + 1 :], value)
    edits = Edits(replaced={name: value}) if exists else Edits(added=[(name, value)])
    return edits.within(parts[:depth])
