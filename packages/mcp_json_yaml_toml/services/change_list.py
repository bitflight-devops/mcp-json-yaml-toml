"""Short descriptions of what an edit changes, with the values of secrets hidden."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from mcp_json_yaml_toml.data_edits import Edits, find_edits, is_same_kind
from mcp_json_yaml_toml.json_utils import dump_json
from mcp_json_yaml_toml.services.outline import Found

if TYPE_CHECKING:
    from collections.abc import Iterator

__all__ = ["HIDDEN", "describe_changes", "shown"]

MAX_CHANGES = 50
MAX_VALUE_CHARS = 60
HIDDEN = "(hidden)"


def masked(found: Found) -> Any:
    """Get a value with text in place of each secret in it, and of each date.

    An empty value is no secret, and the caller has to see that it is empty.
    """
    if found.secret and found.value not in (None, [], {}):
        return HIDDEN
    if isinstance(found.value, dict):
        return {
            key: masked(child)
            for key, child in zip(found.value, found.children(), strict=True)
        }
    if isinstance(found.value, list):
        return [masked(child) for child in found.children()]
    is_json = isinstance(found.value, str | int | float | None)
    return found.value if is_json else str(found.value)


def shown(found: Found, limit: int = MAX_VALUE_CHARS) -> str:
    """Write a value as JSON, cut off if it is longer than the limit."""
    value = masked(found)
    text = str(value) if isinstance(value, float) else dump_json(value)
    if value == HIDDEN:
        return HIDDEN
    if len(text) <= limit:
        return text
    return f"{text[:limit]}... ({len(text)} chars)"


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
                yield f"{child.path}: added {shown(child)}"
                shift += 1
        before = old.child(key, old.value[key])
        if key in edits.removed:
            yield f"{before.path}: removed {shown(before)}"
            shift -= 1
            continue
        if key not in edits.inside and key not in edits.replaced:
            continue
        name = key + shift if isinstance(key, int) else key
        after = new.child(name, new.value[name])
        if key in edits.inside:
            yield from changes_inside(before, after, edits.inside[key])
        else:
            yield f"{after.path}: {shown(before)} -> {shown(after)}"
    for key, value in edits.added:
        if isinstance(old.value, dict) or key == len(old.value):
            child = new.child(key if isinstance(key, str) else key + shift, value)
            yield f"{child.path}: added {shown(child)}"
            shift += 1


def document_changes(old: Any, new: Any) -> Iterator[str]:
    """Describe each change of one document.

    Yields:
        A line for each change.
    """
    before = Found(old, "", secret=False)
    after = Found(new, "", secret=False)
    if is_same_kind(old, new):
        yield from changes_inside(before, after, find_edits(old, new))
    elif old != new:
        yield f".: {shown(before)} -> {shown(after)}"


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
