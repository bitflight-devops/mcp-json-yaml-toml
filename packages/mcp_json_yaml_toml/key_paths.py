"""The rules of key paths, which are the same for JSON, YAML, and TOML.

A key path names one value in a file, such as ``servers[0].name``. It is never a yq
expression. ``locate`` decides where a path leads in a document, and the
``*_expression`` functions write the yq expressions for it.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any, TypeGuard
from uuid import uuid4

from mcp_json_yaml_toml.json_utils import load_json

HEX = "[0-9a-fA-F]"
BARE = r"""[^\s.\[\]{}()|,;=!*?"'\\]+"""
QUOTED = (
    rf'"([^"\\\x00-\x1f]|\\["\\/bfnrt]|\\u{HEX}{HEX}{HEX}{HEX})*"'
    r"|'[^']*'"
)
INDEX = "-?[0-9]+"
BRACKET = rf"\[({INDEX}|{QUOTED})\]"

# The KEY_PATH constraint uses this, so it needs syntax that regex_prefix supports.
KEY_PATH_PATTERN = (
    rf"\.?({BARE}|{QUOTED}|{BRACKET})(\.({BARE}|{QUOTED}|{BRACKET})|{BRACKET})*"
)

PART_RE = re.compile(rf"\[(?P<index>{INDEX})\]|(?P<quoted>{QUOTED})|(?P<bare>{BARE})")
DIGITS_RE = re.compile(r"[0-9]+")

# In a yq key, "*" and "?" are wildcards, and "" also matches a list used as a key.
WILDCARD_RE = re.compile(r"[*?]|\A\Z")

JSON_STRING_RE = re.compile(r'"(?:\\.|[^"\\])*+"')
BETWEEN_BACKSLASHES_RE = re.compile(r"(?<=\\)(?=\\)")
YQ_ESCAPES = str.maketrans({"\\": "\\\\", '"': '\\"', "\n": "\\n", "\r": "\\r"})
YQ_IS_VALUE = '(kind == "scalar" and tag != "!!null")'

KEY_PATH_HELP = (
    "A key path is like servers[0].name. Quote a key that has special characters, like "
    'files["a.txt"]. For a yq expression, use data_query.'
)


@dataclass(frozen=True)
class KeyPath:
    """A parsed key path, without parts if it names the whole file.

    A part is an ``int`` only if it was written as an index, such as ``[0]``.
    """

    text: str
    parts: tuple[str | int, ...]


@dataclass(frozen=True)
class Location:
    """Where a key path leads in one document.

    List positions are counted from the start. The first missing part belongs in the
    container at ``found``, and the others in new containers.
    """

    found: tuple[str | int, ...]
    missing: tuple[str | int, ...]


def parse_key_path(text: str) -> KeyPath:
    """Split a key path into its parts.

    Raises:
        ValueError: If the text is not a key path.
    """
    if text in {"", "."}:
        return KeyPath(text, ())
    if not re.fullmatch(KEY_PATH_PATTERN, text):
        raise ValueError(f"'{text}' is not a key path. {KEY_PATH_HELP}")
    parts: list[str | int] = []
    for match in PART_RE.finditer(text):
        if match["index"]:
            parts.append(int(match["index"]))
        elif match["bare"]:
            parts.append(match["bare"])
        elif match["quoted"].startswith('"'):
            parts.append(load_json(match["quoted"]))
        else:
            parts.append(match["quoted"][1:-1])
    return KeyPath(text, tuple(parts))


def parse_alias_key(key: str, marker: str) -> tuple[str, str, str] | None:
    """Get ``(kind, anchor, resolved)`` from a key tagged by ``skeleton_expression``."""
    if not key.startswith(marker):
        return None
    body = key[len(marker) :]
    anchor, _, resolved = body[1:].partition(marker)
    return body[:1], anchor, resolved


def check_alias_key(
    container: Mapping[str, Any],
    part: str,
    key_path: KeyPath,
    alias_marker: str,
    *,
    creating: bool,
) -> None:
    """Reject a key that hits a YAML alias key or its anchor name in yq.

    Raises:
        ValueError: If ``part`` names an alias key in ``container`` or collides with
            the anchor name of one that yq would edit instead.
    """
    exists = part in container
    aliases = [
        parsed
        for key in container
        if isinstance(key, str) and (parsed := parse_alias_key(key, alias_marker))
    ]
    if not exists:
        for kind, anchor, resolved in aliases:
            if kind == "s" and resolved == part:
                raise ValueError(
                    f"Key '{part}' of '{key_path.text}' is a YAML alias (*{anchor}) "
                    "and cannot be edited"
                )
    if exists or creating:
        for _, anchor, _ in aliases:
            if anchor == part:
                raise ValueError(
                    f"Key '{part}' of '{key_path.text}' shares its name with YAML "
                    f"alias key *{anchor} and cannot be edited"
                )


def resolve_part(
    container: Any,
    part: str | int,
    key_path: KeyPath,
    alias_marker: str | None = None,
    *,
    creating: bool = True,
) -> tuple[str | int, bool, Any]:
    """Get the key or list position that a part names, whether it exists, and its value.

    ``None`` is an empty container of the kind that the part needs.

    Raises:
        KeyError: If a list position is more than one past the end.
        TypeError: If the container is a value, or has no children of this kind.
        ValueError: If the part hits a YAML alias key or its anchor name.
    """
    if container is None:
        container = [] if isinstance(part, int) else {}
    if isinstance(container, list):
        if isinstance(part, str) and not DIGITS_RE.fullmatch(part):
            raise TypeError(f"Cannot use key '{part}' of '{key_path.text}' on a list")
        length = len(container)
        position = int(part) + length if int(part) < 0 else int(part)
        if not 0 <= position <= length:
            raise KeyError(
                f"Index [{part}] of '{key_path.text}' is out of range, because the "
                f"list has {length} items"
            )
        exists = position < length
        return position, exists, container[position] if exists else None
    if not isinstance(container, Mapping):
        raise TypeError(
            f"Cannot use '{part}' of '{key_path.text}' on a value that is not a list "
            "or a mapping"
        )
    if isinstance(part, int):
        raise TypeError(f"Cannot use index [{part}] of '{key_path.text}' on a mapping")
    if alias_marker is not None:
        check_alias_key(container, part, key_path, alias_marker, creating=creating)
    return part, part in container, container.get(part)


def locate(
    data: Any,
    key_path: KeyPath,
    alias_marker: str | None = None,
    *,
    creating: bool = True,
) -> Location:
    """Find which parts of a key path exist in a document, and which to create.

    Raises:
        KeyError: If a list position is more than one past the end.
        TypeError: If the path goes through a value, or uses the wrong kind of part.
        ValueError: If the path names the whole document, or hits a YAML alias key.
    """
    if not key_path.parts:
        raise ValueError(f"'{key_path.text}' names the whole file. Name a key in it")
    found: list[str | int] = []
    missing: list[str | int] = []
    current = data
    for part in key_path.parts:
        key, exists, current = resolve_part(
            current, part, key_path, alias_marker, creating=creating
        )
        (found if exists else missing).append(key)
    return Location(tuple(found), tuple(missing))


def locate_existing(
    data: Any, key_path: KeyPath, alias_marker: str | None = None
) -> tuple[str | int, ...]:
    """Get the parts that lead to an existing value, as ``locate`` finds them.

    Raises:
        KeyError: If the value does not exist.
        TypeError: If the path goes through a value, or uses the wrong kind of part.
        ValueError: If the path names the whole document, or hits a YAML alias key.
    """
    location = locate(data, key_path, alias_marker, creating=False)
    if location.missing:
        raise KeyError(f"Key path '{key_path.text}' not found")
    return location.found


def yq_string(text: str) -> str:
    """Write text as a yq string.

    Some yq versions turn two backslashes into one after they unescape a string, so
    they are written in separate strings. yq has no escape for most control
    characters, but accepts them as they are.
    """
    pieces = BETWEEN_BACKSLASHES_RE.split(text)
    joined = " + ".join(f'"{piece.translate(YQ_ESCAPES)}"' for piece in pieces)
    return joined if len(pieces) == 1 else f"({joined})"


def yq_literal(json_text: str) -> str:
    r"""Write JSON text as a yq expression with the same value.

    yq would evaluate or change some JSON strings, such as ``"\\\\(1 + 1)"``.
    """
    return JSON_STRING_RE.sub(lambda match: yq_string(load_json(match[0])), json_text)


def is_wildcard(part: str | int) -> TypeGuard[str]:
    """Check whether a part is a key that yq would also match with other keys."""
    return isinstance(part, str) and WILDCARD_RE.search(part) is not None


def yq_subscripts(parts: tuple[str | int, ...]) -> str:
    """Write parts as yq subscripts, in which a key can act as a wildcard."""
    return "".join(
        f"[{part if isinstance(part, int) else yq_string(part)}]" for part in parts
    )


def yq_key_test(pattern: str) -> str:
    """Write the yq test that a whole key matches a regular expression."""
    return f"(key | to_string | test({yq_string(f'^{pattern}$')}))"


def exact_pattern(name: str) -> str:
    """Get the regular expression that matches only this name, without wildcards."""
    return re.sub(r"[^0-9A-Za-z]", lambda match: f"\\x{{{ord(match[0]):x}}}", name)


def yq_path(parts: tuple[str | int, ...]) -> str:
    """Write the yq path to an existing value."""
    path = "."
    for part in parts:
        if is_wildcard(part):
            path = f"({path} | .[] | select({yq_key_test(exact_pattern(part))}))"
        else:
            path += yq_subscripts((part,))
    return path


def read_expression(key_path: KeyPath) -> str:
    """Write the yq expression that reads a key path."""
    return yq_path(key_path.parts)


def delete_expression(found: tuple[str | int, ...]) -> str:
    """Write the yq expression that deletes an existing value."""
    path = yq_path(found)
    if isinstance(found[-1], int):
        return f"del({path})"
    # yq does not delete a key that is a number, so it becomes text first. yq does not
    # find a mapping whose key is an alias, and without the test it would create one.
    exists = f'select({yq_path(found[:-1])} | tag != "!!null")'
    return f'({exists} | {path} | key) tag = "!!str" | del({path})'


def set_expression(location: Location, json_value: str) -> str:
    """Write the yq expression that sets a value, and creates the parts it needs."""
    container = yq_path(location.found)
    value = yq_literal(json_value)
    name = location.missing[0] if location.missing else None
    if name is None or not is_wildcard(name):
        return f"{container}{yq_subscripts(location.missing)} = {value}"
    # yq would set the keys that match the name, so the new key gets its name last
    new = f'{container}["{uuid4().hex}"]'
    return (
        f"{new}{yq_subscripts(location.missing[1:])} = {value} "
        f"| ({new} | key) = {yq_string(name)}"
    )


def yq_child_test(part: str | int) -> str:
    """Write a yq test that the child named by a part passes. Others can pass it too."""
    if isinstance(part, int) and part < 0:
        return f"(key == ((parent | length) - {-part}))"
    name = str(part)
    if DIGITS_RE.fullmatch(name):
        return yq_key_test(f"0*{int(name)}")
    return yq_key_test(exact_pattern(name))


def alias_key_marker_step(marker: str) -> str:
    """Write the yq step that tags each YAML alias key with its anchor and key text."""
    return (
        '(... | select(is_key and kind == "alias")) |= '
        f'(alias as $a | explode(.) | if kind == "scalar" then '
        f'"{marker}s" + $a + "{marker}" + to_string '
        f'else "{marker}c" + $a + "{marker}" end)'
    )


def skeleton_expression(key_path: KeyPath, alias_marker: str | None) -> str:
    """Write the yq expression for what ``locate`` needs to know of each document.

    It tags alias keys when ``alias_marker`` is set, resolves aliases, and puts 0 in
    place of every value and of every container off the path. The result fits in JSON,
    which cannot hold values such as ``.inf``.
    """
    steps = [alias_key_marker_step(alias_marker)] if alias_marker is not None else []
    steps.extend(["explode(.)", f"select{YQ_IS_VALUE} = 0"])
    children = "."
    for depth, part in enumerate(key_path.parts, start=1):
        # yq turns null into a list when asked for its children
        children += ' | select(kind != "scalar") | .[]'
        if is_wildcard(part):
            # JSON shows a list that is used as a key as "", like an empty key
            steps.append(f'del({children} | select((key | kind) != "scalar"))')
        unneeded = children
        if depth < len(key_path.parts):
            unneeded += f" | select(({yq_child_test(part)} | not) or {YQ_IS_VALUE})"
        steps.append(f"({unneeded}) = 0")
    return " | ".join(steps)
