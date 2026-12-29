"""Set, delete, and edit operations of the ``data`` tool."""

from __future__ import annotations

import contextlib
import os
import secrets
import tempfile
from pathlib import Path
from typing import TYPE_CHECKING, Any, Literal

from fastmcp.exceptions import ToolError

from mcp_json_yaml_toml.backends.base import FormatType, YQExecutionError
from mcp_json_yaml_toml.backends.yq import execute_yq, parse_whole_input
from mcp_json_yaml_toml.backends.yq_process import decode_json_values, run_yq
from mcp_json_yaml_toml.formats.base import (
    check_input_file,
    parse_content_for_validation,
    parse_set_value,
    wrap_mutation_expression_for_document,
)
from mcp_json_yaml_toml.json_text import delete_json_value, set_json_value
from mcp_json_yaml_toml.json_utils import dump_json, expand_small_floats
from mcp_json_yaml_toml.key_paths import (
    delete_expression,
    locate,
    locate_existing,
    parse_key_path,
    set_expression,
    skeleton_expression,
)
from mcp_json_yaml_toml.models.responses import MutationResponse
from mcp_json_yaml_toml.schemas.models import UnusableSchemaError
from mcp_json_yaml_toml.services.change_list import describe_changes
from mcp_json_yaml_toml.services.expression_edit import Edited, edit_text
from mcp_json_yaml_toml.services.schema_validation import (
    guess_note,
    several_schemas_message,
    unchecked_schema_message,
    validate_against_schema_documents,
)
from mcp_json_yaml_toml.toml_utils import delete_toml_key, set_toml_value
from mcp_json_yaml_toml.yaml_optimizer import optimize_yaml_file
from mcp_json_yaml_toml.yaml_utils import count_yaml_documents

if TYPE_CHECKING:
    from collections.abc import Callable, Generator

    from mcp_json_yaml_toml.key_paths import KeyPath
    from mcp_json_yaml_toml.schemas import SchemaInfo, SchemaManager

__all__ = ["delete_value", "edit_with_expression", "set_value"]


def read_text(path: Path) -> str:
    """Read a file with one kind of line break."""
    return path.read_bytes().decode().replace("\r\n", "\n")


def set_in_documents(
    documents: dict[int, Any],
    key_path: KeyPath,
    json_value: str,
    alias_marker: str | None,
) -> dict[int, str]:
    """Get the yq expression that sets a value in each document.

    Raises:
        KeyError: If a document has no such list position, not even as the next one.
        TypeError: If the path goes through a value in a document.
        ValueError: If the path hits a YAML alias key or its anchor name.
    """
    return {
        index: set_expression(locate(document, key_path, alias_marker), json_value)
        for index, document in documents.items()
    }


def delete_in_documents(
    documents: dict[int, Any], key_path: KeyPath, alias_marker: str | None
) -> dict[int, str]:
    """Get the yq expression that deletes a value in each document that has it.

    Raises:
        KeyError: If no document has the value.
        TypeError: If the path goes through a value, and no document has the value.
        ValueError: If the path hits a YAML alias key or its anchor name.
    """
    expressions = {}
    errors = []
    for index, document in documents.items():
        try:
            expressions[index] = delete_expression(
                locate_existing(document, key_path, alias_marker)
            )
        except (KeyError, TypeError) as e:
            errors.append(e)
    if not expressions:
        raise errors[0]
    return expressions


def check_anchors_exist(edited: str) -> None:
    """Check that an edit did not remove an anchor that other values still use.

    Raises:
        ValueError: If the edited YAML cannot be read again.
    """
    try:
        count_yaml_documents(edited)
    except YQExecutionError as e:
        raise ValueError(
            "The edit removes a value that other places in the file use through a YAML "
            f"alias. Change those places first ({e})"
        ) from e


