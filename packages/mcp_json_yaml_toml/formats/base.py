"""Format detection, content parsing for validation, and value parsing for SET operations.

Pure utility functions that operate on format types and raw data.
Extracted from server.py to complete ARCH-02.
"""

from __future__ import annotations

from collections import UserList
from pathlib import Path
from typing import Any, Literal

import tomlkit
from fastmcp.exceptions import ToolError

from mcp_json_yaml_toml.backends.base import (
    FormatType,
    TOMLOutputError,
    YQExecutionError,
)
from mcp_json_yaml_toml.config import require_format_enabled
from mcp_json_yaml_toml.json_text import without_comments
from mcp_json_yaml_toml.json_utils import load_json, reject_deep_nesting
from mcp_json_yaml_toml.yaml_utils import count_yaml_documents, load_yaml_documents


class MultiDocumentYaml(UserList[Any]):
    """Marker type for true YAML multi-document parses, not single-doc sequences."""


def detect_file_format(file_path: str | Path) -> FormatType:
    """Detect format from file extension.

    Raises:
        ToolError: If format cannot be detected
    """
    path = Path(file_path)
    suffix = path.suffix.lower().lstrip(".")
    suffix = {"yml": "yaml", "jsonc": "json"}.get(suffix, suffix)

    try:
        return FormatType(suffix)
    except ValueError:
        valid_formats = [f.value for f in FormatType]
        raise ToolError(
            f"Cannot detect format from extension '.{suffix}'. "
            f"Supported formats: {', '.join(valid_formats)}"
        ) from None


def parse_content(content: str, fmt: FormatType) -> Any | None:
    """Parse content with the parser for its format.

    A single YAML document is returned directly; several become a
    ``MultiDocumentYaml``. Returns None for empty YAML and unsupported formats.
    """
    match fmt:
        case FormatType.JSON:
            try:
                return load_json(content)
            except ValueError:
                plain = without_comments(content)
                if plain == content:
                    raise
                return load_json(plain)
        case FormatType.YAML:
            documents = load_yaml_documents(content)
            if len(documents) > 1:
                return MultiDocumentYaml(documents)
            return documents[0] if documents else None
        case FormatType.TOML:
            return tomlkit.parse(content)
        case _:
            return None


def parse_content_for_validation(
    content: str, input_format: FormatType | str
) -> Any | None:
    """Parse content string into data structure for schema validation.

    Returns:
        Parsed data structure or None if format not recognized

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
        return None

    try:
        return parse_content(content, fmt)
    except Exception as e:
        raise ToolError(f"Failed to parse content for validation: {e}") from e


def parse_typed_json(
    value: str, expected_type: type | tuple[type, ...], type_name: str
) -> Any:
    """Parse JSON value and validate type.

    Args:
        value: JSON string to parse
        expected_type: Expected Python type or tuple of types
        type_name: Human-readable type name for error messages

    Raises:
        ToolError: If parsing fails or type doesn't match
    """
    try:
        parsed = load_json(value)
    except ValueError as e:
        raise ToolError(f"Invalid {type_name} value: {e}") from e
    if not isinstance(parsed, expected_type):
        raise ToolError(
            f"value_type='{type_name}' but value parses to {type(parsed).__name__}: {value}"
        )
    return parsed


def parse_set_value(
    value: str | None,
    value_type: Literal["string", "number", "boolean", "null", "json"] | None,
) -> Any:
    """Parse value for SET operation based on value_type.

    Raises:
        ToolError: If value is invalid for the specified type
    """
    if value_type == "null":
        return None
    if value is None:
        raise ToolError(f"value is required when value_type='{value_type or 'json'}'")

    match value_type:
        case "string":
            return value
        case "number":
            return parse_typed_json(value, (int, float), "number")
        case "boolean":
            return parse_typed_json(value, bool, "boolean")
        case _:
            try:
                parsed = load_json(value)
                reject_deep_nesting(parsed)
            except ValueError as e:
                raise ToolError(f"Invalid JSON value: {e}") from e
            return parsed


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
    validated_index = validate_document_index(document_index)
    if validated_index is None:
        return expression
    return f"select(documentIndex == {validated_index}) | ({expression})"


def wrap_mutation_expression_for_document(
    expression: str, document_index: int | None
) -> str:
    """Wrap a yq mutation expression to edit only one document."""
    validated_index = validate_document_index(document_index)
    if validated_index is None:
        return expression
    return f"with(select(documentIndex == {validated_index}); {expression})"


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


def key_path_expression(key_path: str) -> str:
    """Get the yq expression for a key path, whose leading dot is optional."""
    return key_path if key_path.startswith(".") else f".{key_path}"


__all__ = [
    "MultiDocumentYaml",
    "check_input_file",
    "detect_file_format",
    "key_path_expression",
    "parse_content_for_validation",
    "parse_set_value",
    "parse_typed_json",
    "resolve_file_path",
    "should_fallback_toml_to_json",
    "validate_document_index_for_file",
    "wrap_expression_for_document",
    "wrap_mutation_expression_for_document",
]
