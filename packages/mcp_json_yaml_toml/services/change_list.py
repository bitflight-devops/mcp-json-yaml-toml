"""Short descriptions of what an edit changes."""

from __future__ import annotations

import math
from typing import TYPE_CHECKING, Any

from mcp_json_yaml_toml.data_edits import Edits, find_edits, is_same_kind
from mcp_json_yaml_toml.json_utils import dump_json
from mcp_json_yaml_toml.services.outline import Found

if TYPE_CHECKING:
    from collections.abc import Iterator

__all__ = ["describe_changes"]

MAX_CHANGES = 50
MAX_VALUE_CHARS = 60


def as_json(value: Any) -> Any:
    """Get a value with text in place of what JSON cannot write, such as a date."""
    if isinstance(value, dict):
        return {key: as_json(item) for key, item in value.items()}
    if isinstance(value, list):
        return [as_json(item) for item in value]
    if isinstance(value, float):
        return value if math.isfinite(value) else str(value)
    return value if isinstance(value, str | int | None) else str(value)


def shown(value: Any) -> str:
    """Write a value as JSON, cut off if it is long."""
    text = str(value) if isinstance(value, float) else dump_json(as_json(value))
    if len(text) <= MAX_VALUE_CHARS:
        return text
    return f"{text[:MAX_VALUE_CHARS]}... ({len(text)} chars)"


def changes_inside(old: Found, new: Found, edits: Edits) -> Iterator[str]:
    """Describe each change inside a container, in the order of the old one.

    Yields:
        A line for each change.
    """
    positions = range(len(old.value)) if isinstance(old.value, list) else old.value
    added = edits.added_before()
    shift = 0
    for key in positions:
        if isinstance(key, int):
            for value in added[key]:
                child = new.child(key + shift, value)
                yield f"{child.path}: added {shown(child.value)}"
                shift += 1
        before = old.child(key, old.value[key])
        if key in edits.removed:
            yield f"{before.path}: removed {shown(before.value)}"
            shift -= 1
            continue
        if key not in edits.inside and key not in edits.replaced:
            continue
        name = key + shift if isinstance(key, int) else key
        after = new.child(name, new.value[name])
        if key in edits.inside:
            yield from changes_inside(before, after, edits.inside[key])
        else:
            yield f"{after.path}: {shown(before.value)} -> {shown(after.value)}"
    for key, value in edits.added:
        if isinstance(old.value, dict) or key == len(old.value):
            child = new.child(key if isinstance(key, str) else key + shift, value)
            yield f"{child.path}: added {shown(child.value)}"
            shift += 1


def document_changes(old: Any, new: Any) -> Iterator[str]:
    """Describe each change of one document.

    Yields:
        A line for each change.
    """
    before = Found(old, "")
    after = Found(new, "")
    if is_same_kind(old, new):
        yield from changes_inside(before, after, find_edits(old, new))
    elif old != new:
        yield f".: {shown(before.value)} -> {shown(after.value)}"


def describe_changes(old: list[Any], new: list[Any]) -> tuple[int, list[str]]:
    """List the changes between two versions of the documents in a file.

    Each line starts with the key path of a value in the new version, or in the old one
    if the value was removed.

    Returns:
        How many changes there are, and the lines for the first ones.
    """
    # An empty file has no document
    old = [*old, *[None] * (len(new) - len(old))]
    count = 0
    lines: list[str] = []
    for index, (before, after) in enumerate(zip(old, new, strict=True)):
        prefix = f"document {index}: " if len(new) > 1 else ""
        for line in document_changes(before, after):
            count += 1
            if len(lines) < MAX_CHANGES:
                # Half of a surrogate pair cannot be sent
                lines.append(f"{prefix}{line}".encode(errors="replace").decode())
    if count > len(lines):
        lines.append(f"... and {count - len(lines)} more")
    return count, lines