def edit_with_yq(
    path: Path,
    key_path: KeyPath,
    get_expressions: Callable[[dict[int, Any], str | None], dict[int, str]],
    input_format: FormatType,
    document_index: int | None,
) -> str:
    """Return the content of a file after an edit, without writing it.

    Args:
        path: File to read.
        key_path: What the edit changes.
        get_expressions: Gets the edit of each document from what ``locate`` needs to
            know of the documents, with the marker used for YAML alias keys.
        input_format: Format of the file.
        document_index: YAML document to edit. All are edited without it.

    Raises:
        KeyError: If the key path does not lead to a place in the file.
        OSError: If the file cannot be read.
        TypeError: If the key path goes through a value.
        ValueError: If the key path names the whole file, a YAML merge key, or a YAML
            alias key, or if a file with CRLF is not UTF-8, or if YAML aliases would
            lose their anchor.
        YQExecutionError: If yq fails.
    """
    if input_format == FormatType.YAML and "<<" in key_path.parts:
        # yq also drops a quoted "<<" when it resolves aliases, so locate cannot see it
        raise ValueError(f"'{key_path.text}' has the YAML merge key '<<' in it")
    content = path.read_bytes()
    alias_marker = (
        secrets.token_hex(8)
        if input_format == FormatType.YAML and b"*" in content
        else None
    )
    # yq adds blank lines after comments, or moves them, in CRLF input
    has_crlf = b"\r\n" in content
    input_data = content.replace(b"\r\n", b"\n").decode() if has_crlf else None
    input_file = None if has_crlf else path
    skeletons = run_yq(
        skeleton_expression(key_path, alias_marker),
        input_data=input_data,
        input_file=input_file,
        input_format=input_format,
        output_format=FormatType.JSON,
        options=("-I0",),
    )
    documents = dict(enumerate(decode_json_values(skeletons.stdout)))
    is_only_document = len(documents) == 1
    if document_index is not None:
        documents = {document_index: documents[document_index]}
    edited = execute_yq(
        " | ".join(
            wrap_mutation_expression_for_document(
                expression, None if is_only_document else index
            )
            for index, expression in get_expressions(documents, alias_marker).items()
        ),
        input_data=input_data,
        input_file=input_file,
        input_format=input_format,
        output_format=input_format,
    ).stdout
    if input_format == FormatType.YAML and "*" in edited:
        check_anchors_exist(edited)
    return edited


def check_against_schema(
    path: Path,
    content: str,
    input_format: FormatType,
    document_index: int | None,
    schemas: list[SchemaInfo],
    schema_manager: SchemaManager,
) -> str | None:
    """Check edited content against the schema of its file.

    Args:
        path: The file.
        content: Its new content.
        input_format: Format of the file.
        document_index: YAML document to check. All are checked without it.
        schemas: The schemas that the file could have.
        schema_manager: Gets the schema.

    Returns:
        What the caller of the tool must know about the check. None if the content fits
        its schema, or if there is none.

    Raises:
        ToolError: If the content breaks a schema that is not a guess.
    """
    if len(schemas) != 1:
        return f"Not validated: {several_schemas_message(schemas)}" if schemas else None
    [schema] = schemas
    try:
        schema_path = schema_manager.get_schema_path(schema)
        validation_data = parse_content_for_validation(content, input_format)
        if validation_data is None:
            return None
        is_valid, msg, documents = validate_against_schema_documents(
            validation_data, schema_path, document_index
        )
    except UnusableSchemaError as e:
        return f"Not validated: {unchecked_schema_message(schema, e)}"
    except ToolError as e:
        if schema.guessed:
            return f"Not validated: {e}"
        raise
    if is_valid:
        return None
    if not schema.guessed:
        raise ToolError(f"Schema validation failed: {msg}")
    if documents:
        msg = "; ".join(
            f"document {document['document_index']}: {document['message']}"
            for document in documents
            if not document["valid"]
        )
    return (
        f"After this edit, {path.name} breaks the schema {schema.url}."
        f"{guess_note(schema)} {msg}"
    )


def newline_of(content: bytes) -> str:
    """Get the line ending that most lines of a file have."""
    crlf_count = content.count(b"\r\n")
    return "\r\n" if crlf_count * 2 > content.count(b"\n") else "\n"


