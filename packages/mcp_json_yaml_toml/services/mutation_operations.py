"""Set and delete operations of the ``data`` tool."""

from __future__ import annotations

from typing import TYPE_CHECKING, Literal

from fastmcp.exceptions import ToolError

from mcp_json_yaml_toml.backends.base import FormatType, YQExecutionError
from mcp_json_yaml_toml.backends.yq import execute_yq
from mcp_json_yaml_toml.formats.base import (
    check_input_file,
    key_path_expression,
    parse_content_for_validation,
    parse_set_value,
    wrap_mutation_expression_for_document,
)
from mcp_json_yaml_toml.json_utils import dump_json, expand_small_floats
from mcp_json_yaml_toml.models.responses import MutationResponse
from mcp_json_yaml_toml.schemas.models import (
    AmbiguousSchemaError,
    MismatchedSchemaError,
    UnusableSchemaError,
)
from mcp_json_yaml_toml.services.schema_validation import (
    guessed_schema_note,
    unchecked_schema_message,
    validate_against_schema_documents,
)
from mcp_json_yaml_toml.toml_utils import delete_toml_key, set_toml_value
from mcp_json_yaml_toml.yaml_optimizer import optimize_yaml_file

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path

    from mcp_json_yaml_toml.schemas import SchemaManager

__all__ = ["delete_value", "set_value"]


def edit_with_yq(path: Path, expression: str, input_format: FormatType) -> str:
    """Return the content of a file after an edit, without writing it.

    Raises:
        OSError: If the file cannot be read.
        UnicodeDecodeError: If a file with CRLF is not UTF-8.
        YQExecutionError: If yq fails.
    """
    content = path.read_bytes()
    # yq adds blank lines after comments, or moves them, in CRLF input
    has_crlf = b"\r\n" in content
    return execute_yq(
        expression,
        input_data=content.replace(b"\r\n", b"\n").decode() if has_crlf else None,
        input_file=None if has_crlf else path,
        input_format=input_format,
        output_format=input_format,
    ).stdout


def fits_schema(
    path: Path, schema_path: Path, input_format: FormatType, document_index: int | None
) -> bool:
    """Tell whether a file fits a schema now. True if the schema cannot tell."""
    current = parse_content_for_validation(
        path.read_text(encoding="utf-8"), input_format
    )
    if current is None:
        return True
    try:
        is_valid, _, _ = validate_against_schema_documents(
            current, schema_path, document_index
        )
    except UnusableSchemaError:
        return True
    return is_valid


def check_against_schema(
    path: Path,
    content: str,
    input_format: FormatType,
    document_index: int | None,
    schema_manager: SchemaManager,
    schema_url: str | None,
) -> UnusableSchemaError | None:
    """Check edited content against the file's schema, if it has one.

    Returns:
        Why the schema did not decide about the content. None if it did, or if there
        is none.

    Raises:
        ToolError: If the content breaks the schema. A guessed schema only counts if
            the file fits it before the edit.
    """
    try:
        schema_path = schema_manager.get_schema_path_for_file(path, schema_url)
        if schema_path is None:
            return None
        validation_data = parse_content_for_validation(content, input_format)
        if validation_data is None:
            return None
        is_valid, msg, _ = validate_against_schema_documents(
            validation_data, schema_path, document_index
        )
    except UnusableSchemaError as e:
        return e
    if not is_valid:
        schema = schema_manager.get_schema_info_for_file(path, schema_url)
        if (
            schema
            and schema.is_guess()
            and not fits_schema(path, schema_path, input_format, document_index)
        ):
            return MismatchedSchemaError(msg)
        raise ToolError(f"{msg}{guessed_schema_note(schema)}")
    return None


def write_content(path: Path, content: str) -> None:
    """Write edited content to a file, with the line endings that the file uses."""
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
    schema_url: str | None = None,
) -> MutationResponse:
    """Write the edited content of a file, unless it breaks the file's schema.

    A schema that cannot be used does not stop the edit. The response says why the
    content was not checked.

    Args:
        path: File to change.
        edit: Returns the new content.
        operation: Named in errors. Only a set can add repeated YAML values, so only
            a set replaces them with anchors.
        input_format: Format of the file.
        document_index: YAML document to validate. All are validated without it.
        schema_manager: Finds the schema of the file.
        schema_url: Schema to use in place of the one that is found.

    Raises:
        ToolError: If the edit, its validation, or the write fails. The file is then
            unchanged, unless the write itself failed.
    """
    schema_info = schema_manager.get_schema_info_for_file(path, schema_url)
    optimized = None
    try:
        content = edit()
        if operation == "set" and input_format == FormatType.YAML:
            optimized = optimize_yaml_file(content)
        problem = check_against_schema(
            path,
            optimized or content,
            input_format,
            document_index,
            schema_manager,
            schema_url,
        )
        write_content(path, optimized or content)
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
    if problem:
        notes.append(f"Not validated: {unchecked_schema_message(schema_info, problem)}")
    elif schema_info and schema_info.is_guess():
        notes.append(
            f'Validated with the schema "{schema_info.name}", found by the file name'
        )
    return MutationResponse(
        success=True,
        result="File modified successfully",
        file=str(path),
        optimized=optimized is not None,
        message=". ".join(notes) or None,
        schema_info=schema_info,
        schema_candidates=problem.candidates
        if isinstance(problem, AmbiguousSchemaError)
        else None,
    )


def set_value(
    path: Path,
    key_path: str | None,
    value: str | None,
    value_type: Literal["string", "number", "boolean", "null", "json"] | None,
    *,
    document_index: int | None,
    schema_manager: SchemaManager,
    schema_url: str | None = None,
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
        schema_url=schema_url,
    )


def delete_value(
    path: Path,
    key_path: str | None,
    *,
    document_index: int | None,
    schema_manager: SchemaManager,
    schema_url: str | None = None,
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
        schema_url=schema_url,
    )
