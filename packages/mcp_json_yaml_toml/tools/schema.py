"""The ``data_schema`` tool -- unified schema operations."""

from __future__ import annotations

import math
import time
from pathlib import Path
from typing import TYPE_CHECKING, Annotated, Any, Literal

from fastmcp.exceptions import ToolError
from fastmcp.prompts import prompt
from fastmcp.tools import tool
from pydantic import Field, TypeAdapter

from mcp_json_yaml_toml.backends.base import (
    FormatType,
    YQBinaryNotFoundError,
    YQExecutionError,
)
from mcp_json_yaml_toml.backends.yq import execute_yq
from mcp_json_yaml_toml.formats.base import (
    MultiDocumentYaml,
    check_input_file,
    parse_content_for_validation,
    resolve_file_path,
    text_to_check,
)
from mcp_json_yaml_toml.formats.json_lines import JsonLines, read_json_lines
from mcp_json_yaml_toml.json_text import OutsideJson
from mcp_json_yaml_toml.runtime import schema_manager
from mcp_json_yaml_toml.schemas.config_file import load_config
from mcp_json_yaml_toml.schemas.git_files import shown_url
from mcp_json_yaml_toml.schemas.loading import search_entries
from mcp_json_yaml_toml.schemas.manager import name_problems, shown_address
from mcp_json_yaml_toml.schemas.models import SchemaInfo, UnusableSchemaError
from mcp_json_yaml_toml.services.json_note import json_note
from mcp_json_yaml_toml.services.schema_validation import (
    SchemaCheck,
    check_document,
    check_documents,
    check_lines,
    guess_note,
    no_schema_message,
    several_schemas_message,
    unchecked_schema_message,
    unread_state,
)

if TYPE_CHECKING:
    from collections.abc import Callable

    from mcp_json_yaml_toml.schemas.manager import SchemaManager
    from mcp_json_yaml_toml.schemas.models import FoundSchemas

# A client that waits 60 seconds gets an error, and learns nothing about the file
CALL_SECONDS = 50
MAX_FOUND_SCHEMAS = 10
MAX_FOUND_PATTERNS = 5
SCHEMA_REPLY = TypeAdapter(SchemaInfo)
SKILLS = Path(__file__).parents[1] / "skills"
CHECK_THE_CHOICE = (
    "A file can pass the check of a wrong schema, so choose one only if its "
    "description or files show that it is for this kind of file"
)