def write_dry_run(path: Path, content: str, newline: str) -> str:
    """Write the result of a dry run to a new file that only this user can read.

    Returns:
        The path of the new file, which is in the system's folder for such files.
    """
    descriptor, name = tempfile.mkstemp(
        prefix=f"dry-run-{path.stem}-", suffix=path.suffix
    )
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8", newline=newline) as file:
            file.write(content)
    except BaseException:
        Path(name).unlink()
        raise
    return name


def list_changes(
    text: str, edited: Edited, input_format: FormatType
) -> tuple[int | None, list[str] | None, list[str]]:
    """Describe what an edit changes.

    Returns:
        How many changes there are, and the first ones. Both are None if the data cannot
        be compared. Then a list of what the caller of the tool must know about it.
    """
    try:
        old = edited.old or parse_whole_input(text, input_format)
        new = edited.new or parse_whole_input(edited.content, input_format)
    except YQExecutionError as e:
        return None, None, [f"Cannot list the changes: {e}"]
    changed, changes = describe_changes(old, new)
    notes = ["Only comments, notation or order change"] if not changed else []
    return changed, changes, notes


@contextlib.contextmanager
def edit_errors(operation: str, input_format: FormatType) -> Generator[None]:
    """Name the operation in the errors of an edit.

    Raises:
        ToolError: In place of any error that an edit can cause.
    """
    try:
        yield
    except (
        YQExecutionError,
        KeyError,
        TypeError,
        ValueError,
        OSError,
        RecursionError,
    ) as e:
        label = (
            f"TOML {operation}"
            if input_format == FormatType.TOML
            else operation.capitalize()
        )
        raise ToolError(f"{label} operation failed: {e}") from e


def save_edit(
    path: Path,
    edit: Callable[[], Edited],
    *,
    operation: Literal["set", "delete", "edit"],
    input_format: FormatType,
    document_index: int | None,
    schema_manager: SchemaManager,
    schema_url: str | None,
    dry_run: bool,
) -> MutationResponse:
    """Write the edited content of a file, unless it breaks the file's schema.

    A schema that is only a guess, or that cannot be used, does not stop the edit. The
    response then says what the check found, or why there was none.

    Args:
        path: File to change.
        edit: Returns the new content.
        operation: Named in errors. A delete cannot add repeated YAML values, so only
            the others replace them with anchors.
        input_format: Format of the file.
        document_index: YAML document to validate. All are validated without it.
        schema_manager: Finds the schema of the file.
        schema_url: Schema to use in place of the one that is found.
        dry_run: Whether to write the result to a new file and leave this one alone.

    Raises:
        ToolError: If the edit, its validation, or the write fails. The file is then
            unchanged, unless the write itself failed.
    """
    schemas = schema_manager.find_schemas(path, schema_url)
    optimized = None
    lists_changes = dry_run or operation == "edit"
    response = MutationResponse(
        success=True,
        result="File modified successfully",
        file=str(path),
        schema_info=schemas[0] if len(schemas) == 1 else None,
    )
    with edit_errors(operation, input_format):
        before = path.read_bytes()
        edited = edit()
        notes = list(edited.notes)
        text = before.decode().replace("\r\n", "\n") if lists_changes else None
        if edited.content == text:
            response.result = "Nothing changes, so nothing was written"
            response.changed = 0
            response.message = ". ".join(notes) or None
            return response
        if operation != "delete" and input_format == FormatType.YAML:
            optimized = optimize_yaml_file(edited.content)
        content = optimized or edited.content
        check_note = check_against_schema(
            path, content, input_format, document_index, schemas, schema_manager
        )
        if text is not None:
            response.changed, response.changes, change_notes = list_changes(
                text, edited, input_format
            )
            notes += change_notes
            if not schemas:
                notes.append("Not validated: no schema was found for this file")
        newline = newline_of(before)
        if dry_run:
            response.result = "Dry run: the file is unchanged"
            response.result_file = write_dry_run(path, content, newline)
        elif path.read_bytes() != before:
            raise ValueError("Another program changed the file meanwhile. Try again")
        else:
            path.write_text(content, encoding="utf-8", newline=newline)

    if optimized is not None:
        done = "Result" if dry_run else "File modified and"
        notes.insert(0, f"{done} optimized with YAML anchors")
    if check_note:
        notes.append(check_note)
    response.optimized = optimized is not None
    response.message = ". ".join(notes) or None
    return response


