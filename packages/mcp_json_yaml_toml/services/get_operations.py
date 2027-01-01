"""Get operations of the ``data`` tool.

They are the outline, the schema, and the server information.
"""

from __future__ import annotations

import datetime
import time
from typing import TYPE_CHECKING, Any

from fastmcp.exceptions import ToolError

from mcp_json_yaml_toml.backends.base import FormatType, YQExecutionError
from mcp_json_yaml_toml.backends.yq import MAX_ALIAS_CHECK_BYTES
from mcp_json_yaml_toml.formats.base import (
    check_input_file,
    detect_file_format,
    wrap_expression_for_document,
)
from mcp_json_yaml_toml.formats.json_lines import read_json_lines
from mcp_json_yaml_toml.json_utils import dump_json
from mcp_json_yaml_toml.key_paths import KeyPath, parse_key_path, read_expression
from mcp_json_yaml_toml.models.responses import (
    DataResponse,
    SchemaResponse,
    ServerInfoResponse,
)
from mcp_json_yaml_toml.runtime import SERVER_START_TIME
from mcp_json_yaml_toml.schemas.git_files import QUICK_FETCH_SECONDS
from mcp_json_yaml_toml.schemas.models import UnusableSchemaError
from mcp_json_yaml_toml.services.outline import MAX_CHARS, outline
from mcp_json_yaml_toml.services.query_operations import execute_on_file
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
from mcp_json_yaml_toml.yaml_utils import describe_key_faults

if TYPE_CHECKING:
    from pathlib import Path

    from mcp_json_yaml_toml.backends.base import YQResult
    from mcp_json_yaml_toml.schemas import SchemaManager
    from mcp_json_yaml_toml.schemas.models import FoundSchemas

__all__ = ["get_schema", "get_server_info", "get_structure"]

# What a schema says about itself comes beside an outline that fills most of a page
MAX_ABOUT_CHARS = 1_000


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
) -> SchemaResponse:
    """Show the schema of a file, or another one.

    Args:
        path: The file.
        schema_manager: Finds and reads the schema.
        schema_url: The schema to show. A relative path starts in the folder of the file.
        key_path: The part of the schema to show.

    Raises:
        ToolError: If the key path is invalid, or leads to nothing in the schema.
    """
    key = parsed_key_path(key_path or ".")
    found = schema_manager.find_schemas(path, schema_url)
    response = read_found_schema(path, found, key, schema_manager)
    if note := search_note(found.notes):
        response.message = f"{response.message}\n{note}"
    return response


def read_found_schema(
    path: Path, found: FoundSchemas, key: KeyPath, schema_manager: SchemaManager
) -> SchemaResponse:
    """Read the schema that was found for a file, or say why there is not one."""
    schemas = found.schemas
    if len(schemas) != 1:
        message = (
            several_schemas_message(path, schemas)
            if schemas
            else no_schema_message(path, schema_manager.catalog_problems)
        )
        return SchemaResponse(success=False, file=str(path), message=message)

    [schema] = schemas
    try:
        schema_file = schema_manager.get_schema_path(schema)
        content = read_schema(schema_file)
    except UnusableSchemaError as e:
        note = implied_note(path, found, schema_manager.catalog_problems)
        message = (
            f"The schema {address_of(schema)} cannot be shown: {e}"
            if schema.source == "call"
            else unchecked_schema_message(path, schema, str(e), note)
        )
        return SchemaResponse(success=False, file=str(path), message=message)
    part = part_at(content, key)
    shown = {"schema": part, "message": "Schema found"}
    if len(dump_json(part)) > MAX_CHARS:
        shown = outline_of_schema(part, key)
    return SchemaResponse(
        success=True,
        file=str(path),
        schema_info=schema,
        schema_file=str(schema_file),
        **shown,
    )


def outline_of_schema(part: Any, key: KeyPath) -> dict[str, str]:
    """Describe a schema, or a part of one, that is too long for a reply."""
    text, deeper = outline([part], key.parts)
    about = part if isinstance(part, dict) else {}
    texts = {name: about.get(name) for name in ("title", "description")}
    example = f", such as {deeper}" if deeper else ""
    return {
        **{
            name: cut_middle(value, MAX_ABOUT_CHARS)
            for name, value in texts.items()
            if isinstance(value, str)
        },
        "outline": text,
        "message": (
            "This is an outline, because the schema is long. To see a part, pass its "
            f"key_path{example}. schema_file has the whole schema"
        ),
    }


