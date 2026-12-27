"""TOML editing and serialization with tomlkit.

yq reads TOML, but its writer drops nulls, turns ``1.0`` into ``1`` when the
source is JSON, and emits invalid escapes for control characters. tomlkit writes
TOML correctly, and keeps comments and formatting when editing a file.
"""

from __future__ import annotations

import re
from collections.abc import Mapping, MutableMapping, MutableSequence
from typing import TYPE_CHECKING, Any

import orjson
import tomlkit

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
                parts.append(str(orjson.loads(f'"{text}"')))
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


def key_text(key: Any) -> str:
    """Return a YAML mapping key as text, spelled as in JSON output."""
    if key is None or isinstance(key, bool):
        return orjson.dumps(key).decode()
    return str(key)


def _toml_key(key: Any, path: str) -> str:
    """Return a mapping key as TOML text.

    Raises:
        TypeError: If the key is a list.
    """
    if isinstance(key, tuple):
        raise TypeError(f"TOML cannot use a list as a key (at '{path or '.'}')")
    return key_text(key)


def _to_toml_table(mapping: Mapping[Any, Any], path: str) -> dict[str, Any]:
    """Convert a mapping whose keys may not be strings.

    Raises:
        TypeError: If a key is a list.
        ValueError: If a value cannot be stored, or two keys become equal.
    """
    table: dict[str, Any] = {}
    for original_key, item in mapping.items():
        key = _toml_key(original_key, path)
        item_path = f"{path}.{key}" if path else key
        if key in table:
            raise ValueError(
                f"TOML keys are strings, so two keys would both be '{item_path}'"
            )
        table[key] = to_toml_value(item, item_path)
    return table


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
        return _to_toml_table(value, path)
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
    return tomlkit.dumps(to_toml_value(data))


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
    current: Any = data
    for part in parents:
        if (
            isinstance(part, str)
            and isinstance(current, MutableMapping)
            and part not in current
        ):
            current[part] = {}
        current = _get_child(current, part, key_path)

    if isinstance(last, int):
        if isinstance(current, MutableSequence) and last == len(current):
            current.append(new_value)
            return tomlkit.dumps(data)
        _get_child(current, last, key_path)
    elif not isinstance(current, MutableMapping):
        raise TypeError(f"Cannot set key '{last}' on a non-table value")
    current[last] = new_value
    return tomlkit.dumps(data)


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
    return tomlkit.dumps(data)
