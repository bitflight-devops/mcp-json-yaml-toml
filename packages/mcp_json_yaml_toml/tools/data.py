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


@agent_tool(annotations={"readOnlyHint": True, "openWorldHint": True}, timeout=300.0)
def data(
    file_path: Annotated[str, Field(description="Path to file")],
    key_path: Annotated[
        str | None,
        Field(
            description="Show only the part of the file or schema at this path. Each path in "
            "an outline fits, and so does a short form such as 'servers[0].name'"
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
        Field(description="One document of a YAML file that has several, from 0", ge=0),
    ] = None,
    page: Annotated[
        int, Field(description="Page of an outline that has several, from 1", ge=1)
    ] = 1,
    kinds_by: Annotated[
        str | None,
        Field(
            description="The field that tells the objects at key_path apart, such as "
            "'.type'. Without it, the outline looks for one, and says that it is a guess"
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
    has one line for each path: its type, how often it occurs, and its values, or how many
    and how long they are. If objects differ, it describes each kind of them. For a JSON
    Lines log, it reads every record and shows each kind of them: how many there are, a
    real record of each form and the lines it stands in, and the values of the fields.
    Read the values that you need with your own tools. Use
    jq 1.7 or Python for JSON, Python's tomllib for TOML, and
    yq --yaml-fix-merge-anchor-to-spec for YAML. yq gives wrong values for some TOML files,
    for long integers in JSON, and without that flag for some merge keys. The paths work in
    jq and yq. In jq, a step into values of several types needs a ?, as in .a[]?.b?. And
    yq reads * and ? in a key as wildcards, even in quotes. Check the file with data_schema.

    Output contract: Returns {"success": bool, "result": str, "page": int, "pages": int, ...}.
    Side effects: None (read-only).
    Failure modes: ToolError if the file is missing or broken, its format is disabled, or it has nothing at key_path.
    """
    if data_type == "meta":
        return get_server_info()

    if schema_url and data_type != "schema":
        raise InputError("schema_url needs data_type 'schema'")
    path = resolve_file_path(file_path, must_exist=not schema_url)
    if data_type == "schema":
        return get_schema(path, schema_manager, schema_url, key_path, page)
    return get_structure(
        path,
        schema_manager,
        key_path=key_path,
        page=page,
        document_index=document_index,
        kinds_by=kinds_by,
    )
