"""YAML anchor optimization module.

This module provides functionality to detect duplicate structures in YAML data
and optimize them using anchors and aliases to maintain DRY principles.
"""

from __future__ import annotations

import hashlib
import os
import re
from collections import defaultdict
from typing import Any

import orjson

from mcp_json_yaml_toml.backends.base import FormatType, YQExecutionError
from mcp_json_yaml_toml.backends.yq_process import run_yq
from mcp_json_yaml_toml.yaml_utils import (
    AnchorUse,
    dump_yaml,
    find_anchor_uses,
    load_yaml_documents,
    query_first_document,
)

# Tags that say no more than the value itself
_PLAIN_TAGS = frozenset({
    "",
    "!!bool",
    "!!float",
    "!!int",
    "!!map",
    "!!null",
    "!!seq",
    "!!str",
    "!!timestamp",
})


def _parse_env_int(name: str, default: int) -> int:
    """Parse an integer from environment variable with fallback."""
    raw = os.getenv(name, "")
    if not raw:
        return default
    try:
        return int(raw)
    except (ValueError, TypeError):
        return default


def _parse_env_bool(name: str, *, default: bool) -> bool:
    """Parse a boolean from environment variable with fallback."""
    raw = os.getenv(name, "")
    if not raw:
        return default
    return raw.strip().lower() == "true"


YAML_ANCHOR_MIN_SIZE = _parse_env_int("YAML_ANCHOR_MIN_SIZE", 3)
YAML_ANCHOR_MIN_DUPLICATES = _parse_env_int("YAML_ANCHOR_MIN_DUPLICATES", 2)
YAML_ANCHOR_OPTIMIZATION = _parse_env_bool("YAML_ANCHOR_OPTIMIZATION", default=True)


def _canonical_text(value: Any) -> str:
    """Describe a value so that only equal values of equal types share a text.

    JSON would not do: it writes a date like a string, and NaN like a null.
    """
    if isinstance(value, dict):
        items = sorted(
            f"{key!r}: {_canonical_text(item)}" for key, item in value.items()
        )
        return "{" + ", ".join(items) + "}"
    if isinstance(value, list):
        return "[" + ", ".join(_canonical_text(item) for item in value) + "]"
    return repr(value)


def _compute_structure_hash(value: Any) -> str | None:
    """Compute a hash for a data structure.

    Returns:
        Hash string if value is a dict or list, None otherwise
    """
    if not isinstance(value, dict | list):
        return None

    return hashlib.sha256(_canonical_text(value).encode()).hexdigest()


def _get_structure_size(value: Any) -> int:
    """Get the size of a structure for threshold checking.

    Returns:
        Number of keys (for dict) or items (for list), 0 for primitives
    """
    if isinstance(value, (dict, list)):
        return len(value)
    return 0


def _traverse_structure(data: Any, path: str = "") -> list[tuple[str, Any, str | None]]:
    """Traverse a data structure and collect all nodes with their paths and hashes.

    Args:
        data: The data structure to traverse
        path: Current path in dot notation (e.g., "jobs.build")

    Returns:
        List of (path, value, hash) tuples for all nodes
    """
    nodes: list[tuple[str, Any, str | None]] = []

    if isinstance(data, dict):
        struct_hash = _compute_structure_hash(data)
        nodes.append((path or ".", data, struct_hash))

        for key, value in data.items():
            child_path = f"{path}.{key}" if path else str(key)
            nodes.extend(_traverse_structure(value, child_path))

    elif isinstance(data, list):
        struct_hash = _compute_structure_hash(data)
        nodes.append((path or ".", data, struct_hash))

        for i, item in enumerate(data):
            child_path = f"{path}[{i}]"
            nodes.extend(_traverse_structure(item, child_path))

    return nodes


def find_duplicates(data: Any) -> dict[str, list[tuple[str, Any]]]:
    """Find duplicate structures in YAML data.

    Args:
        data: The parsed YAML data structure

    Returns:
        Dict mapping structure hash -> list of (path, value) tuples
        Only includes hashes with 2+ occurrences that meet size threshold
    """
    nodes = _traverse_structure(data)

    hash_groups: dict[str, list[tuple[str, Any]]] = defaultdict(list)
    for path, value, struct_hash in nodes:
        if struct_hash is not None:
            hash_groups[struct_hash].append((path, value))

    duplicates: dict[str, list[tuple[str, Any]]] = {}
    for struct_hash, occurrences in hash_groups.items():
        if len(occurrences) < YAML_ANCHOR_MIN_DUPLICATES:
            continue

        _, first_value = occurrences[0]
        if _get_structure_size(first_value) < YAML_ANCHOR_MIN_SIZE:
            continue

        duplicates[struct_hash] = occurrences

    return duplicates


