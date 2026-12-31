"""Tell an agent that a ``.json`` file holds comments or trailing commas."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from mcp_json_yaml_toml.backends.base import YQBinaryNotFoundError
from mcp_json_yaml_toml.json_text import OutsideJson
from mcp_json_yaml_toml.schemas.models import UnusableSchemaError
from mcp_json_yaml_toml.services.language_attribute import (
    JSONC_LANGUAGES,
    language_attribute,
    way_to_record,
)
from mcp_json_yaml_toml.services.schema_validation import read_schema

if TYPE_CHECKING:
    from pathlib import Path

__all__ = ["json_note", "may_hold_more"]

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
    if record := way_to_record(path, language, "JSON-with-Comments"):
        choices.insert(
            0,
            f"to record that the {named} are intended, {record}, "
            "which turns this note off",
        )
    return (
        f"has {has}. The JSON standard has none, so whether this file can be read "
        f"depends on the program. Make the choice explicit: {'; or '.join(choices)}."
    )
