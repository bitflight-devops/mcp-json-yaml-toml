"""What the path of a file says: its format, and whether the file is there.

A reply names a file as the caller did, and a public pattern can fit the name of a link. So
only who reads the file follows a link.
"""

from __future__ import annotations

from pathlib import Path

from mcp_json_yaml_toml.backends.base import FormatType
from mcp_json_yaml_toml.errors import InputError

# The endings that the program reads too, in small or capital letters
ENDINGS = {
    ".json": FormatType.JSON,
    ".jsonc": FormatType.JSON,
    ".jsonl": FormatType.JSONL,
    ".ndjson": FormatType.JSONL,
    ".yaml": FormatType.YAML,
    ".yml": FormatType.YAML,
    ".toml": FormatType.TOML,
}


def file_to_read(path: Path) -> Path:
    """Follow a link, unless the name of the file that it leads to says no format."""
    real_path = path.resolve()
    return real_path if real_path.suffix.lower() in ENDINGS else path


def known_format(path: Path) -> FormatType | None:
    """Get the format of a file, or None if neither its name nor that of a link says it."""
    return ENDINGS.get(file_to_read(path).suffix.lower())


def detect_file_format(path: Path) -> FormatType:
    """Get the format of a file.

    Raises:
        InputError: If its name does not say it.
    """
    if found := known_format(path):
        return found
    raise InputError(
        f"Cannot detect format from extension '{path.suffix}'. "
        f"Supported formats: {', '.join(dict.fromkeys(ENDINGS.values()))}"
    )


def full_path(file_path: str, *, must_exist: bool = True) -> Path:
    """Get the full path of a file that a caller names, without following a link.

    Args:
        file_path: Raw file path string from tool input.
        must_exist: If True (default), raise InputError unless the path is
            an existing file.

    Raises:
        InputError: If must_exist is True and the path does not exist or is a folder.
    """
    path = Path(file_path).expanduser().absolute()
    if must_exist and not path.exists():
        raise InputError(f"File not found: {file_path}")
    if must_exist and path.is_dir():
        raise InputError(f"Not a file but a folder: {file_path}")
    return path


__all__ = ["detect_file_format", "file_to_read", "full_path", "known_format"]
