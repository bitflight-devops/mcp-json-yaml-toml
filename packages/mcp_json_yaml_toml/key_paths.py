"""The rules of key paths, which are the same for JSON, YAML, and TOML.

A key path names one value in a file, such as ``servers[0].name``. It is never a yq
expression.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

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
