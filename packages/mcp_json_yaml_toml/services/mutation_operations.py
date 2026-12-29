"""Set and delete operations of the ``data`` tool."""

from __future__ import annotations

from typing import TYPE_CHECKING, Literal

from fastmcp.exceptions import ToolError

from mcp_json_yaml_toml.backends.base import FormatType, YQExecutionError
from mcp_json_yaml_toml.backends.yq import execute_yq
from mcp_json_yaml_toml.backends.yq_process import decode_json_values
from mcp_json_yaml_toml.formats.base import (
    check_input_file,
    key_path_expression,
    parse_content_for_validation,
    parse_set_value,
    wrap_mutation_expression_for_document,
)
from mcp_json_yaml_toml.json_text import change_json_text, without_comments
from mcp_json_yaml_toml.json_utils import dump_json, expand_small_floats
from mcp_json_yaml_toml.models.responses import MutationResponse
from mcp_json_yaml_toml.services.schema_validation import (
    unavailable_schema_message,
    validate_against_schema_documents,
)
from mcp_json_yaml_toml.toml_utils import delete_toml_key, set_toml_value
from mcp_json_yaml_toml.yaml_optimizer import optimize_yaml_file

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path

    from mcp_json_yaml_toml.schemas import SchemaManager

__all__ = ["delete_value", "set_value"]


def edit_json(text: str, expression: str) -> str:
    """Return JSON text after an edit, with its layout and comments.

    Raises:
        YQExecutionError: If yq fails.
        ValueError: If the text is nested too deeply.
    """
    text = text.replace("\r\n", "\n")
    plain = without_comments(text)
    # yq rounds large numbers, so both sides have to come from yq
    old, new = (
        execute_yq(
            query,
            input_data=plain,
            input_format=FormatType.JSON,
            output_format=FormatType.JSON,
        )
        for query in (".", expression)
    )
    before, after = decode_json_values(old.stdout), decode_json_values(new.stdout)
    if len(before) != 1 or len(after) != 1:
        return new.stdout
    return change_json_text(text, before[0], after[0])


def edit_with_yq(path: Path, expression: str, input_format: FormatType) -> str:
    """Return the content of a file after an edit, without writing it.

    Raises:
        OSError: If the file cannot be read.
        UnicodeDecodeError: If a JSON file, or a file with CRLF, is not UTF-8.
        YQExecutionError: If yq fails.
    """
    content = path.read_bytes()
    if input_format == FormatType.JSON:
        return edit_json(content.decode(), expression)
    # yq adds blank lines after comments, or moves them, in CRLF input
    has_crlf = b"\r\n" in content
    return execute_yq(
        expression,
        input_data=content.replace(b"\r\n", b"\n").decode() if has_crlf else None,
        input_file=None if has_crlf else path,
        input_format=input_format,
        output_format=input_format,
    ).stdout


def validate_and_write(
    path: Path,
    content: str,
    schema_path: Path | None,
    input_format: FormatType,
    document_index: int | None,
) -> None:
    """Validate content against schema (if present) and write to file.

    Raises:
        ToolError: If validation fails
    """
    if schema_path:
        validation_data = parse_content_for_validation(content, input_format)
        if validation_data is not None:
            is_valid, msg, _ = validate_against_schema_documents(
                validation_data, schema_path, document_index
            )
            if not is_valid:
                raise ToolError(f"Schema validation failed: {msg}")

    current = path.read_bytes()
    crlf_count = current.count(b"\r\n")
    newline = "\r\n" if crlf_count * 2 > current.count(b"\n") else "\n"
    path.write_text(content, encoding="utf-8", newline=newline)


def save_edit(
    path: Path,
    edit: Callable[[], str],
    *,
    operation: Literal["set", "delete"],
    input_format: FormatType,
    document_index: int | None,
    schema_manager: SchemaManager,
) -> MutationResponse:
    """Write the edited content of a file, unless it breaks the file's schema.

    Args:
        path: File to change.
        edit: Returns the new content.
        operation: Named in errors. Only a set can add repeated YAML values, so only
            a set replaces them with anchors.
        input_format: Format of the file.
        document_index: YAML document to validate. All are validated without it.
        schema_manager: Finds the schema of the file.

    Raises:
        ToolError: If the edit, its validation, or the write fails. The file is then
            unchanged, unless the write itself failed.
    """
    schema_info = schema_manager.get_schema_info_for_file(path)
    schema_path = schema_manager.get_schema_path_for_file(path) if schema_info else None
    optimized = None
    try:
        content = edit()
        if operation == "set" and input_format == FormatType.YAML:
            optimized = optimize_yaml_file(content)
        validate_and_write(
            path, optimized or content, schema_path, input_format, document_index
        )
    except (YQExecutionError, KeyError, TypeError, ValueError, OSError) as e:
        label = (
            f"TOML {operation}"
            if input_format == FormatType.TOML
            else operation.capitalize()
        )
        raise ToolError(f"{label} operation failed: {e}") from e

    notes = []
    if optimized is not None:
        notes.append("File modified and optimized with YAML anchors")
    if schema_info and schema_path is None:
        notes.append(f"Not validated: {unavailable_schema_message(schema_info)}")
    return MutationResponse(
        success=True,
        result="File modified successfully",
        file=str(path),
        optimized=optimized is not None,
        message=". ".join(notes) or None,
        schema_info=schema_info,
    )


def set_value(
    path: Path,
    key_path: str | None,
    value: str | None,
    value_type: Literal["string", "number", "boolean", "null", "json"] | None,
    *,
    document_index: int | None,
    schema_manager: SchemaManager,
) -> MutationResponse:
    """Set the value at a key path, creating missing parents.

    Raises:
        ToolError: If an argument is missing or invalid, or the edit fails.
    """
    if key_path is None:
        raise ToolError("key_path is required for operation='set'")
    if value is None and value_type != "null":
        raise ToolError(
            "value is required for operation='set' (except when value_type='null')"
        )
    input_format, document_index = check_input_file(path, document_index)
    parsed_value = parse_set_value(value, value_type)

    def edit() -> str:
        if input_format == FormatType.TOML:
            return set_toml_value(path, key_path, parsed_value)
        json_value = expand_small_floats(dump_json(parsed_value))
        expression = f"{key_path_expression(key_path)} = {json_value}"
        return edit_with_yq(
            path,
            wrap_mutation_expression_for_document(expression, document_index),
            input_format,
        )

    return save_edit(
        path,
        edit,
        operation="set",
        input_format=input_format,
        document_index=document_index,
        schema_manager=schema_manager,
    )


def delete_value(
    path: Path,
    key_path: str | None,
    *,
    document_index: int | None,
    schema_manager: SchemaManager,
) -> MutationResponse:
    """Delete the key or the array element at a key path.

    Raises:
        ToolError: If the key path is missing or invalid, or the edit fails.
    """
    if key_path is None:
        raise ToolError("key_path is required for operation='delete'")
    input_format, document_index = check_input_file(path, document_index)

    def edit() -> str:
        if input_format == FormatType.TOML:
            return delete_toml_key(path, key_path)
        return edit_with_yq(
            path,
            wrap_mutation_expression_for_document(
                f"del({key_path_expression(key_path)})", document_index
            ),
            input_format,
        )

    return save_edit(
        path,
        edit,
        operation="delete",
        input_format=input_format,
        document_index=document_index,
        schema_manager=schema_manager,
    )