def _sanitize_anchor_name(name: str) -> str:
    """Sanitize a string to be a valid YAML anchor name.

    Returns:
        Sanitized anchor name (ASCII alphanumeric + underscore, as yq requires)
    """
    sanitized = re.sub(r"[^A-Za-z0-9_]", "_", name)

    if sanitized and not sanitized[0].isalpha():
        sanitized = "anchor_" + sanitized

    if not sanitized:
        sanitized = "anchor"

    return sanitized


def _choose_anchor_name(proposed: str, used_names: set[str]) -> str:
    """Return a valid anchor name that is not in use, and record it as used."""
    base_name = _sanitize_anchor_name(proposed)
    anchor_name = base_name
    counter = 1
    while anchor_name in used_names:
        anchor_name = f"{base_name}_{counter}"
        counter += 1
    used_names.add(anchor_name)
    return anchor_name


def assign_anchors(duplicates: dict[str, list[tuple[str, Any]]]) -> dict[str, str]:
    """Assign anchor names to duplicate structures.

    Args:
        duplicates: Dict from find_duplicates() mapping hash -> occurrences

    Returns:
        Dict mapping path -> anchor_name
        First occurrence gets anchor name, others get None (will use alias)
    """
    path_to_anchor: dict[str, str] = {}
    used_names: set[str] = set()

    for occurrences in duplicates.values():
        first_path, _ = occurrences[0]

        path_parts = first_path.replace("[", ".").replace("]", "").split(".")
        proposed = path_parts[-1] if path_parts[-1] != "." else "config"
        anchor_name = _choose_anchor_name(proposed, used_names)

        path_to_anchor[first_path] = anchor_name

    return path_to_anchor


class _AnchorPlanner:
    """Finds the yq assignments that make equal values share one anchor."""

    def __init__(self, shared_hashes: set[str], uses: list[AnchorUse]) -> None:
        """Start a plan for a document.

        Args:
            shared_hashes: Hashes of the structures worth sharing.
            uses: The anchors and aliases the document already has.
        """
        self._shared_hashes = shared_hashes
        self._aliases = {use.path: use.name for use in uses if use.is_alias}
        self._anchors = {
            use.path: use.name for use in uses if not use.is_alias and not use.is_key
        }
        self._used_names = {use.name for use in uses}
        self._first_paths: dict[str, tuple[str | int, ...]] = {}
        self.assignments: list[str] = []
        self.has_new_alias = False

    def visit(self, value: Any, path: tuple[str | int, ...] = ()) -> None:
        """Plan for a value and everything in it, in file order."""
        text_path = tuple(str(part) for part in path)
        is_alias = text_path in self._aliases
        struct_hash = _compute_structure_hash(value)
        if struct_hash in self._shared_hashes:
            first_path = self._first_paths.setdefault(struct_hash, path)
            if first_path != path and not self._holds_anchor(text_path):
                self._share(first_path, path, is_new=not is_alias)
                return
        if is_alias:
            return
        if isinstance(value, dict):
            for key, item in value.items():
                self.visit(item, (*path, key))
        elif isinstance(value, list):
            for index, item in enumerate(value):
                self.visit(item, (*path, index))

    def _holds_anchor(self, path: tuple[str, ...]) -> bool:
        """Check whether replacing a value would remove an anchor inside it."""
        return any(
            len(anchor) > len(path) and anchor[: len(path)] == path
            for anchor in self._anchors
        )

    def _share(
        self,
        first_path: tuple[str | int, ...],
        path: tuple[str | int, ...],
        *,
        is_new: bool,
    ) -> None:
        """Make the value at a path an alias of the first equal value."""
        first_key = tuple(str(part) for part in first_path)
        name = self._anchors.get(first_key)
        if name is None:
            names = [str(part) for part in first_path if isinstance(part, str)]
            proposed = names[-1] if names else "config"
            name = _choose_anchor_name(proposed, self._used_names)
            self._anchors[first_key] = name
            self.assignments.append(f'{_yq_path(first_path)} anchor = "{name}"')
        if is_new or self._aliases[tuple(str(part) for part in path)] != name:
            self.assignments.append(f'{_yq_path(path)} alias = "{name}"')
        self.has_new_alias = self.has_new_alias or is_new


