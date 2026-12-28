"""TOML editing and serialization with tomlkit.

yq reads TOML, but its writer drops nulls, turns ``1.0`` into ``1`` when the
source is JSON, and emits invalid escapes for control characters. tomlkit writes
TOML correctly, and keeps comments and formatting when editing a file.
"""

from __future__ import annotations

import re
from collections.abc import Mapping, MutableMapping, MutableSequence
from typing import TYPE_CHECKING, Any

import tomlkit
from tomlkit.items import AoT

from mcp_json_yaml_toml.json_utils import load_json

if TYPE_CHECKING:
    from pathlib import Path

_MIN_INTEGER = -(2**63)
_MAX_INTEGER = 2**63 - 1

_KEY_PATH_TOKEN_RE = re.compile(
    r"""
    \[(?P<index>-?\d+)\]
    | \["(?P<bracket_double>(?:[^"\\]|\\.)*)"\]
    | \['(?P<bracket_single>[^']*)'\]
    | \.?"(?P<double>(?:[^"\\]|\\.)*)"
    | \.?'(?P<single>[^']*)'
    | \.?(?P<bare>[^.\[\]"']+)
    """,
    re.VERBOSE,
)


def parse_key_path(key_path: str) -> list[str | int]:
    """Split a key path into keys and list indexes.

    Accepts the path forms yq does: ``a.b``, ``.a.b``, ``a[0].b``, ``a."b.c"``
    and ``a["b.c"]``.

    Raises:
        ValueError: If the path is empty or malformed.
    """
    parts: list[str | int] = []
    position = 0
    while position < len(key_path):
        match = _KEY_PATH_TOKEN_RE.match(key_path, position)
        if match is None or (position > 0 and match.group()[0] not in ".["):
            raise ValueError(f"Invalid key path '{key_path}' at position {position}")
        text = match[str(match.lastgroup)]
        match match.lastgroup:
            case "index":
                parts.append(int(text))
            case "double" | "bracket_double":
                parts.append(str(load_json(f'"{text}"')))
            case _:
                parts.append(text)
        position = match.end()
    if not parts:
        raise ValueError(f"Invalid key path '{key_path}': no key given")
    return parts


def _get_child(container: Any, part: str | int, key_path: str) -> Any:
    """Return the child of a table or array.

    Raises:
        KeyError: If the key or index does not exist.
        TypeError: If the container cannot hold this kind of key.
    """
    if isinstance(part, int):
        if not isinstance(container, MutableSequence):
            raise TypeError(f"Cannot use index [{part}] on a non-array value")
        if not -len(container) <= part < len(container):
            raise KeyError(f"Index [{part}] in '{key_path}' is out of range")
        return container[part]
    if not isinstance(container, MutableMapping):
        raise TypeError(f"Cannot navigate through non-table value to key '{part}'")
    if part not in container:
        raise KeyError(f"Key path '{key_path}' not found")
    return container[part]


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
    if isinstance(value, int) and not _MIN_INTEGER <= value <= _MAX_INTEGER:
        raise ValueError(f"TOML integers are limited to 64 bits (at '{path or '.'}')")
    return value


def dump_toml(data: Mapping[Any, Any]) -> str:
    """Serialize a mapping to TOML.

    Raises:
        TypeError: If a mapping key is a list.
        ValueError: If the data contains a value TOML cannot store.
    """
    return _serialize(to_toml_value(data))


def _serialize(data: Mapping[str, Any]) -> str:
    """Write TOML text, and check that a file can hold it before one is opened.

    Raises:
        ValueError: If a string has half of a surrogate pair.
    """
    content = tomlkit.dumps(data)
    content.encode("utf-8")
    return content


def _replace_item(items: list[Any], index: int, value: Any, key_path: str) -> list[Any]:
    """Return a list with one item replaced, or added one past the end.

    Raises:
        KeyError: If the index is out of range.
    """
    if index == len(items):
        return [*items, value]
    _get_child(items, index, key_path)
    items[index] = value
    return items


def set_toml_value(file_path: Path, key_path: str, value: Any) -> str:
    """Set a value in a TOML file, creating missing tables.

    An index one past the end of an array appends to it.

    Args:
        file_path: Path to TOML file
        key_path: Key path (e.g., "database.port" or "servers[0].port")
        value: Value to set

    Returns:
        Modified TOML content as string (preserves comments and formatting)

    Raises:
        KeyError: If an array index is out of range.
        TypeError: If the path goes through a value that has no children.
        ValueError: If the path is malformed or the value cannot be stored.
    """
    data = tomlkit.parse(file_path.read_text(encoding="utf-8"))
    *parents, last = parse_key_path(key_path)
    new_value = to_toml_value(value, key_path)
    owner: Any = None
    current: Any = data
    for part in parents:
        if (
            isinstance(part, str)
            and isinstance(current, MutableMapping)
            and part not in current
        ):
            current[part] = {}
        owner = current
        current = _get_child(current, part, key_path)

    if isinstance(last, int):
        if isinstance(current, AoT) and not isinstance(new_value, dict):
            # [[name]] syntax holds only tables, so a mixed array is written inline
            current = current.unwrap()
            owner[parents[-1]] = _replace_item(current, last, new_value, key_path)
            return _serialize(data)
        if isinstance(current, MutableSequence) and last == len(current):
            current.append(new_value)
            return _serialize(data)
        _get_child(current, last, key_path)
    elif not isinstance(current, MutableMapping):
        raise TypeError(f"Cannot set key '{last}' on a non-table value")
    current[last] = new_value
    return _serialize(data)


def delete_toml_key(file_path: Path, key_path: str) -> str:
    """Delete a key or array element from a TOML file.

    Args:
        file_path: Path to TOML file
        key_path: Key path (e.g., "database.port" or "servers[0]")

    Returns:
        Modified TOML content as string (preserves comments and formatting)

    Raises:
        KeyError: If the path does not exist.
        TypeError: If the path goes through a value that has no children.
        ValueError: If the path is malformed.
    """
    data = tomlkit.parse(file_path.read_text(encoding="utf-8"))
    *parents, last = parse_key_path(key_path)
    current: Any = data
    for part in parents:
        current = _get_child(current, part, key_path)
    _get_child(current, last, key_path)
    del current[last]
    return _serialize(data)
