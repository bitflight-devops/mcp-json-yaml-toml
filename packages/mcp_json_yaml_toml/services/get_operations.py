"""Get operations of the ``data`` tool.

They are the outline, the schema, and the server information.
"""

from __future__ import annotations

import datetime
import time
from typing import TYPE_CHECKING, Any

from mcp_json_yaml_toml.backends.core import CoreError, outline
from mcp_json_yaml_toml.config import require_format_enabled
from mcp_json_yaml_toml.errors import InputError
from mcp_json_yaml_toml.formats.base import detect_file_format
from mcp_json_yaml_toml.json_utils import dump_json
from mcp_json_yaml_toml.key_paths import KeyPath, parse_key_path
from mcp_json_yaml_toml.models.responses import (
    DataResponse,
    SchemaResponse,
    ServerInfoResponse,
)
from mcp_json_yaml_toml.runtime import SERVER_START_TIME
from mcp_json_yaml_toml.schemas.git_files import QUICK_FETCH_SECONDS
from mcp_json_yaml_toml.schemas.models import UnusableSchemaError
from mcp_json_yaml_toml.services.schema_validation import (
    address_of,
    implied_note,
    no_schema_message,
    read_schema,
    search_note,
    several_schemas_message,
    unchecked_schema_message,
)
from mcp_json_yaml_toml.services.union_errors import cut_middle
from mcp_json_yaml_toml.version import __version__

if TYPE_CHECKING:
    from pathlib import Path

    from mcp_json_yaml_toml.schemas import SchemaManager
    from mcp_json_yaml_toml.schemas.models import FoundSchemas

__all__ = ["get_schema", "get_server_info", "get_structure"]

# What a schema says about itself comes beside an outline that fills most of a page
MAX_ABOUT_CHARS = 1_000

# A longer schema is shown as an outline. A page of one has as many at most.
MAX_CHARS = 9_500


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
        page: The page to show, if the schema is so long that it is outlined.

    Raises:
        InputError: If the key path is invalid, or leads to nothing in the schema.
    """
    key = parsed_key_path(key_path or ".")
    found = schema_manager.find_schemas(path, schema_url)
    response = read_found_schema(path, found, key, page, schema_manager)
    if note := search_note(found.notes):
        response.message = f"{response.message}\n{note}"
    return response


def read_found_schema(
    path: Path,
    found: FoundSchemas,
    key: KeyPath,
    page: int,
    schema_manager: SchemaManager,
) -> SchemaResponse:
    """Read the schema that was found for a file, or say why there is not one."""
    schemas = found.schemas
    if len(schemas) != 1:
        message = (
            several_schemas_message(path, schemas)
            if schemas
            else no_schema_message(path, found.unavailable)
        )
        return SchemaResponse(success=False, file=str(path), message=message)

    [schema] = schemas
    try:
        schema_file = schema_manager.get_schema_path(schema)
        content = read_schema(schema_file)
    except UnusableSchemaError as e:
        note = implied_note(path, found)
        message = (
            f"The schema {address_of(schema)} cannot be shown: {e}"
            if schema.source == "call"
            else unchecked_schema_message(path, schema, str(e), note)
        )
        return SchemaResponse(success=False, file=str(path), message=message)
    part = part_at(content, key)
    shown = {"schema": part, "message": "Schema found"}
    if len(dump_json(part)) > MAX_CHARS:
        shown = outline_of_schema(schema_file, part, key, page)
    return SchemaResponse(
        success=True,
        file=str(path),
        schema_info=schema,
        schema_file=str(schema_file),
        **shown,
    )


def outline_of_schema(
    schema_file: Path, part: Any, key: KeyPath, page: int
) -> dict[str, Any]:
    """Describe a schema, or a part of one, that is too long for a reply."""
    about = part if isinstance(part, dict) else {}
    texts = {name: about.get(name) for name in ("title", "description")}
    shown: dict[str, Any] = {
        name: cut_middle(value, MAX_ABOUT_CHARS)
        for name, value in texts.items()
        if isinstance(value, str)
    }
    try:
        found = outline(schema_file, key_path=key.text, page=page)
    except CoreError as e:
        # The caller can still read the file
        return {
            **shown,
            "message": f"The schema is too long to show. schema_file has it. {e}",
        }
    return {
        **shown,
        "outline": found.text,
        "page": found.page,
        "pages": found.pages,
        "message": (
            "This is an outline, because the schema is long. To see a part, pass its "
            "key_path. schema_file has the whole schema"
        ),
    }


def part_at(schema: Any, key: KeyPath) -> Any:
    """Get the part of a schema at a key path.

    Raises:
        InputError: If there is nothing.
    """
    part = schema
    for name in key.parts:
        try:
            # A text has parts too, but no key path leads to them
            children = part if isinstance(part, dict | list) else {}
            part = children[int(name) if isinstance(children, list) else name]
        except (LookupError, ValueError) as e:
            raise InputError(f"The schema has nothing at '{key.text}'") from e
    return part


def parsed_key_path(key_path: str) -> KeyPath:
    """Split a key path into its parts.

    Raises:
        InputError: If the text is not a key path.
    """
    try:
        return parse_key_path(key_path)
    except ValueError as e:
        raise InputError(str(e)) from e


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
            key_path=key_path,
            page=page,
            document_index=document_index,
            kinds_by=kinds_by,
        )
    except CoreError as e:
        raise InputError(str(e)) from e
    # An outline needs no schema, so it waits for one only as long as a check after an edit
    deadline = time.monotonic() + QUICK_FETCH_SECONDS
    schemas = schema_manager.find_schemas(path, git_deadline=deadline)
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
