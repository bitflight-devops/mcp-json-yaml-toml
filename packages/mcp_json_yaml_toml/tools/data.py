"""The ``data`` tool -- read and change data in JSON, YAML, and TOML files."""

from __future__ import annotations

from typing import Annotated, Literal, assert_never

from fastmcp.tools import tool
from pydantic import Field

from mcp_json_yaml_toml.formats.base import resolve_file_path
from mcp_json_yaml_toml.models.responses import (
    DataResponse,
    MutationResponse,
    SchemaResponse,
    ServerInfoResponse,
)
from mcp_json_yaml_toml.runtime import schema_manager
from mcp_json_yaml_toml.services.get_operations import (
    get_data,
    get_schema,
    get_server_info,
)
from mcp_json_yaml_toml.services.mutation_operations import (
    delete_value,
    edit_with_expression,
    set_value,
)


@tool(
    timeout=60.0,
    annotations={
        "readOnlyHint": False,
        "destructiveHint": True,
        "idempotentHint": False,
        "openWorldHint": False,
    },
)
def data(
    file_path: Annotated[str, Field(description="Path to file")],
    operation: Annotated[
        Literal["get", "set", "delete", "edit"],
        Field(
            description="Operation: 'get', 'set', 'delete', or 'edit' (change many values "
            "with one yq expression)"
        ),
    ],
    key_path: Annotated[
        str | None,
        Field(
            description="Path to one value, such as 'servers[0].name' or "
            "'files[\"a.txt\"]' (required for set/delete, optional for get). "
            "Not a yq expression: use operation='edit' to change with one, and "
            "data_query to read"
        ),
    ] = None,
    value: Annotated[
        str | None,
        Field(description="Value to set as JSON string (required for operation='set')"),
    ] = None,
    value_type: Annotated[
        Literal["string", "number", "boolean", "null", "json"] | None,
        Field(
            description="How to interpret the value parameter for SET operations. "
            "'string': treat value as literal string (no JSON parsing). "
            "'number': parse value as JSON number. "
            "'boolean': parse value as JSON boolean. "
            "'null': set to null/None (value parameter ignored). "
            "'json' or None (default): parse value as JSON (current behavior, maintains backward compatibility)."
        ),
    ] = None,
    data_type: Annotated[
        Literal["data", "schema", "meta"],
        Field(description="Type for get: 'data', 'schema', or 'meta' (server info)"),
    ] = "data",
    return_type: Annotated[
        Literal["keys", "all"],
        Field(
            description="Return type for get: 'all' (full data) or 'keys' (outline: every "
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
    schema_url: Annotated[
        str | None,
        Field(
            description="URL of the schema that this change must fit, in place of "
            "the one that the server finds. An edit that breaks it is refused"
        ),
    ] = None,
    expression: Annotated[
        str | None,
        Field(
            description="yq expression for operation='edit'. It returns the whole "
            "document with the changes, such as "
            "'(.users[] | select(.role == \"admin\") | .quota.max) = 5' or "
            "'del(.jobs[] | select(.done))'"
        ),
    ] = None,
    dry_run: Annotated[
        bool,
        Field(
            description="For set, delete, and edit: leave the file as it is, write the "
            "checked result to a temporary file, and list the changes"
        ),
    ] = False,
) -> DataResponse | SchemaResponse | MutationResponse | ServerInfoResponse:
    """Get, set, delete, or edit data in JSON, YAML, or TOML files.

    Use when you need to read or change specific values or entire sections in a structured data file.

    Output contract: Returns {"success": bool, "result": Any, "file": str, ...}.
    Side effects: Modifies file on disk if operation is 'set', 'delete', or 'edit', unless dry_run is true.
    Failure modes: FileNotFoundError if file missing. ToolError if format disabled or invalid JSON.

    Operations:
    - get: Retrieve data, schema, or structure
    - set: Update/create value at key_path, or add it at the end of a list (always writes
      to file)
    - delete: Remove key/element at key_path, which must exist (always writes to file)
    - edit: Change every value that a yq expression selects, in one call. You need not
      read the file first: the reply lists each change with its key_path
    """
    if data_type == "meta":
        return get_server_info()

    path = resolve_file_path(file_path)

    match operation:
        case "get":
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
        case "set":
            return set_value(
                path,
                key_path,
                value,
                value_type,
                document_index=document_index,
                schema_manager=schema_manager,
                schema_url=schema_url,
                dry_run=dry_run,
            )
        case "delete":
            return delete_value(
                path,
                key_path,
                document_index=document_index,
                schema_manager=schema_manager,
                schema_url=schema_url,
                dry_run=dry_run,
            )
        case "edit":
            return edit_with_expression(
                path,
                expression,
                document_index=document_index,
                schema_manager=schema_manager,
                schema_url=schema_url,
                dry_run=dry_run,
            )
        case _:
            assert_never(operation)
