"""Get operations of the ``data`` tool.

They are the outline, the schema, and the server information.
"""

from __future__ import annotations

import datetime
import time
from typing import TYPE_CHECKING

from fastmcp.exceptions import ToolError

from mcp_json_yaml_toml.backends.core import CoreError, outline
from mcp_json_yaml_toml.config import require_format_enabled
from mcp_json_yaml_toml.formats.base import detect_file_format
from mcp_json_yaml_toml.models.responses import (
    DataResponse,
    SchemaResponse,
    ServerInfoResponse,
)
from mcp_json_yaml_toml.runtime import SERVER_START_TIME
from mcp_json_yaml_toml.schemas.git_files import QUICK_FETCH_SECONDS
from mcp_json_yaml_toml.schemas.models import UnusableSchemaError
from mcp_json_yaml_toml.services.schema_validation import (
    no_schema_message,
    read_schema,
    search_note,
    several_schemas_message,
    unchecked_schema_message,
)
from mcp_json_yaml_toml.version import __version__

if TYPE_CHECKING:
    from pathlib import Path

    from mcp_json_yaml_toml.schemas import SchemaInfo, SchemaManager

__all__ = ["get_schema", "get_server_info", "get_structure"]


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
    if note := search_note(found):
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


def get_structure(
    path: Path,
    schema_manager: SchemaManager,
    *,
    key_path: str | None,
    page: int,
    document_index: int | None,
    kinds_by: str | None,
) -> DataResponse:
    """Outline a file, or the part of it at a key path, and name the schema of the file.

    Raises:
        ToolError: If the file cannot be read, or has nothing at the key path.
    """
    require_format_enabled(detect_file_format(path))
    try:
        found = outline(
            path,
            key_path=key_path,
            page=page,
            document_index=document_index,
            kinds_by=kinds_by,
        )
    except CoreError as e:
        raise ToolError(str(e)) from e
    # An outline needs no schema, so it waits for one only as long as a check after an edit
    deadline = time.monotonic() + QUICK_FETCH_SECONDS
    schemas = schema_manager.find_schemas(path, git_deadline=deadline)
    notes = [*found.notes, search_note(schemas)]
    return DataResponse(
        success=True,
        file=str(path),
        result=found.text,
        page=found.page,
        pages=found.pages,
        advisory=" ".join(note for note in notes if note) or None,
        schema_info=schemas.schemas[0] if len(schemas.schemas) == 1 else None,
    )
