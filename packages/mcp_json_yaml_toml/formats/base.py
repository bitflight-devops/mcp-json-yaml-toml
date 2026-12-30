"""Format detection, and content parsing for validation.

Pure utility functions that operate on format types and raw data.
Extracted from server.py to complete ARCH-02.
"""

from __future__ import annotations

import io
from collections import UserList
from pathlib import Path
from typing import Any

import tomlkit
from fastmcp.exceptions import ToolError
from tomlkit.items import Date, DateTime, Item, Time

from mcp_json_yaml_toml.backends.base import (
    FormatType,
    TOMLOutputError,
    YQExecutionError,
)
from mcp_json_yaml_toml.config import require_format_enabled
from mcp_json_yaml_toml.json_text import OutsideJson, read_json_with_comments
from mcp_json_yaml_toml.toml_utils import check_toml
from mcp_json_yaml_toml.uncertain_values import UnquotedDate
from mcp_json_yaml_toml.yaml_utils import (
    count_yaml_documents,
    load_yaml_documents,
    select_document,
)


class MultiDocumentYaml(UserList[Any]):
    """Marker type for true YAML multi-document parses, not single-doc sequences."""


def detect_file_format(file_path: str | Path) -> FormatType:
    """Detect format from file extension.

    Raises:
        ToolError: If format cannot be detected
    """
    path = Path(file_path)
    suffix = path.suffix.lower().lstrip(".")
    suffix = {"yml": "yaml", "jsonc": "json", "ndjson": "jsonl"}.get(suffix, suffix)

    try:
        return FormatType(suffix)
    except ValueError:
        valid_formats = [f.value for f in FormatType]
        raise ToolError(
            f"Cannot detect format from extension '.{suffix}'. "
            f"Supported formats: {', '.join(valid_formats)}"
        ) from None


def with_unquoted_dates(value: Any) -> Any:
    """Turn TOML data into plain data, but mark its dates and times."""
    match value:
        case dict():
            return {key: with_unquoted_dates(item) for key, item in value.items()}
        case list():
            return [with_unquoted_dates(item) for item in value]
        case Date() | DateTime() | Time():
            return UnquotedDate(value.as_string(), value.unwrap())
        case Item():
            return value.unwrap()
        case _:
            return value


def not_utf8(error: UnicodeDecodeError) -> str:
    """Say that a file is not UTF-8 text, and where it stops being so."""
    return f"it is not UTF-8 text (byte {error.start})"


def text_to_check(content: bytes, fmt: FormatType) -> str:
    """Decode what a file holds into the text to check.

    A line break is syntax in TOML, so TOML text keeps the breaks of the file. The
    readers of the other formats take a lone carriage return for a line break.

    Raises:
        ToolError: If the content is not UTF-8 text.
    """
    try:
        text = content.decode()
    except UnicodeDecodeError as e:
        raise ToolError(not_utf8(e)) from e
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
            documents = load_yaml_documents(content, for_check=True)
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
        ToolError: If parsing fails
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
    except Exception as e:
        raise ToolError(f"Failed to parse content for validation: {e}") from e


def resolve_file_path(file_path: str, *, must_exist: bool = True) -> Path:
    """Resolve and validate a file path.

    Args:
        file_path: Raw file path string from tool input.
        must_exist: If True (default), raise ToolError unless the path is
            an existing file.

    Returns:
        Resolved absolute Path.

    Raises:
        ToolError: If must_exist is True and the path does not exist or is a folder.
    """
    path = Path(file_path).expanduser().resolve()
    if must_exist and not path.exists():
        raise ToolError(f"File not found: {file_path}")
    if must_exist and path.is_dir():
        raise ToolError(f"Not a file but a folder: {file_path}")
    return path


def should_fallback_toml_to_json(
    error: YQExecutionError, *, output_format_explicit: bool
) -> bool:
    """Check if a result that TOML cannot represent should be returned as JSON.

    Lists, for example, are not valid TOML documents. When the caller did not ask
    for TOML, and got it only because the file is TOML, JSON is the better answer.

    Args:
        error: The error from the failed execution.
        output_format_explicit: Whether the user explicitly requested the output format.

    Returns:
        True if the caller should retry with FormatType.JSON output.
    """
    return isinstance(error, TOMLOutputError) and not output_format_explicit


def validate_document_index(document_index: int | None) -> int | None:
    """Validate optional YAML document index."""
    if document_index is None:
        return None
    if document_index < 0:
        raise ToolError("document_index must be >= 0")
    return document_index


def validate_document_index_for_file(
    file_path: str | Path, input_format: FormatType, document_index: int | None
) -> int | None:
    """Validate document_index against the document count for the target file."""
    validated_index = validate_document_index(document_index)
    if validated_index is None:
        return None

    if input_format != FormatType.YAML:
        raise ToolError("document_index is only supported for YAML input files")
    path = Path(file_path)
    try:
        document_count = count_yaml_documents(path.read_text(encoding="utf-8"))
    except YQExecutionError as e:
        raise ToolError(f"Cannot count the documents in {path}: {e}") from e
    if validated_index >= document_count:
        raise ToolError(
            f"Document index {validated_index} out of range (found {document_count} documents)"
        )
    return validated_index


def wrap_expression_for_document(expression: str, document_index: int | None) -> str:
    """Wrap a yq expression to target a specific document index."""
    return select_document(expression, validate_document_index(document_index))


def check_input_file(
    path: Path, document_index: int | None = None
) -> tuple[FormatType, int | None]:
    """Get the format of a file that a tool may read, and a document index it has.

    Raises:
        ToolError: If the format is unknown or disabled, or the document is missing.
    """
    input_format = detect_file_format(path)
    require_format_enabled(input_format)
    return input_format, validate_document_index_for_file(
        path, input_format, document_index
    )


def check_single_document_file(path: Path) -> FormatType:
    """Get the format of a file for a tool that works on one document.

    Raises:
        ToolError: If the format is unknown or disabled, or if it is JSON Lines.
    """
    input_format, _ = check_input_file(path)
    if input_format == FormatType.JSONL:
        raise ToolError(
            f"{path} is a JSON Lines file, and this tool needs a file with one document. "
            "data_query reads its records, and can return them as JSON or YAML"
        )
    return input_format


__all__ = [
    "MultiDocumentYaml",
    "check_input_file",
    "check_single_document_file",
    "detect_file_format",
    "not_utf8",
    "parse_content_for_validation",
    "resolve_file_path",
    "should_fallback_toml_to_json",
    "text_to_check",
    "validate_document_index_for_file",
    "wrap_expression_for_document",
]
