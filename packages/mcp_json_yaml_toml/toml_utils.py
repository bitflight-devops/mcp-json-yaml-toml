"""TOML editing and serialization with tomlkit.

yq reads TOML, but its writer drops nulls, turns ``1.0`` into ``1`` when the
source is JSON, and emits invalid escapes for control characters. tomlkit writes
TOML correctly, and keeps comments and formatting when editing a file.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import TYPE_CHECKING, Any

import tomlkit
from tomlkit.items import AoT

from mcp_json_yaml_toml.data_edits import Edits, set_edits
from mcp_json_yaml_toml.key_paths import locate, locate_existing

if TYPE_CHECKING:
    from pathlib import Path

    from mcp_json_yaml_toml.key_paths import KeyPath

MIN_INTEGER = -(2**63)
MAX_INTEGER = 2**63 - 1


def to_toml_value(value: Any, path: str = "") -> Any:
    """Convert parsed data to values that TOML can represent.

    Args:
        value: Parsed JSON or YAML data.
        path: Location of the value, used in error messages.

    Raises:
        TypeError: If a mapping key is a list.
        ValueError: If the data contains a value TOML cannot store.
    """
    if value is None:
        raise ValueError(f"TOML cannot store null (at '{path or '.'}')")
    if isinstance(value, Mapping):
        if any(isinstance(key, tuple) for key in value):
            raise TypeError(f"TOML cannot use a list as a key (at '{path or '.'}')")
        return {
            key: to_toml_value(item, f"{path}.{key}" if path else key)
            for key, item in value.items()
        }
    if isinstance(value, list | tuple):
        return [to_toml_value(item, f"{path}[{i}]") for i, item in enumerate(value)]
    if isinstance(value, int) and not MIN_INTEGER <= value <= MAX_INTEGER:
        raise ValueError(f"TOML integers are limited to 64 bits (at '{path or '.'}')")
    return value


def dump_toml(data: Mapping[Any, Any]) -> str:
    """Serialize a mapping to TOML.

    Raises:
        TypeError: If a mapping key is a list.
        ValueError: If the data contains a value TOML cannot store.
    """
    return serialize(to_toml_value(data))


def serialize(data: Mapping[str, Any]) -> str:
    """Write TOML text, and check that a file can hold it before one is opened.

    Raises:
        ValueError: If a string has half of a surrogate pair.
    """
    content = tomlkit.dumps(data)
    content.encode("utf-8")
    return content


def edit_table(container: Any, edits: Edits, path: str = "") -> Any:
    """Change a tomlkit table or array in place.

    Args:
        container: The table or array.
        edits: What changes inside it.
        path: Location of the container, used in error messages.

    Returns:
        The container, or a new one if it cannot hold what was added.

    Raises:
        TypeError: If a mapping key is a list.
        ValueError: If a new value cannot be stored in TOML.
    """

    def converted(key: str | int, value: Any) -> Any:
        name = f"[{key}]" if isinstance(key, int) else f".{key}"
        return to_toml_value(value, f"{path}{name}".removeprefix("."))

    replaced = {key: converted(key, value) for key, value in edits.replaced.items()}
    added = [(key, converted(key, value)) for key, value in edits.added]
    new_values = [*replaced.values(), *(value for _, value in added)]
    # [[name]] syntax holds only tables, so a mixed array is written inline
    if isinstance(container, AoT) and not all(isinstance(v, dict) for v in new_values):
        container = container.unwrap()
    for key, inside in edits.inside.items():
        name = f"[{key}]" if isinstance(key, int) else f".{key}"
        child = container[key]
        edited = edit_table(child, inside, f"{path}{name}".removeprefix("."))
        if edited is not child:
            container[key] = edited
    for key, value in replaced.items():
        container[key] = value
    if not isinstance(container, list):
        for key in edits.removed:
            del container[key]
        for key, value in added:
            container[key] = value
        return container
    # From the end, so that the positions of the other items stay right
    for position, value in reversed(added):
        container.insert(int(position), value)
    for position in sorted(edits.removed, key=int, reverse=True):
        shift = sum(int(before) <= int(position) for before, _ in added)
        del container[int(position) + shift]
    return container


def edit_toml(text: str, edits: Edits) -> str:
    """Change a TOML text, and keep its comments and layout.

    Raises:
        TypeError: If a mapping key is a list.
        ValueError: If a new value cannot be stored in TOML.
    """
    return serialize(edit_table(tomlkit.parse(text), edits))


def set_toml_value(file_path: Path, key_path: KeyPath, value: Any) -> str:
    """Set a value in a TOML file, creating missing tables and arrays.

    Returns:
        Modified TOML content as string (preserves comments and formatting)

    Raises:
        KeyError: If an array index is out of range.
        TypeError: If the path goes through a value that has no children.
        ValueError: If the path names the whole file or the value cannot be stored.
    """
    data = tomlkit.parse(file_path.read_text(encoding="utf-8"))
    new_value = to_toml_value(value, key_path.text)
    # A table is never null, so there are always edits
    edits = set_edits(data, locate(data, key_path), new_value) or Edits()
    return serialize(edit_table(data, edits))


def delete_toml_key(file_path: Path, key_path: KeyPath) -> str:
    """Delete a key or array element from a TOML file.

    Returns:
        Modified TOML content as string (preserves comments and formatting)

    Raises:
        KeyError: If the path does not exist.
        TypeError: If the path goes through a value that has no children.
        ValueError: If the path names the whole file.
    """
    data = tomlkit.parse(file_path.read_text(encoding="utf-8"))
    *parents, last = locate_existing(data, key_path)
    return serialize(edit_table(data, Edits(removed={last}).within(tuple(parents))))
