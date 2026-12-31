"""Get operations of the ``data`` tool.

Values come from ``query_operations``. This module adds the outline, the
schema, and the server information.
"""

from __future__ import annotations

import datetime
from typing import TYPE_CHECKING, Any, Literal

from fastmcp.exceptions import ToolError

from mcp_json_yaml_toml.backends.base import FormatType, YQExecutionError
from mcp_json_yaml_toml.formats.base import (
    check_input_file,
    wrap_expression_for_document,
)
from mcp_json_yaml_toml.formats.json_lines import read_json_lines
from mcp_json_yaml_toml.key_paths import KeyPath, parse_key_path, read_expression
from mcp_json_yaml_toml.models.responses import (
    DataResponse,
    SchemaResponse,
    ServerInfoResponse,
)
from mcp_json_yaml_toml.runtime import SERVER_START_TIME
from mcp_json_yaml_toml.schemas.models import UnusableSchemaError
from mcp_json_yaml_toml.services.outline import outline
from mcp_json_yaml_toml.services.query_operations import (
    build_data_response,
    execute_on_file,
    query_file,
)
from mcp_json_yaml_toml.services.schema_validation import (
    no_schema_message,
    old_copies_note,
    read_schema,
    several_schemas_message,
    unchecked_schema_message,
)
from mcp_json_yaml_toml.version import __version__

if TYPE_CHECKING:
    from pathlib import Path

    from mcp_json_yaml_toml.schemas import SchemaInfo, SchemaManager

__all__ = ["get_data", "get_schema", "get_server_info", "get_structure"]


def get_server_info() -> ServerInfoResponse:
    """Handle GET operation with data_type='meta'.

    Returns server metadata: version, uptime, start time.
    No file I/O -- entirely in-memory.
    """
    now = datetime.datetime.now(datetime.UTC)
    uptime = (now - SERVER_START_TIME).total_seconds()

    return ServerInfoResponse(
        success=True,
        file="-",
        version=__version__,
        uptime_seconds=round(uptime, 2),
        start_time_epoch=round(SERVER_START_TIME.timestamp(), 3),
    )


def get_schema(path: Path, schema_manager: SchemaManager) -> SchemaResponse:
    """Handle GET operation with data_type='schema'."""
    found = schema_manager.find_schemas(path)
    response = read_found_schema(path, found.schemas, schema_manager)
    if note := old_copies_note(found.old_copies):
        response.message = f"{response.message.rstrip('.')}. {note}"
    return response


def read_found_schema(
    path: Path, schemas: list[SchemaInfo], schema_manager: SchemaManager
) -> SchemaResponse:
    """Read the schema that was found for a file, or say why there is not one."""
    if len(schemas) != 1:
        message = (
            several_schemas_message(schemas)
            if schemas
            else no_schema_message(path, schema_manager.catalog_problems)
        )
        return SchemaResponse(success=False, file=str(path), message=message)

    [schema] = schemas
    try:
        content = read_schema(schema_manager.get_schema_path(schema))
    except UnusableSchemaError as e:
        return SchemaResponse(
            success=False,
            file=str(path),
            message=unchecked_schema_message(schema, str(e)),
        )
    return SchemaResponse(
        success=True,
        file=str(path),
        schema=content,
        message="Schema found",
        schema_info=schema,
    )


def parsed_key_path(key_path: str) -> KeyPath:
    """Split a key path into its parts.

    Raises:
        ToolError: If the text is not a key path.
    """
    try:
        return parse_key_path(key_path)
    except ValueError as e:
        raise ToolError(str(e)) from e


def read_documents(
    path: Path, key: KeyPath, document_index: int | None
) -> tuple[list[Any], str]:
    """Read the value at a key path in each document or JSON line of a file.

    Returns:
        The values, and a note on JSON lines that were left out, if any.

    Raises:
        ToolError: If query fails
    """
    input_format, document_index = check_input_file(path, document_index)
    if input_format == FormatType.JSONL and not key.parts:
        # Half the time that yq takes, because it writes the whole log again
        content = read_json_lines(path)
        return [record.value for record in content.records], content.left_out
    # A list in a list for each document or JSON line. A single result comes without its list.
    selected = wrap_expression_for_document(read_expression(key), document_index)
    expression = f"[[{selected}]]"
    try:
        result, left_out = execute_on_file(
            path, expression, input_format, FormatType.JSON
        )
    except YQExecutionError as e:
        raise ToolError(f"Query failed: {e}") from e

    found = [result.data] if len(result.data) == 1 else result.data
    return [value for [in_document] in found for value in in_document], left_out


def get_structure(
    path: Path, key_path: str | None, cursor: str | None, document_index: int | None
) -> DataResponse:
    """Handle GET operation with return_type='keys'.

    Raises:
        ToolError: If query fails
    """
    key = parsed_key_path(key_path or ".")
    documents, left_out = read_documents(path, key, document_index)
    if all(document is None for document in documents):
        return DataResponse(
            success=True,
            result=None,
            format=FormatType.JSON,
            file=str(path),
            structure_summary="Empty or invalid data",
            advisory=left_out or None,
        )

    text, deeper = outline(documents, key.parts)
    response = build_data_response(text, None, path, cursor)
    notes = [left_out] if left_out else []
    if deeper:
        notes.append(
            "The deepest parts are left out. To see more, pass the key_path of one "
            f"value whose keys are named, such as {deeper}"
        )
    if notes:
        response.advisory = " ".join(notes)
    return response


def get_data(
    path: Path,
    key_path: str | None,
    *,
    return_type: Literal["keys", "all"],
    output_format: str | None,
    cursor: str | None,
    document_index: int | None,
    schema_manager: SchemaManager,
) -> DataResponse:
    """Get a value or its structure, and name the schema of the file.

    Raises:
        ToolError: If the file cannot be read, or the key path is missing or invalid.
    """
    if return_type == "keys":
        response = get_structure(path, key_path, cursor, document_index)
    elif key_path is None:
        check_input_file(path, document_index)
        raise ToolError(
            "key_path is required, unless return_type is 'keys' or data_type is 'schema'"
        )
    else:
        response = query_file(
            path,
            read_expression(parsed_key_path(key_path)),
            output_format=output_format,
            cursor=cursor,
            document_index=document_index,
        )
    if not response.paginated:
        response.schema_info = schema_manager.get_schema_info_for_file(path)
    return response
