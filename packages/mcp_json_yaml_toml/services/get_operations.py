"""Get operations of the ``data`` tool.

Values come from ``query_operations``. This module adds the structure summary, the
schema, and the server information.
"""

from __future__ import annotations

import datetime
from typing import TYPE_CHECKING, Literal

from fastmcp.exceptions import ToolError

from mcp_json_yaml_toml.backends.base import FormatType, YQExecutionError
from mcp_json_yaml_toml.backends.yq import execute_yq
from mcp_json_yaml_toml.formats.base import (
    check_input_file,
    wrap_expression_for_document,
)
from mcp_json_yaml_toml.key_paths import parse_key_path, read_expression
from mcp_json_yaml_toml.models.responses import (
    DataResponse,
    SchemaResponse,
    ServerInfoResponse,
)
from mcp_json_yaml_toml.runtime import SERVER_START_TIME
from mcp_json_yaml_toml.services.pagination import summarize_structure
from mcp_json_yaml_toml.services.query_operations import build_data_response, query_file
from mcp_json_yaml_toml.services.schema_validation import several_schemas_message
from mcp_json_yaml_toml.version import __version__

if TYPE_CHECKING:
    from pathlib import Path

    from mcp_json_yaml_toml.schemas import SchemaManager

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
    schema_data = schema_manager.get_schema_for_file(path)

    if schema_data:
        return SchemaResponse(
            success=True,
            file=str(path),
            schema=schema_data,
            message="Schema found via Schema Store",
            schema_info=schema_manager.get_schema_info_for_file(path),
        )

    schemas = schema_manager.find_schemas(path)
    if len(schemas) > 1:
        return SchemaResponse(
            success=False, file=str(path), message=several_schemas_message(schemas)
        )
    return SchemaResponse(
        success=False, file=str(path), message=f"No schema found for file: {path.name}"
    )


def key_path_query(key_path: str) -> str:
    """Get the yq expression that reads a key path.

    Raises:
        ToolError: If the text is not a key path.
    """
    try:
        return read_expression(parse_key_path(key_path))
    except ValueError as e:
        raise ToolError(str(e)) from e


def get_structure(
    path: Path, key_path: str | None, cursor: str | None, document_index: int | None
) -> DataResponse:
    """Handle GET operation with return_type='keys'.

    Raises:
        ToolError: If query fails
    """
    input_format, document_index = check_input_file(path, document_index)
    expression = wrap_expression_for_document(
        key_path_query(key_path or "."), document_index
    )
    try:
        result = execute_yq(
            expression,
            input_file=path,
            input_format=input_format,
            output_format=FormatType.JSON,
        )
    except YQExecutionError as e:
        raise ToolError(f"Query failed: {e}") from e

    if result.data is None:
        return DataResponse(
            success=True,
            result=None,
            format=FormatType.JSON,
            file=str(path),
            structure_summary="Empty or invalid data",
        )

    summary = summarize_structure(result.data, max_depth=1, full_keys_mode=True)
    return build_data_response(summary, FormatType.JSON, path, cursor)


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
            "key_path is required when operation='get' and data_type='data'"
        )
    else:
        response = query_file(
            path,
            key_path_query(key_path),
            output_format=output_format,
            cursor=cursor,
            document_index=document_index,
        )
    if not response.paginated:
        response.schema_info = schema_manager.get_schema_info_for_file(path)
    return response