def set_value(
    path: Path,
    key_path: str | None,
    value: str | None,
    value_type: Literal["string", "number", "boolean", "null", "json"] | None,
    *,
    document_index: int | None,
    schema_manager: SchemaManager,
    schema_url: str | None = None,
    dry_run: bool = False,
) -> MutationResponse:
    """Set the value at a key path, creating missing parents.

    Raises:
        ToolError: If an argument is missing or invalid, or the edit fails.
    """
    if key_path is None:
        raise ToolError("key_path is required for operation='set'")
    if value is None and value_type != "null":
        raise ToolError(
            "value is required for operation='set' (except when value_type='null')"
        )
    input_format, document_index = check_input_file(path, document_index)
    parsed_value = parse_set_value(value, value_type)

    def edit() -> Edited:
        target = parse_key_path(key_path)
        if input_format == FormatType.TOML:
            return Edited(set_toml_value(path, target, parsed_value))
        if input_format == FormatType.JSON:
            return Edited(set_json_value(read_text(path), target, parsed_value))
        json_value = expand_small_floats(dump_json(parsed_value))
        return Edited(
            edit_with_yq(
                path,
                target,
                lambda documents, alias_marker: set_in_documents(
                    documents, target, json_value, alias_marker
                ),
                input_format,
                document_index,
            )
        )

    return save_edit(
        path,
        edit,
        operation="set",
        input_format=input_format,
        document_index=document_index,
        schema_manager=schema_manager,
        schema_url=schema_url,
        dry_run=dry_run,
    )


def delete_value(
    path: Path,
    key_path: str | None,
    *,
    document_index: int | None,
    schema_manager: SchemaManager,
    schema_url: str | None = None,
    dry_run: bool = False,
) -> MutationResponse:
    """Delete the key or the array element at a key path.

    Raises:
        ToolError: If the key path is missing or invalid, or the edit fails.
    """
    if key_path is None:
        raise ToolError("key_path is required for operation='delete'")
    input_format, document_index = check_input_file(path, document_index)

    def edit() -> Edited:
        target = parse_key_path(key_path)
        if input_format == FormatType.TOML:
            return Edited(delete_toml_key(path, target))
        if input_format == FormatType.JSON:
            return Edited(delete_json_value(read_text(path), target))
        return Edited(
            edit_with_yq(
                path,
                target,
                lambda documents, alias_marker: delete_in_documents(
                    documents, target, alias_marker
                ),
                input_format,
                document_index,
            )
        )

    return save_edit(
        path,
        edit,
        operation="delete",
        input_format=input_format,
        document_index=document_index,
        schema_manager=schema_manager,
        schema_url=schema_url,
        dry_run=dry_run,
    )


def edit_with_expression(
    path: Path,
    expression: str | None,
    *,
    document_index: int | None,
    schema_manager: SchemaManager,
    schema_url: str | None = None,
    dry_run: bool = False,
) -> MutationResponse:
    """Change a file with a yq expression, and list what changed.

    Raises:
        ToolError: If the expression is missing, or the edit fails.
    """
    if not expression:
        raise ToolError("expression is required for operation='edit'")
    input_format, document_index = check_input_file(path, document_index)
    return save_edit(
        path,
        lambda: edit_text(read_text(path), expression, input_format, document_index),
        operation="edit",
        input_format=input_format,
        document_index=document_index,
        schema_manager=schema_manager,
        schema_url=schema_url,
        dry_run=dry_run,
    )
