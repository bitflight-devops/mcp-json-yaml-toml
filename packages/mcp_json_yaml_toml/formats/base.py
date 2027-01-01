"""What the path of a file says: its format, and whether the file is there."""

from __future__ import annotations

from pathlib import Path

from mcp_json_yaml_toml.backends.base import FormatType
from mcp_json_yaml_toml.errors import InputError


def detect_file_format(file_path: str | Path) -> FormatType:
    """Detect format from file extension.

    Raises:
        InputError: If format cannot be detected
    """
    path = Path(file_path)
    suffix = path.suffix.lower().lstrip(".")
    suffix = {"yml": "yaml", "jsonc": "json", "ndjson": "jsonl"}.get(suffix, suffix)

    try:
        return FormatType(suffix)
    except ValueError:
        valid_formats = [f.value for f in FormatType]
        raise InputError(
            f"Cannot detect format from extension '.{suffix}'. "
            f"Supported formats: {', '.join(valid_formats)}"
        ) from None


def resolve_file_path(file_path: str, *, must_exist: bool = True) -> Path:
    """Resolve and validate a file path.

    Args:
        file_path: Raw file path string from tool input.
        must_exist: If True (default), raise InputError unless the path is
            an existing file.

    Returns:
        Resolved absolute Path.

    Raises:
        InputError: If must_exist is True and the path does not exist or is a folder.
    """
    path = Path(file_path).expanduser().resolve()
    if must_exist and not path.exists():
        raise InputError(f"File not found: {file_path}")
    if must_exist and path.is_dir():
        raise InputError(f"Not a file but a folder: {file_path}")
    return path


__all__ = ["detect_file_format", "resolve_file_path"]
