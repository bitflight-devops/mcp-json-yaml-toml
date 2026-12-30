"""The ``data_query`` tool -- read-only data extraction and filtering."""

from __future__ import annotations

from typing import Annotated

from fastmcp.tools import tool
from pydantic import Field

from mcp_json_yaml_toml.backends.base import FormatType
from mcp_json_yaml_toml.formats.base import resolve_file_path
from mcp_json_yaml_toml.models.responses import DataResponse
from mcp_json_yaml_toml.services.query_operations import query_file


@tool(
    timeout=60.0,
    annotations={
        "readOnlyHint": True,
        "destructiveHint": False,
        "idempotentHint": True,
        "openWorldHint": False,
    },
)
def data_query(
    file_path: Annotated[str, Field(description="Path to file")],
    expression: Annotated[
        str,
        Field(
            description="yq expression to evaluate (e.g., '.name', '.items[]', '.data.users'). "
            "In a JSON Lines file, it runs on each line by itself"
        ),
    ],
    output_format: Annotated[
        FormatType | None,
        Field(description="Output format (defaults to same as input file format)"),
    ] = None,
    cursor: Annotated[
        str | None,
        Field(
            description="Pagination cursor from previous response (omit for first page)"
        ),
    ] = None,
    document_index: Annotated[
        int | None,
        Field(
            description="Optional YAML document index for multi-document files (0-based)"
        ),
    ] = None,
) -> DataResponse:
    """Extract specific data, filter content, or transform structure without modification.

    Use when you need to extract specific data, filter content, or transform the structure of a JSON, JSON Lines, YAML, or TOML file without modifying it.

    Output contract: Returns {"success": bool, "result": Any, "format": str, "file": str, ...}.
    Side effects: None (read-only).
    Failure modes: FileNotFoundError if file missing. ToolError if format disabled or query fails.
    """
    return query_file(
        resolve_file_path(file_path),
        expression,
        output_format=output_format,
        cursor=cursor,
        document_index=document_index,
    )
