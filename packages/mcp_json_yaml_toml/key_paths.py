"""The rules of key paths, which are the same for JSON, YAML, and TOML.

A key path names one value in a file, such as ``servers[0].name``. It is never a yq
expression.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import TypeGuard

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

# In a yq key, "*" and "?" are wildcards, and "" also matches a list used as a key.
WILDCARD_RE = re.compile(r"[*?]|\A\Z")

YQ_ESCAPES = str.maketrans({"\\": "\\" * 4, '"': '\\"', "\n": "\\n", "\r": "\\r"})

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


def yq_string(text: str) -> str:
    r"""Write text as a yq string.

    yq unescapes a string twice, except that it reads ``\\(`` only once. It has no
    escape for most control characters, but accepts them as they are.
    """
    escaped = text.translate(YQ_ESCAPES).replace("\\" * 4 + "(", "\\" * 2 + "(")
    return f'"{escaped}"'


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
