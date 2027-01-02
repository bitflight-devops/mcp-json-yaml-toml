"""Tell an agent that a ``.json`` file holds comments or trailing commas."""

from __future__ import annotations

from typing import TYPE_CHECKING

from mcp_json_yaml_toml.services.git_reads import attribute_line, read_attribute

if TYPE_CHECKING:
    from pathlib import Path

__all__ = ["json_note"]

# What GitHub's linguist takes for the JSON with Comments language. Git keeps the value
# of an attribute as it stands, and whitespace ends it, so a name with spaces in it
# cannot be written there at all.
JSONC_LANGUAGES = frozenset({"json-with-comments", "jsonc"})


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
    line = attribute_line(path, "linguist-language=JSON-with-Comments")
    return line and f"add {line}"


def json_note(path: Path, comment: int | None, comma: int | None) -> str:
    """Say what a ``.json`` file holds beyond JSON, and name the choices about it.

    Args:
        path: The file, or a link to it.
        comment: The line of its first comment, or None if there is none to name.
        comma: The line of its first trailing comma, in the same way.

    Returns:
        Words that follow the path, or nothing if there is no choice to make.
    """
    lines = {"comments": comment, "trailing commas": comma}
    found = {name: line for name, line in lines.items() if line is not None}
    if not found:
        return ""
    path = path.resolve()  # Git goes by the name of the file
    language = read_attribute(path, "linguist-language")
    if language is not None and language.lower() in JSONC_LANGUAGES:
        return ""
    has = " and ".join(f"{name} (first on line {line})" for name, line in found.items())
    named = " and ".join(found)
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
