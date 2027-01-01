"""Check that a file can be parsed and fits its schema."""

from __future__ import annotations

import math
from pathlib import Path
from typing import TYPE_CHECKING, Any

from pydantic import TypeAdapter

from mcp_json_yaml_toml.backends.base import (
    FormatType,
    YQBinaryNotFoundError,
    YQExecutionError,
)
from mcp_json_yaml_toml.backends.yq import execute_yq
from mcp_json_yaml_toml.errors import InputError
from mcp_json_yaml_toml.formats.base import (
    MultiDocumentYaml,
    check_input_file,
    parse_content_for_validation,
    resolve_file_path,
    text_to_check,
)
from mcp_json_yaml_toml.formats.json_lines import JsonLines, read_json_lines
from mcp_json_yaml_toml.json_text import OutsideJson
from mcp_json_yaml_toml.schemas.manager import name_problems
from mcp_json_yaml_toml.schemas.messages import (
    implied_note,
    list_places,
    no_schema_message,
    several_schemas_message,
    unchecked_schema_message,
    unread_state,
)
from mcp_json_yaml_toml.schemas.models import SchemaInfo, UnusableSchemaError
from mcp_json_yaml_toml.services.json_note import json_note
from mcp_json_yaml_toml.services.schema_validation import (
    SchemaCheck,
    check_document,
    check_documents,
    check_lines,
)

if TYPE_CHECKING:
    from mcp_json_yaml_toml.schemas.manager import SchemaManager
    from mcp_json_yaml_toml.schemas.models import FoundSchemas

__all__ = ["SCHEMA_REPLY", "validate_file"]

SCHEMA_REPLY = TypeAdapter(SchemaInfo)


def validate_file(
    file_path: str | None,
    schema_path: str | None,
    schema_paths: list[str] | None,
    schema_url: str | None,
    document_index: int | None,
    schema_manager: SchemaManager,
    deadline: float = math.inf,
    *,
    for_everyone: bool = False,
) -> dict[str, Any]:
    """Handle validate action.

    That a file parses and that it fits a schema are two results, and only a schema
    check can say "valid". When ``time.monotonic`` reaches the deadline, the check of
    JSON lines stops. What is outside the project, and a copy that only this computer
    has, is left out if the result is ``for_everyone``.
    """
    if not file_path:
        raise InputError("file_path required for validate action")
    if schema_url and (schema_path or schema_paths):
        raise InputError("Use schema_url or a schema path, not both")
    path = resolve_file_path(file_path)
    input_format, document_index = check_input_file(path, document_index)

    response: dict[str, Any] = {"file": str(path), "format": input_format}
    try:
        data, outside = parse_file(path, input_format)
    except (YQExecutionError, InputError) as e:
        return response | {
            "parses": False,
            "parse_error": str(e),
            "schema_check": "not checked",
        }
    response["parses"] = True
    if isinstance(data, JsonLines) and data.problem:
        response |= {"parses": False, "parse_error": data.problem}

    if schema_paths:
        checked = check_with_schema_paths(data, schema_paths, document_index)
    elif schema_path:
        file = resolve_file_path(schema_path)
        check = check_data(data, file, document_index, deadline)
        checked = check_fields(check) | {"schema_file": str(file)}
    else:
        found = schema_manager.find_schemas(
            path, schema_url, looks_for_catalogs=True, for_everyone=for_everyone
        )
        checked = check_with_found_schemas(
            path, data, found, document_index, schema_manager, deadline
        )
        checked.update(**found.notes)
    return response | checked | note_fields(path, outside, checked.get("schema_file"))


def note_fields(
    path: Path, outside: OutsideJson, schema_file: str | None
) -> dict[str, str]:
    """Say what a ``.json`` file holds that JSON has not, if there is a note to make."""
    note = json_note(path, outside, Path(schema_file) if schema_file else None)
    return {"note": f"`{path}` {note}"} if note else {}


