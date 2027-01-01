"""Get operations of the ``data`` tool.

They are the outline, the schema, and the server information.
"""

from __future__ import annotations

import datetime
import time
from typing import TYPE_CHECKING

from mcp_json_yaml_toml.backends.core import (
    CoreError,
    RefusedError,
    UnusableFileError,
    outline,
    schema_named_in,
    show_schema,
)
from mcp_json_yaml_toml.config import require_format_enabled
from mcp_json_yaml_toml.errors import InputError
from mcp_json_yaml_toml.formats.base import detect_file_format
from mcp_json_yaml_toml.models.responses import (
    DataResponse,
    SchemaResponse,
    ServerInfoResponse,
)
from mcp_json_yaml_toml.runtime import SERVER_START_TIME
from mcp_json_yaml_toml.schemas.git_files import QUICK_FETCH_SECONDS
from mcp_json_yaml_toml.schemas.messages import (
    address_of,
    implied_note,
    no_schema_message,
    search_note,
    several_schemas_message,
    unchecked_schema_message,
)
from mcp_json_yaml_toml.schemas.models import UnusableSchemaError
from mcp_json_yaml_toml.version import __version__

if TYPE_CHECKING:
    from pathlib import Path

    from mcp_json_yaml_toml.schemas import SchemaManager
    from mcp_json_yaml_toml.schemas.models import FoundSchemas

__all__ = ["get_schema", "get_server_info", "get_structure"]

# The tool gives up after 300 seconds. Measured: 6 seconds for a log of 1 GB
DATA_SECONDS = 290

OUTLINED = (
    "This is an outline. To see a part, pass its key_path. schema_file has the whole "
    "schema."
)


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


def get_schema(
    path: Path,
    schema_manager: SchemaManager,
    schema_url: str | None = None,
    key_path: str | None = None,
    page: int = 1,
) -> SchemaResponse:
    """Show the schema of a file, or another one.

    Args:
        path: The file.
        schema_manager: Finds and reads the schema.
        schema_url: The schema to show. A relative path starts in the folder of the file.
        key_path: The part of the schema to show.
        page: The page to show, if the reply is an outline.

    Raises:
        InputError: If the key path is invalid, or leads to nothing in the schema.
    """
    deadline = time.monotonic() + DATA_SECONDS
    try:
        schema_named = None if schema_url else schema_named_in(path, DATA_SECONDS)
    except CoreError as e:
        raise InputError(str(e)) from e
    found = schema_manager.find_schemas(path, schema_named, schema_url)
    response = show_found_schema(path, found, key_path, page, schema_manager, deadline)
    if note := search_note(found.notes):
        response.message = f"{response.message}\n{note}"
    return response


def show_found_schema(
    path: Path,
    found: FoundSchemas,
    key_path: str | None,
    page: int,
    schema_manager: SchemaManager,
    deadline: float,
) -> SchemaResponse:
    """Show the schema that was found for a file, or say why there is not one."""
    schemas = found.schemas
    if len(schemas) != 1:
        message = (
            several_schemas_message(path, schemas)
            if schemas
            else no_schema_message(path, found)
        )
        return SchemaResponse(success=False, file=str(path), message=message)

    [schema] = schemas
    try:
        schema_file = schema_manager.get_schema_path(schema)
        shown = show_schema(
            schema_file,
            seconds=deadline - time.monotonic(),
            key_path=key_path,
            page=page,
        )
    except RefusedError as e:
        raise InputError(str(e)) from e
    except (UnusableSchemaError, UnusableFileError) as e:
        note = implied_note(path, found)
        message = (
            f"The schema {address_of(schema)} cannot be shown: {e}"
            if schema.source == "call"
            else unchecked_schema_message(path, schema, str(e), note)
        )
        return SchemaResponse(success=False, file=str(path), message=message)
    except CoreError as e:
        return SchemaResponse(
            success=False,
            file=str(path),
            message=f"The schema cannot be shown, but schema_file has it. {e}",
            schema_info=schema,
            schema_file=str(schema_file),
        )
    response = SchemaResponse(
        success=True,
        file=str(path),
        message="Schema found",
        schema=shown.value,
        title=shown.title,
        description=shown.description,
        schema_info=schema,
        schema_file=str(schema_file),
    )
    if outline := shown.outline:
        response.outline, response.page, response.pages = (
            outline.text,
            outline.page,
            outline.pages,
        )
        response.message = " ".join([OUTLINED, *outline.notes])
    return response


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
        InputError: If the file cannot be read, or has nothing at the key path.
    """
    require_format_enabled(detect_file_format(path))
    try:
        found = outline(
            path,
            seconds=DATA_SECONDS,
            key_path=key_path,
            page=page,
            document_index=document_index,
            kinds_by=kinds_by,
        )
    except CoreError as e:
        raise InputError(str(e)) from e
    # An outline needs no schema, so it waits for one only as long as a check after an edit
    deadline = time.monotonic() + QUICK_FETCH_SECONDS
    schemas = schema_manager.find_schemas(
        path, found.schema_named, git_deadline=deadline
    )
    notes = [*found.notes, search_note(schemas.notes)]
    return DataResponse(
        success=True,
        file=str(path),
        result=found.text,
        page=found.page,
        pages=found.pages,
        advisory=" ".join(note for note in notes if note) or None,
        schema_info=schemas.schemas[0] if len(schemas.schemas) == 1 else None,
    )
