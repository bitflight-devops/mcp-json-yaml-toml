"""Format detection, and content parsing for validation.

Pure utility functions that operate on format types and raw data.
"""

from __future__ import annotations

import io
from collections import UserList
from pathlib import Path
from typing import Any

import tomlkit

from mcp_json_yaml_toml.backends.base import FormatType, YQBinaryNotFoundError
from mcp_json_yaml_toml.errors import InputError
from mcp_json_yaml_toml.json_text import OutsideJson, read_json_with_comments
from mcp_json_yaml_toml.toml_utils import check_toml, with_unquoted_dates
from mcp_json_yaml_toml.yaml_utils import load_yaml_documents


class MultiDocumentYaml(UserList[Any]):
    """Marker type for true YAML multi-document parses, not single-doc sequences."""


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


def not_utf8(error: UnicodeDecodeError) -> str:
    """Say that a file is not UTF-8 text, and where it stops being so."""
    return f"it is not UTF-8 text (byte {error.start})"


def text_to_check(content: bytes, fmt: FormatType) -> str:
    """Decode what a file holds into the text to check.

    A line break is syntax in TOML, so TOML text keeps the breaks of the file. The
    readers of the other formats take a lone carriage return for a line break.

    Raises:
        InputError: If the content is not UTF-8 text.
    """
    try:
        text = content.decode()
    except UnicodeDecodeError as e:
        raise InputError(not_utf8(e)) from e
    if fmt == FormatType.TOML:
        return text
    return io.StringIO(text, newline=None).read()


def parse_content(content: str, fmt: FormatType) -> tuple[Any | None, OutsideJson]:
    """Parse content for the check against a schema.

    YAML has no date type, so a date in YAML is its text in the file. A date in TOML is
    an ``UnquotedDate``.

    A single YAML document is returned directly; several become a
    ``MultiDocumentYaml``. The value is None for empty YAML and unsupported formats.
    """
    match fmt:
        case FormatType.JSON:
            return read_json_with_comments(content)
        case FormatType.YAML:
            documents = load_yaml_documents(content)
            if len(documents) > 1:
                return MultiDocumentYaml(documents), OutsideJson()
            return (documents[0] if documents else None), OutsideJson()
        case FormatType.TOML:
            return with_unquoted_dates(tomlkit.parse(content)), OutsideJson()
        case _:
            return None, OutsideJson()


def parse_content_for_validation(
    content: str, input_format: FormatType | str
) -> tuple[Any | None, OutsideJson]:
    """Parse content string into data structure for schema validation.

    tomlkit reads TOML that other programs refuse, so tomllib judges TOML text first.

    Returns:
        The parsed value, None if the format is not recognized, and its OutsideJson

    Raises:
        InputError: If parsing fails
        YQBinaryNotFoundError: If there is no yq to read YAML with
    """
    try:
        fmt = (
            FormatType(input_format)
            if not isinstance(input_format, FormatType)
            else input_format
        )
    except ValueError:
        return None, OutsideJson()

    try:
        if fmt == FormatType.TOML:
            check_toml(content)
        return parse_content(content, fmt)
    except YQBinaryNotFoundError:
        raise
    except Exception as e:
        raise InputError(str(e)) from e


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


__all__ = [
    "MultiDocumentYaml",
    "detect_file_format",
    "not_utf8",
    "parse_content_for_validation",
    "resolve_file_path",
    "text_to_check",
]