def _yq_path(path: tuple[str | int, ...]) -> str:
    """Write a path as a yq expression."""
    return "." + "".join(f"[{orjson.dumps(part).decode()}]" for part in path)


def _share_duplicates(content: str, data: Any, uses: list[AnchorUse]) -> str | None:
    """Replace repeated structures in one YAML document with aliases.

    Args:
        content: The YAML text.
        data: The document's data.
        uses: The anchors and aliases the document already has.

    Returns:
        The new YAML text, or None if nothing can be shared.

    Raises:
        YQExecutionError: If yq fails.
    """
    planner = _AnchorPlanner(set(find_duplicates(data)), uses)
    planner.visit(data)
    if not planner.has_new_alias:
        return None
    optimized = run_yq(
        " | ".join(planner.assignments),
        input_data=content,
        input_file=None,
        input_format=FormatType.YAML,
        output_format=FormatType.YAML,
    ).stdout
    # yq reads "*" in a key as a pattern, so check that no other value changed
    is_same = _canonical_text(load_yaml_documents(optimized)) == _canonical_text([data])
    return optimized if is_same else None


def optimize_yaml(data: Any) -> str | None:
    """Optimize YAML data by detecting duplicates and creating anchors.

    Args:
        data: Parsed YAML data structure (dict, list, or primitive)

    Returns:
        Optimized YAML string with anchors/aliases, or None if no optimization needed

    Raises:
        YQExecutionError: If yq fails.
    """
    if not YAML_ANCHOR_OPTIMIZATION or not find_duplicates(data):
        return None
    return _share_duplicates(dump_yaml(data), data, [])


def _can_rewrite(content: str) -> bool:
    """Check whether aliases can replace values in a YAML file without loss.

    An alias drops the comments and tags of the value it replaces, and merge keys
    make the data differ from the text, so a file with any of these is left alone.

    Raises:
        YQExecutionError: If the text is not valid YAML.
    """
    tags = query_first_document(content, "[... | tag] | unique")
    if not _PLAIN_TAGS.issuperset(tags):
        return False
    without_comments = run_yq(
        '... comments=""',
        input_data=content,
        input_file=None,
        input_format=FormatType.YAML,
        output_format=FormatType.YAML,
    ).stdout
    return without_comments == content


def optimize_yaml_file(content: str) -> str | None:
    """Optimize the content of a YAML file that already uses anchors.

    Args:
        content: YAML file content, as yq writes it

    Returns:
        Optimized YAML string, or None if the file should stay as it is
    """
    if not YAML_ANCHOR_OPTIMIZATION:
        return None
    try:
        documents = find_anchor_uses(content)
        if len(documents) != 1 or not documents[0]:
            return None
        uses = documents[0]
        names = [use.name for use in uses if not use.is_alias]
        # A name used twice means that an alias depends on where it stands
        if len(names) != len(set(names)) or not _can_rewrite(content):
            return None
        return _share_duplicates(content, load_yaml_documents(content)[0], uses)
    except (YQExecutionError, RecursionError):
        # yq accepts duplicate keys and an anchor inside itself; this does not
        return None


def get_optimization_stats(data: Any) -> dict[str, Any]:
    """Get statistics about potential optimizations without applying them.

    Useful for debugging and testing.

    Args:
        data: Parsed YAML data structure

    Returns:
        Dict with statistics about duplicates found
    """
    duplicates = find_duplicates(data)
    path_to_anchor = assign_anchors(duplicates)

    return {
        "duplicates_found": len(duplicates),
        "total_occurrences": sum(
            len(occurrences) for occurrences in duplicates.values()
        ),
        "anchor_names": list(path_to_anchor.values()),
        "duplicate_groups": [
            {
                "anchor": path_to_anchor.get(occurrences[0][0]),
                "occurrences": len(occurrences),
                "paths": [path for path, _ in occurrences],
                "size": _get_structure_size(occurrences[0][1]),
            }
            for occurrences in duplicates.values()
        ],
    }
