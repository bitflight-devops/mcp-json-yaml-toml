"""Tell an agent that a ``.json`` file holds comments or trailing commas."""

from __future__ import annotations

import json
import re
import subprocess
from typing import TYPE_CHECKING, Any

from mcp_json_yaml_toml.backends.base import YQBinaryNotFoundError
from mcp_json_yaml_toml.json_text import OutsideJson
from mcp_json_yaml_toml.schemas.models import UnusableSchemaError
from mcp_json_yaml_toml.services.git_reads import run_git
from mcp_json_yaml_toml.services.schema_validation import read_schema

if TYPE_CHECKING:
    from pathlib import Path

__all__ = ["json_note", "may_hold_more"]

# What GitHub's linguist takes for the JSON with Comments language. Git keeps the value
# of an attribute as it stands, and whitespace ends it, so a name with spaces in it
# cannot be written there at all.
JSONC_LANGUAGES = frozenset({"json-with-comments", "jsonc"})

# What VS Code reads at the top of a schema, and through allOf, to allow each of them.
# It takes the first answer it finds, so a later allOf cannot overrule an earlier one.
COMMENT_KEYS = ("allowComments",)
COMMA_KEYS = ("allowTrailingCommas", "allowsTrailingCommas")


def may_hold_more(path: Path, outside: OutsideJson) -> bool:
    """Tell whether a file can need the note."""
    return bool(outside) and path.suffix.lower() == ".json"


def allowed_by(schema: Any, keys: tuple[str, ...]) -> bool | None:
    """Say what a schema allows under any of some keys, or None if it says nothing."""
    if not isinstance(schema, dict):
        return None
    for key in keys:
        if isinstance(allowed := schema.get(key), bool):
            return allowed
    options = schema.get("allOf")
    for option in options if isinstance(options, list) else ():
        if (allowed := allowed_by(option, keys)) is not None:
            return allowed
    return None


def not_allowed(outside: OutsideJson, schema: Any) -> OutsideJson:
    """Leave out what a file's schema allows it to hold."""
    return OutsideJson(
        None if allowed_by(schema, COMMENT_KEYS) else outside.comment_line,
        None if allowed_by(schema, COMMA_KEYS) else outside.comma_line,
    )


def read_quietly(schema_file: Path | None) -> Any:
    """Read a schema, or nothing if it cannot be read."""
    if schema_file is None:
        return None
    try:
        return read_schema(schema_file)
    except (UnusableSchemaError, YQBinaryNotFoundError):
        return None


def language_attribute(path: Path) -> str | None:
    """Get what Git says about a file's language, or None without a repository."""
    attribute = "linguist-language"
    try:
        printed = run_git(path.parent, "check-attr", "-z", attribute, "--", path.name)
    except (OSError, subprocess.SubprocessError):
        return None
    return printed.decode(errors="replace").split("\0")[2]


def attribute_pattern(path: Path) -> str | None:
    """Write the ``.gitattributes`` pattern that names one file."""
    try:
        printed = run_git(path.parent, "rev-parse", "--show-toplevel")
        top = printed.decode().strip()
        relative = path.relative_to(top).as_posix()
    except (OSError, ValueError, subprocess.SubprocessError):
        return None
    pattern = re.sub(r"([\\*?\[])", r"\\\1", relative)
    if "/" not in pattern or pattern.startswith(("#", "!", '"')):
        # A pattern without a slash names the files of that name in every folder, and
        # Git takes each of these marks at the start for something else than a name
        pattern = f"/{pattern}"
    return (
        json.dumps(pattern, ensure_ascii=False)
        if re.search(r"\s", pattern)
        else pattern
    )


def way_to_record(path: Path, language: str | None) -> str | None:
    """Say how to give a file the language, or None if that does not work.

    Args:
        path: The file.
        language: What Git says about its language, or None without a repository.
    """
    if language is None:
        return None
    if language != "unspecified":
        # A line at the top can lose against the one that is there, such as in a subfolder
        return (
            "change the `linguist-language` that `.gitattributes` gives the file to "
            "`JSON-with-Comments`"
        )
    pattern = attribute_pattern(path)
    return pattern and (
        f"add `{pattern} linguist-language=JSON-with-Comments` to `.gitattributes` "
        "at the top of the repository"
    )


def found_in(outside: OutsideJson) -> list[tuple[str, int]]:
    """Name what a file holds beyond JSON, with the line that each starts on."""
    lines = [
        ("comments", outside.comment_line),
        ("trailing commas", outside.comma_line),
    ]
    return [(name, line) for name, line in lines if line is not None]


def json_note(path: Path, outside: OutsideJson, schema_file: Path | None) -> str:
    """Say what a ``.json`` file holds beyond JSON, and name the choices about it.

    Args:
        path: The file, not a link to it, because Git goes by the name of the file.
        outside: What to name.
        schema_file: The schema of the file, which can allow it, or None.

    Returns:
        Words that follow the path, or nothing if there is no choice to make.
    """
    if not may_hold_more(path, outside):
        return ""
    language = language_attribute(path)
    if language is not None and language.lower() in JSONC_LANGUAGES:
        return ""
    found = found_in(not_allowed(outside, read_quietly(schema_file)))
    if not found:
        return ""
    has = " and ".join(f"{name} (first on line {line})" for name, line in found)
    named = " and ".join(name for name, _ in found)
    choices = ["rename the file to `.jsonc`", f"take the {named} out"]
    if record := way_to_record(path, language):
        choices.insert(
            0,
            f"to record that the {named} are intended, {record}, "
            "which turns this note off",
        )
    return (
        f"has {has}. The JSON standard has none, so whether this file can be read "
        f"depends on the program. Make the choice explicit: {'; or '.join(choices)}."
    )