def part_at(schema: Any, key: KeyPath) -> Any:
    """Get the part of a schema at a key path.

    Raises:
        ToolError: If there is nothing.
    """
    part = schema
    for name in key.parts:
        try:
            # A text has parts too, but no key path leads to them
            children = part if isinstance(part, dict | list) else {}
            part = children[int(name) if isinstance(children, list) else name]
        except (LookupError, ValueError) as e:
            raise ToolError(f"The schema has nothing at '{key.text}'") from e
    return part


def parsed_key_path(key_path: str) -> KeyPath:
    """Split a key path into its parts.

    Raises:
        ToolError: If the text is not a key path.
    """
    try:
        return parse_key_path(key_path)
    except ValueError as e:
        raise ToolError(str(e)) from e


UNAPPLIED_MERGE_KEY = (
    'A key "<<" in this outline can be a merge key that was not applied. If it is, the keys '
    "below it belong to the mapping around it, except for a key that this mapping has itself."
)


def read_with_merge_keys(
    path: Path, key: KeyPath, document_index: int | None
) -> tuple[YQResult, str] | None:
    """Read a part of a YAML file again, with the merge keys behind aliases applied.

    yq applies them only after it has replaced the aliases of the whole document. That cuts
    off a value that contains itself without an error, so read the part without it first.

    Returns:
        What ``execute_on_file`` returns, or None if yq cannot or must not do that.
    """
    if "<<" in key.parts:
        # The merge key that the path goes through is gone once it is applied
        return None
    if path.stat().st_size > MAX_ALIAS_CHECK_BYTES:
        # execute_yq does not check what these aliases expand to. Measured: over 6 GB for 1 MB.
        return None
    expression = wrap_expression_for_document(
        f"explode(.) | {read_expression(key)}", document_index
    )
    try:
        return execute_on_file(path, f"[[{expression}]]", FormatType.YAML)
    except YQExecutionError:
        return None


def read_documents(
    path: Path, key: KeyPath, document_index: int | None
) -> tuple[list[Any], str]:
    """Read the value at a key path in each document or JSON line of a file.

    Returns:
        The values, and a note on what they leave out or show in another place, if any.

    Raises:
        ToolError: If the file cannot be read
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
        result, left_out = execute_on_file(path, expression, input_format)
    except YQExecutionError as e:
        raise ToolError(f"Cannot outline the file: {e}") from e
    if input_format == FormatType.YAML and '"<<":' in result.stdout:
        if merged := read_with_merge_keys(path, key, document_index):
            result, left_out = merged
        else:
            left_out = f"{left_out} {UNAPPLIED_MERGE_KEY}".strip()

    found = [result.data] if len(result.data) == 1 else result.data
    return [value for [in_document] in found for value in in_document], left_out


# The check is a second yq pass over the whole file. Measured: 13 ms for 6 KB, 96 ms for
# 100 KB, 1.0 s for 1 MB, and 13 s for 16 MB. A larger file is not checked.
MAX_KEY_CHECK_BYTES = 100_000


def yaml_key_faults(path: Path, document_index: int | None) -> str | None:
    """Say which keys of a YAML file the outline does not show as they are, if any."""
    if detect_file_format(path) != FormatType.YAML:
        return None
    try:
        if path.stat().st_size > MAX_KEY_CHECK_BYTES:
            return None
        return describe_key_faults(path, document_index)
    except (YQExecutionError, OSError) as e:
        return f"The keys of the file could not be checked: {e}"


def get_structure(
    path: Path,
    key_path: str | None,
    document_index: int | None,
    schema_manager: SchemaManager,
) -> DataResponse:
    """Outline a file, or the part of it at a key path, and name the schema of the file.

    Raises:
        ToolError: If the file cannot be read, or the key path is invalid.
    """
    key = parsed_key_path(key_path or ".")
    documents, left_out = read_documents(path, key, document_index)
    # An outline needs no schema, so it waits for one only as long as a check after an edit
    deadline = time.monotonic() + QUICK_FETCH_SECONDS
    found = schema_manager.find_schemas(path, git_deadline=deadline)
    schema = found.schemas[0] if len(found.schemas) == 1 else None
    about = (yaml_key_faults(path, document_index), left_out, search_note(found.notes))
    notes = [note for note in about if note]
    if all(document is None for document in documents):
        return DataResponse(
            success=True,
            result=None,
            format=FormatType.JSON,
            file=str(path),
            structure_summary="There is no data here, or only null",
            advisory=" ".join(notes) or None,
            schema_info=schema,
        )

    text, deeper = outline(documents, key.parts)
    if deeper:
        notes.append(
            "The deepest parts are left out. To see more, pass the key_path of one "
            f"value whose keys are named, such as {deeper}"
        )
    return DataResponse(
        success=True,
        result=text,
        format="text",
        file=str(path),
        advisory=" ".join(notes) or None,
        schema_info=schema,
    )
