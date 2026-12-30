"""Tell an agent that a ``.json`` file holds comments or trailing commas.

The JSON standard has neither, and programs disagree about them: Python's reader,
``check-jsonschema`` and the yq binary refuse them, while prettier reads them. This
server reads them too, by taking them out of the text when yq refuses it. The
note states that, names the choices, and leaves the choice to the agent. It is left
out where somebody already made the choice, by giving the file the JSON with Comments
language in ``.gitattributes``, or by its schema allowing what the file holds.
"""

from __future__ import annotations

import json
import re
import subprocess
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from mcp_json_yaml_toml.backends.base import YQBinaryNotFoundError
from mcp_json_yaml_toml.json_text import OutsideJson
from mcp_json_yaml_toml.schemas.models import UnusableSchemaError
from mcp_json_yaml_toml.services.git_reads import run_git
from mcp_json_yaml_toml.services.schema_validation import read_schema

if TYPE_CHECKING:
    from pathlib import Path

__all__ = ["JsonNote", "json_note", "may_hold_more"]

# What GitHub's linguist takes for the JSON with Comments language. Git keeps the value
# of an attribute as it stands, and whitespace ends it, so a name with spaces in it
# cannot be written there at all.
JSONC_LANGUAGES = frozenset({"json-with-comments", "jsonc"})

# What VS Code reads at the top of a schema, and through allOf, to allow each of them.
# It takes the first answer it finds, so a later allOf cannot overrule an earlier one.
COMMENT_KEYS = ("allowComments",)
COMMA_KEYS = ("allowTrailingCommas", "allowsTrailingCommas")


@dataclass(frozen=True, slots=True)
class JsonNote:
    """What to say about a ``.json`` file that holds more than JSON.

    Attributes:
        has: What the file holds, as words that follow its name.
        advice: Why that matters, and the choices, as its own sentences.
    """

    has: str
    advice: str


def may_hold_more(path: Path, outside: OutsideJson) -> bool:
    """Tell whether a file can need the note, before Git and its schema are read."""
    return bool(outside) and path.suffix.lower() == ".json"


def allowed_by(schema: Any, keys: tuple[str, ...]) -> bool | None:
    """Say what a schema allows under any of some keys, or None if it says nothing."""
    if not isinstance(schema, dict):
        return None
    for key in keys:
        if isinstance(allowed := schema.get(key), bool):
            return allowed
    for option in schema.get("allOf") or []:
        if (allowed := allowed_by(option, keys)) is not None:
            return allowed
    return None


def not_allowed(outside: OutsideJson, schema: Any) -> OutsideJson:
    """Leave out what a file's schema allows it to hold."""
    return OutsideJson(
        0 if allowed_by(schema, COMMENT_KEYS) else outside.comment_line,
        0 if allowed_by(schema, COMMA_KEYS) else outside.comma_line,
    )


def read_quietly(schema_file: Path | None) -> Any:
    """Read a schema to see what it allows, or nothing if it cannot be read."""
    if schema_file is None:
        return None
    try:
        return read_schema(schema_file)
    except (UnusableSchemaError, YQBinaryNotFoundError):
        return None


def language_attribute(path: Path) -> str | None:
    """Get the language that ``.gitattributes`` gives a file.

    Returns:
        The value, empty if the file is in a repository that gives it none, or None
        if the file is in no repository or Git cannot be run.
    """
    attribute = "linguist-language"
    try:
        printed = run_git(path.parent, "check-attr", "-z", attribute, "--", path.name)
    except (OSError, subprocess.SubprocessError):
        return None
    values = printed.decode(errors="replace").split("\0")[2:3]
    return values[0] if values else ""


def attribute_pattern(path: Path) -> str | None:
    """Write the ``.gitattributes`` pattern that names one file, or None without Git."""
    try:
        printed = run_git(path.parent, "rev-parse", "--show-toplevel")
        top = printed.decode().strip()
        relative = path.resolve().relative_to(top).as_posix()
    except (OSError, ValueError, subprocess.SubprocessError):
        return None
    pattern = re.sub(r"([\\*?\[])", r"\\\1", relative)
    if "/" not in pattern:
        # Without a slash, the pattern names the files of that name in every folder
        pattern = f"/{pattern}"
    return (
        json.dumps(pattern, ensure_ascii=False)
        if re.search(r"\s", pattern)
        else pattern
    )


def found_in(outside: OutsideJson) -> list[tuple[str, int]]:
    """Name what a file holds beyond JSON, with the line that each starts on."""
    lines = [
        ("comments", outside.comment_line),
        ("trailing commas", outside.comma_line),
    ]
    return [(name, line) for name, line in lines if line]


def json_note(
    path: Path, outside: OutsideJson, schema_file: Path | None
) -> JsonNote | None:
    """Say what a ``.json`` file holds beyond JSON, and name the choices about it.

    Args:
        path: The file.
        outside: What its text holds that JSON has not.
        schema_file: Its schema on this machine, also if that is only a guess.

    Returns:
        None for a file that holds none of it, for one that ``.gitattributes`` gives
        the JSON with Comments language, and for one whose schema allows what it holds.
    """
    if not may_hold_more(path, outside):
        return None
    language = language_attribute(path)
    if language is not None and language.lower() in JSONC_LANGUAGES:
        return None
    found = found_in(not_allowed(outside, read_quietly(schema_file)))
    if not found:
        return None
    has = " and ".join(f"{name} (first on line {line})" for name, line in found)
    named = " and ".join(name for name, _ in found)
    pattern = attribute_pattern(path) if language is not None else None
    return JsonNote(f"has {has}", advice(pattern, named))


def advice(pattern: str | None, named: str) -> str:
    """Say that programs disagree about what a file holds, and name the choices.

    Args:
        pattern: What names the file in ``.gitattributes``, or None if it is in no
            repository, where a line there would say nothing.
        named: What the file holds, as the words to put in the choices.
    """
    choices = []
    if pattern is not None:
        choices.append(
            f"to record that the {named} are intended, add "
            f"`{pattern} linguist-language=JSON-with-Comments` to `.gitattributes`, "
            "which turns this note off"
        )
    choices += ["rename the file to `.jsonc`", f"take the {named} out"]
    return (
        "The JSON standard has none, so whether this file can be read depends on the "
        f"program. Make the choice explicit: {'; or '.join(choices)}."
    )
