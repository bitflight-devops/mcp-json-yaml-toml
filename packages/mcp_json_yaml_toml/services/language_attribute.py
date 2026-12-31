"""Read the language that ``.gitattributes`` gives a file, and say how to record one.

GitHub's linguist reads the same attribute, so the names are the ones that it knows.
"""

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

# What GitHub's linguist takes for the JSON with Comments language. Git keeps the value
# of an attribute as it stands, and whitespace ends it, so a name with spaces in it
# cannot be written there at all.
JSONC_LANGUAGES = frozenset({"json-with-comments", "jsonc"})

# The languages of the formats that this server reads
DATA_LANGUAGES = JSONC_LANGUAGES | {"json", "jsonl", "toml", "yaml", "yml"}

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
    """Tell whether Git gives a file a language that is none of this server's formats."""
    return bool(language) and language.lower() not in DATA_LANGUAGES | NO_LANGUAGE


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

    Args:
        path: The file, not a link to it, because Git goes by the name of the file.
        language: What Git says about its language, or None without a repository.
        new_language: The language to give it, as ``.gitattributes`` writes it.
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