def parse_file(path: Path, input_format: FormatType) -> tuple[Any, OutsideJson]:
    """Parse a file for the check of its content.

    Raises:
        InputError: If the file is not UTF-8 text, cannot be parsed, or has no JSON line.
        YQExecutionError: If yq cannot parse it.
        YQBinaryNotFoundError: If there is no yq to parse it.
    """
    if input_format == FormatType.JSONL:
        lines = read_json_lines(path)
        if lines.bad_lines and not lines.records:
            raise InputError(lines.problem)
        return lines, OutsideJson()
    text = text_to_check(path.read_bytes(), input_format)
    # Only JSON is read without yq, so only JSON needs yq to say where it breaks. yq as
    # JSON refuses inf and nan, which YAML and TOML have, and is slow on large TOML.
    if input_format == FormatType.JSON:
        execute_yq(".", input_file=path, input_format=input_format)
    try:
        return parse_content_for_validation(text, input_format)
    except InputError as e:
        if isinstance(e.__cause__, YQBinaryNotFoundError):
            raise e.__cause__ from None
        raise


def check_with_schema_paths(
    data: Any, schema_paths: list[str], document_index: int | None
) -> dict[str, Any]:
    """Check each YAML document against the schema file that the call names for it."""
    if not isinstance(data, MultiDocumentYaml):
        raise InputError(
            "schema_paths needs a YAML file with several documents. "
            "Use schema_path for a file with one"
        )
    files = [resolve_file_path(path) for path in schema_paths]
    check = check_documents(data, files, document_index)
    return check_fields(check) | {"schema_files": [str(file) for file in files]}


def check_with_found_schemas(
    path: Path,
    data: Any,
    found: FoundSchemas,
    document_index: int | None,
    schema_manager: SchemaManager,
    deadline: float,
) -> dict[str, Any]:
    """Check data against the schema that was found for its file, if it is only one."""
    schemas = found.schemas
    if len(schemas) == 1:
        return check_with_found_schema(
            path, data, found, document_index, schema_manager, deadline
        )
    message = (
        several_schemas_message(path, schemas)
        if schemas
        else no_schema_message(path, found)
    )
    fields = check_fields(SchemaCheck("not checked", message))
    return fields | {"schemas_found": len(schemas)}


def check_with_found_schema(
    path: Path,
    data: Any,
    found: FoundSchemas,
    document_index: int | None,
    schema_manager: SchemaManager,
    deadline: float,
) -> dict[str, Any]:
    """Check data against the only schema that was found for its file."""
    [schema] = found.schemas
    note = implied_note(path, found, names_unavailable=False)
    fields: dict[str, Any] = {"schema_info": SCHEMA_REPLY.dump_python(schema)}
    if note and found.unavailable:
        fields["not_searched"] = list_places(name_problems(found.unavailable))
    try:
        file = schema_manager.get_schema_path(schema)
    except UnusableSchemaError as e:
        check = SchemaCheck("not checked", str(e))
    else:
        fields["schema_file"] = str(file)
        check = check_data(data, file, document_index, deadline)
    if found.unread and check.result == "valid":
        check.valid_part = f"It has the right form, but {unread_state(found.unread)}."
    elif found.unread:
        check.message += f". It {unread_state(found.unread)}"
    if check.result == "not checked":
        check.message = unchecked_schema_message(path, schema, check.message, note)
    elif note and check.valid_part:
        # Part of the content was left out, so it does not fit the schema yet
        check.message = note
    elif note:
        result = check.message or "The content fits its implied schema"
        check.message = f"{result}.\n{note}"
    return check_fields(check) | fields


def check_data(
    data: Any, schema: Path, document_index: int | None, deadline: float
) -> SchemaCheck:
    """Check all documents of a file, or one of them, against the same schema."""
    if isinstance(data, JsonLines):
        return check_lines(data, schema, deadline)
    if isinstance(data, MultiDocumentYaml):
        return check_documents(data, [schema] * len(data), document_index)
    return check_document(data, schema)


def check_fields(check: SchemaCheck) -> dict[str, Any]:
    """Describe a check of a file in the fields of the response."""
    message = "\n".join(filter(None, (check.valid_part, check.message)))
    fields: dict[str, Any] = {"schema_check": check.whole_result}
    if message:
        fields["schema_message"] = message
    if check.document_results is not None:
        fields["document_results"] = check.document_results
    return fields
