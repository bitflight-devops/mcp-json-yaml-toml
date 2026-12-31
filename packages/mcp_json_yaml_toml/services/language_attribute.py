"""Read the language that ``.gitattributes`` gives a file, and say how to record one."""

from __future__ import annotations

import json
import re
import subprocess
from typing import TYPE_CHECKING

from mcp_json_yaml_toml.services.git_reads import run_git

if TYPE_CHECKING:
    from pathlib import Path

__all__ = [
    "JSONC_LANGUAGES",
    "is_other_language",
    "language_attribute",
    "way_to_record",
]

# Git ends the value at whitespace, so GitHub's linguist takes a hyphen for each space
JSONC_LANGUAGES = frozenset({"json-with-comments", "jsonc"})

# Linguist has more kinds of data than these, such as JSON5 and OASv3-yaml, and the name
# of each kind that fits a JSON, TOML or YAML file holds one of them
DATA_LANGUAGE_PARTS = ("json", "toml", "yaml", "yml")

# What Git prints for an attribute without a value
NO_LANGUAGE = frozenset({"set", "unset", "unspecified"})


def language_attribute(path: Path) -> str | None:
    """Get what Git says about a file's language, or None without a repository."""
    attribute = "linguist-language"
    try:
        printed = run_git(path.parent, "check-attr", "-z", attribute, "--", path.name)
    except (OSError, subprocess.SubprocessError):
        return None
    return printed.decode(errors="replace").split("\0")[2]


def is_other_language(language: str | None) -> bool:
    """Tell whether Git gives a file a language that is no kind of JSON, TOML or YAML."""
    if not language or language in NO_LANGUAGE:
        return False
    return not any(part in language.lower() for part in DATA_LANGUAGE_PARTS)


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


def way_to_record(path: Path, language: str | None, new_language: str) -> str | None:
    """Say how to give a file another language, or None if that does not work.

    Git goes by the name of the file, so ``path`` must not be a link to it.
    """
    if language is None:
        return None
    if language != "unspecified":
        # A line at the top can lose against the one that is there, such as in a subfolder
        return (
            "change the `linguist-language` that `.gitattributes` gives the file to "
            f"`{new_language}`"
        )
    pattern = attribute_pattern(path)
    return pattern and (
        f"add `{pattern} linguist-language={new_language}` to `.gitattributes` "
        "at the top of the repository"
    )
