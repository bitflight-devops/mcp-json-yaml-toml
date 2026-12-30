"""The ``data`` tool -- read data in JSON, YAML, and TOML files."""

from __future__ import annotations

from typing import Annotated, Literal

from fastmcp.tools import tool
from pydantic import Field

from mcp_json_yaml_toml.formats.base import resolve_file_path
from mcp_json_yaml_toml.models.responses import (
    DataResponse,
    SchemaResponse,
    ServerInfoResponse,
)
from mcp_json_yaml_toml.runtime import schema_manager
from mcp_json_yaml_toml.services.get_operations import (
    get_data,
    get_schema,
    get_server_info,
)


@tool(annotations={"readOnlyHint": True, "openWorldHint": False}, timeout=60.0)
def data(
    file_path: Annotated[str, Field(description="Path to file")],
    key_path: Annotated[
        str | None,
        Field(
            description="Path to one value, such as 'servers[0].name' or "
            "'files[\"a.txt\"]'. Needed unless return_type is 'keys' or data_type is not "
            "'data'. Not a yq expression: use data_query to read with one"
        ),
    ] = None,
    data_type: Annotated[
        Literal["data", "schema", "meta"],
        Field(description="What to get: 'data', 'schema', or 'meta' (server info)"),
    ] = "data",
    return_type: Annotated[
        Literal["keys", "all"],
        Field(
            description="'all' (full data) or 'keys' (outline: every "
            "path once with its type, count, size and few values, however large the "
            "file is. Use it first on a file that is large or that you do not know)"
        ),
    ] = "all",
    output_format: Annotated[
        Literal["json", "yaml", "toml"] | None, Field(description="Output format")
    ] = None,
    cursor: Annotated[str | None, Field(description="Pagination cursor")] = None,
    document_index: Annotated[
        int | None,
        Field(
            description="Optional YAML document index for multi-document files (0-based)"
        ),
    ] = None,
) -> DataResponse | SchemaResponse | ServerInfoResponse:
    """Get a value, an outline, or the schema of a JSON, JSON Lines, YAML, or TOML file.

    Use when you need to read specific values or entire sections in a structured data file.
    To change a file, use your own edit tool, then check the file with data_schema.

    Output contract: Returns {"success": bool, "result": Any, "file": str, ...}.
    Side effects: None (read-only).
    Failure modes: FileNotFoundError if file missing. ToolError if format disabled or key_path invalid.
    """
    if data_type == "meta":
        return get_server_info()

    path = resolve_file_path(file_path)
    if data_type == "schema":
        return get_schema(path, schema_manager)
    return get_data(
        path,
        key_path,
        return_type=return_type,
        output_format=output_format,
        cursor=cursor,
        document_index=document_index,
        schema_manager=schema_manager,
    )
