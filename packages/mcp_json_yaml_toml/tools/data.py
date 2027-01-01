"""The ``data`` tool -- show the structure of JSON, YAML, and TOML files."""

from __future__ import annotations

from typing import Annotated, Literal

from pydantic import Field

from mcp_json_yaml_toml.errors import InputError
from mcp_json_yaml_toml.formats.base import resolve_file_path
from mcp_json_yaml_toml.models.responses import (
    DataResponse,
    SchemaResponse,
    ServerInfoResponse,
)
from mcp_json_yaml_toml.runtime import schema_manager
from mcp_json_yaml_toml.services.get_operations import (
    get_schema,
    get_server_info,
    get_structure,
)
from mcp_json_yaml_toml.tools.registration import agent_tool


@agent_tool(annotations={"readOnlyHint": True, "openWorldHint": True}, timeout=60.0)
def data(
    file_path: Annotated[str, Field(description="Path to file")],
    key_path: Annotated[
        str | None,
        Field(
            description="Show only the part of the file or schema at this path, such as "
            "'servers[0]' or 'files[\"a.txt\"]'"
        ),
    ] = None,
    data_type: Annotated[
        Literal["data", "schema", "meta"],
        Field(
            description="What to get: 'data' for the outline, 'schema' for the schema of "
            "the file, or 'meta' for server info"
        ),
    ] = "data",
    document_index: Annotated[
        int | None,
        Field(
            description="Optional YAML document index for multi-document files (0-based)"
        ),
    ] = None,
    schema_url: Annotated[
        str | None,
        Field(
            description="With data_type 'schema': show this schema instead of the one that "
            "the file has. Takes a url from data_schema with action 'find'. Then the "
            "file need not exist"
        ),
    ] = None,
) -> DataResponse | SchemaResponse | ServerInfoResponse:
    """Show what a JSON, JSON Lines, YAML, or TOML file holds, or show a schema.

    Use before you read from a file that is large or that you do not know. The outline
    is short, however large the file is: one line for each path, with its type, count and
    size. If it leaves parts out, advisory says how to see them. It does not return the
    data: read values with your own tools. Use jq 1.7 or Python for JSON,
    Python's tomllib for TOML, and yq --yaml-fix-merge-anchor-to-spec for YAML. yq gives
    wrong values for some TOML files, for long integers in JSON, and without that flag
    for some merge keys. Paths are in yq's language. jq needs quotes around a key with a
    hyphen, as in .["a-b"], and yq reads * and ? in a key as wildcards, even in quotes. Check the file with data_schema.

    Output contract: Returns {"success": bool, "result": str, "file": str, ...}.
    Side effects: None (read-only).
    Failure modes: ToolError if the file is missing, its format is disabled, or key_path is invalid.
    """
    if data_type == "meta":
        return get_server_info()

    if schema_url and data_type != "schema":
        raise InputError("schema_url needs data_type 'schema'")
    path = resolve_file_path(file_path, must_exist=not schema_url)
    if data_type == "schema":
        return get_schema(path, schema_manager, schema_url, key_path)
    return get_structure(path, key_path, document_index, schema_manager)
