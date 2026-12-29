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
    location = locate(data, key_path)
    new_value = to_toml_value(value, key_path.text)
    for part in reversed(location.missing[1:]):
        new_value = [new_value] if isinstance(part, int) else {part: new_value}
    *parents, last = (*location.found, *location.missing[:1])
    owner: Any = None
    current: Any = data
    for part in parents:
        owner, current = current, current[part]

    # [[name]] syntax holds only tables, so a mixed array is written inline
    is_mixed = isinstance(current, AoT) and not isinstance(new_value, dict)
    if is_mixed:
        current = current.unwrap()
    if isinstance(current, list) and location.missing:
        current.append(new_value)
    else:
        current[last] = new_value
    if is_mixed:
        owner[parents[-1]] = current
    return serialize(data)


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
    current: Any = data
    for part in parents:
        current = current[part]
    del current[last]
    return serialize(data)