def handle_schema_validate(
    file_path: str | None,
    schema_path: str | None,
    schema_paths: list[str] | None,
    schema_url: str | None,
    document_index: int | None,
    schema_manager: SchemaManager,
    deadline: float = math.inf,
) -> dict[str, Any]:
    """Handle validate action.

    That a file parses and that it fits a schema are two results, and only a schema
    check can say "valid". When ``time.monotonic`` reaches the deadline, the check of
    JSON lines stops.
    """
    if not file_path:
        raise ToolError("file_path required for validate action")
    if schema_url and (schema_path or schema_paths):
        raise ToolError("Use schema_url or a schema path, not both")
    path = resolve_file_path(file_path)
    input_format, document_index = check_input_file(path, document_index)

    response: dict[str, Any] = {"file": str(path), "format": input_format}
    try:
        data, outside = parse_file(path, input_format)
    except (YQExecutionError, ToolError) as e:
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
        found = schema_manager.find_schemas(path, schema_url, looks_for_catalogs=True)
        checked = check_with_found_schemas(
            path, data, found, document_index, schema_manager, deadline
        )
        if found.old_copies:
            checked["old_copies_used"] = found.old_copies
        if found.unknown_keys:
            checked["unknown_keys"] = found.unknown_keys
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
        ToolError: If the file is not UTF-8 text, cannot be parsed, or has no JSON line.
        YQExecutionError: If yq cannot parse it.
        YQBinaryNotFoundError: If there is no yq to parse it.
    """
    if input_format == FormatType.JSONL:
        lines = read_json_lines(path)
        if lines.bad_lines and not lines.records:
            raise ToolError(lines.problem)
        return lines, OutsideJson()
    text = text_to_check(path.read_bytes(), input_format)
    # Only JSON is read without yq, so only JSON needs yq to say where it breaks. yq as
    # JSON refuses inf and nan, which YAML and TOML have, and is slow on large TOML.
    if input_format == FormatType.JSON:
        execute_yq(".", input_file=path, input_format=input_format)
    try:
        return parse_content_for_validation(text, input_format)
    except ToolError as e:
        if isinstance(e.__cause__, YQBinaryNotFoundError):
            raise e.__cause__ from None
        raise


def check_with_schema_paths(
    data: Any, schema_paths: list[str], document_index: int | None
) -> dict[str, Any]:
    """Check each YAML document against the schema file that the call names for it."""
    if not isinstance(data, MultiDocumentYaml):
        raise ToolError(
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
            data, found, document_index, schema_manager, deadline
        )
    message = (
        several_schemas_message(schemas)
        if schemas
        else no_schema_message(path, schema_manager.catalog_problems)
    )
    fields = check_fields(SchemaCheck("not checked", message))
    return fields | {"schemas_found": len(schemas)}


def check_with_found_schema(
    data: Any,
    found: FoundSchemas,
    document_index: int | None,
    schema_manager: SchemaManager,
    deadline: float,
) -> dict[str, Any]:
    """Check data against the only schema that was found for its file."""
    [schema] = found.schemas
    fields: dict[str, Any] = {"schema_info": SCHEMA_REPLY.dump_python(schema)}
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
        check.message = unchecked_schema_message(schema, check.message)
    elif schema.guessed and check.result == "invalid":
        check.message += f".{guess_note(schema)}"
    elif schema.guessed and check.valid_part:
        # Part of the content was left out, so it does not fit the schema yet
        check.message = guess_note(schema).strip()
    elif schema.guessed:
        check.message = (
            f"The content fits {schema.name}, but this schema is only a guess from the "
            "file's path, so it can be the wrong one"
        )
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
    message = f"{check.valid_part} {check.message}".strip()
    fields: dict[str, Any] = {"schema_check": check.whole_result}
    if message:
        fields["schema_message"] = message
    if check.document_results is not None:
        fields["document_results"] = check.document_results
    return fields


def handle_schema_scan(
    search_paths: list[str] | None, max_depth: int, schema_manager: SchemaManager
) -> dict[str, Any]:
    """Handle scan action."""
    if not search_paths:
        raise ToolError("search_paths required for scan action")
    paths = [Path(p).expanduser().resolve() for p in search_paths]
    discovered = schema_manager.scan_for_schema_dirs(paths, max_depth=max_depth)
    return {
        "success": True,
        "action": "scan",
        "discovered_count": len(discovered),
        "discovered_dirs": [str(p) for p in discovered],
    }


def handle_schema_add_dir(
    path: str | None, schema_manager: SchemaManager
) -> dict[str, Any]:
    """Handle add_dir action."""
    if not path:
        raise ToolError("path required for add_dir action")
    dir_path = Path(path).expanduser().resolve()
    if not dir_path.exists():
        raise ToolError(f"Directory not found: {path}")
    if not dir_path.is_dir():
        raise ToolError(f"Not a directory: {path}")

    schema_manager.add_custom_dir(dir_path)
    return {
        "success": True,
        "action": "add_dir",
        "directory": str(dir_path),
        "message": "Directory added to schema cache locations",
    }


def handle_schema_add_catalog(
    name: str | None, uri: str | None, schema_manager: SchemaManager
) -> dict[str, Any]:
    """Handle add_catalog action."""
    if not name or not uri:
        raise ToolError("name and uri required for add_catalog action")
    try:
        saved_uri = schema_manager.add_custom_catalog(name, uri)
    except ValueError as e:
        raise ToolError(str(e)) from e
    loaded = schema_manager.load_catalog(saved_uri) is not None
    return {
        "success": True,
        "action": "add_catalog",
        "name": name,
        "uri": shown_address(saved_uri),
        "message": "Custom catalog added"
        if loaded
        else "Custom catalog added, but it could not be loaded",
    }


def handle_schema_associate(
    file_path: str | None,
    schema_url: str | None,
    schema_name: str | None,
    schema_manager: SchemaManager,
) -> dict[str, Any]:
    """Handle associate action, which saves a user schema association."""
    if not file_path:
        raise ToolError("file_path required for associate action")
    file_path_obj = resolve_file_path(file_path)

    url = schema_url
    name = schema_name

    if not url and schema_name:
        url = next(
            (
                entry.url
                for entry in schema_manager.catalog_entries()
                if entry.name == schema_name
            ),
            None,
        )
        if not url:
            raise ToolError(f"Schema '{schema_name}' not found in catalog")

    if not url:
        raise ToolError("Either schema_url or schema_name must be provided")

    schema_manager.add_file_association(file_path_obj, url, name)
    return {
        "success": True,
        "action": "associate",
        "file": str(file_path_obj),
        "schema_name": name or "unknown",
        "schema_url": url,
        "message": "User schema association saved",
    }


def handle_schema_disassociate(
    file_path: str | None, schema_manager: SchemaManager
) -> dict[str, Any]:
    """Handle disassociate action, which removes a user schema association."""
    if not file_path:
        raise ToolError("file_path required for disassociate action")
    file_path_obj = resolve_file_path(file_path, must_exist=False)
    removed = schema_manager.remove_file_association(file_path_obj)
    return {
        "success": True,
        "action": "disassociate",
        "file": str(file_path_obj),
        "removed": removed,
        "message": "User schema association removed"
        if removed
        else "No user schema association found",
    }


def handle_schema_find(
    schema_name: str | None, schema_manager: SchemaManager
) -> dict[str, Any]:
    """Handle find action."""
    if not schema_name or not schema_name.strip():
        raise ToolError("schema_name required for find action")
    found = search_entries(schema_manager.catalog_entries(), schema_name)
    result: dict[str, Any] = {
        "success": True,
        "action": "find",
        "schemas": [
            {
                "name": entry.name,
                "description": entry.description,
                "url": shown_url(entry.url),
                "files": entry.fileMatch[:MAX_FOUND_PATTERNS],
            }
            for entry in found[:MAX_FOUND_SCHEMAS]
        ],
    }
    if found:
        result["note"] = CHECK_THE_CHOICE
    if len(found) > MAX_FOUND_SCHEMAS:
        result["not_listed"] = len(found) - MAX_FOUND_SCHEMAS
    if schema_manager.catalog_problems:
        problems = name_problems(schema_manager.catalog_problems)
        result["not_searched"] = "; ".join(problems)
    return result


def handle_schema_list(schema_manager: SchemaManager) -> dict[str, Any]:
    """Handle list action."""
    config = load_config(schema_manager.config_path)
    catalogs = config.custom_catalogs.items()
    config.custom_catalogs = {name: shown_address(uri) for name, uri in catalogs}
    return {"success": True, "action": "list", "config": config}


@tool(
    timeout=60.0,
    annotations={
        "readOnlyHint": False,
        "destructiveHint": False,
        "idempotentHint": True,
        "openWorldHint": True,
    },
)
def data_schema(
    action: Annotated[
        Literal[
            "validate",
            "scan",
            "add_dir",
            "add_catalog",
            "associate",
            "disassociate",
            "list",
            "find",
        ],
        Field(
            description="Action: validate, scan, add_dir, add_catalog, associate, disassociate, list, or find"
        ),
    ],
    file_path: Annotated[
        str | None,
        Field(description="Path to file (for validate/associate/disassociate actions)"),
    ] = None,
    schema_path: Annotated[
        str | None, Field(description="Path to schema file (for validate action)")
    ] = None,
    schema_paths: Annotated[
        list[str] | None,
        Field(
            description="Optional per-document schema file paths for multi-document YAML (for validate action)"
        ),
    ] = None,
    document_index: Annotated[
        int | None,
        Field(
            description="Optional YAML document index for validate action in multi-document files (0-based)"
        ),
    ] = None,
    schema_url: Annotated[
        str | None,
        Field(
            description="Schema URL (for associate action, and for validate to use it once). In a Git repository: git+https://host/team/repository.git#version:path"
        ),
    ] = None,
    schema_name: Annotated[
        str | None,
        Field(
            description="Schema name from catalog (for associate action), or the name of a tool or format (for find action)"
        ),
    ] = None,
    search_paths: Annotated[
        list[str] | None, Field(description="Paths to scan (for scan action)")
    ] = None,
    path: Annotated[
        str | None, Field(description="Directory path (for add_dir action)")
    ] = None,
    name: Annotated[
        str | None, Field(description="Catalog name (for add_catalog action)")
    ] = None,
    uri: Annotated[
        str | None, Field(description="Catalog URI (for add_catalog action)")
    ] = None,
    max_depth: Annotated[
        int, Field(description="Max search depth (for scan action)")
    ] = 5,
) -> dict[str, Any]:
    """Unified schema operations tool.

    Actions:
    - validate: Check that a file parses, and that it fits its schema
    - scan: Recursively search for schema directories
    - add_dir: Add custom schema directory
    - add_catalog: Add custom schema catalog
    - associate: Save a user schema association, by schema URL or name
    - disassociate: Remove a file's user schema association
    - list: Show current schema configuration
    - find: Search the known schemas for a tool or format

    Example calls:
      - action="validate", file_path="config.json"
      - action="associate", file_path=".gitlab-ci.yml", schema_name="gitlab-ci"
      - action="disassociate", file_path=".gitlab-ci.yml"
      - action="find", schema_name="docker compose"
      - action="list"
    """
    handlers: dict[str, Callable[[], dict[str, Any]]] = {
        "validate": lambda: handle_schema_validate(
            file_path,
            schema_path,
            schema_paths,
            schema_url,
            document_index,
            schema_manager,
            time.monotonic() + CALL_SECONDS,
        ),
        "scan": lambda: handle_schema_scan(search_paths, max_depth, schema_manager),
        "add_dir": lambda: handle_schema_add_dir(path, schema_manager),
        "add_catalog": lambda: handle_schema_add_catalog(name, uri, schema_manager),
        "associate": lambda: handle_schema_associate(
            file_path, schema_url, schema_name, schema_manager
        ),
        "disassociate": lambda: handle_schema_disassociate(file_path, schema_manager),
        "list": lambda: handle_schema_list(schema_manager),
        "find": lambda: handle_schema_find(schema_name, schema_manager),
    }
    return handlers[action]()


def skill_text(name: str) -> str:
    """Read the steps of a skill, without its frontmatter."""
    skill = (SKILLS / name / "SKILL.md").read_text(encoding="utf-8")
    return skill.split("---\n", 2)[2].strip()


@prompt
def setup_jyt() -> str:
    """Set up the checks of this project's data files, option by option."""
    # Not every client lets the agent read the playbook as a resource
    return f"{skill_text('setup-jyt')}\n\n{skill_text('setup-schemas')}"


@prompt
def setup_schemas() -> str:
    """Give each data file of this project its schema, once or as a refresh."""
    return skill_text("setup-schemas")
