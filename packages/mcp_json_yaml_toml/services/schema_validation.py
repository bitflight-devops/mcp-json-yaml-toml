"""JSON Schema validation logic extracted from server.py.

Provides schema validation using jsonschema, in the dialect each schema declares.
Uses referencing.Registry for $ref resolution, with the schema cache.
"""

from __future__ import annotations

import re
from bisect import insort
from functools import cache
from typing import TYPE_CHECKING, Any

from fastmcp.exceptions import ToolError
from jsonschema import Draft202012Validator
from jsonschema.exceptions import SchemaError, UnknownType, ValidationError
from jsonschema.validators import validator_for
from referencing import Registry, Resource
from referencing.exceptions import NoSuchResource, Unresolvable
from referencing.jsonschema import DRAFT202012

from mcp_json_yaml_toml.backends.base import FormatType, YQBinaryNotFoundError, YQError
from mcp_json_yaml_toml.backends.yq import execute_yq
from mcp_json_yaml_toml.formats.base import (
    MultiDocumentYaml,
    detect_file_format,
    parse_content_for_validation,
)
from mcp_json_yaml_toml.runtime import schema_manager
from mcp_json_yaml_toml.schemas.models import UnusableSchemaError
from mcp_json_yaml_toml.services.change_list import HIDDEN, shown
from mcp_json_yaml_toml.services.outline import Found

if TYPE_CHECKING:
    from pathlib import Path

    from jsonschema.protocols import Validator

    from mcp_json_yaml_toml.schemas import SchemaInfo

MAX_ERRORS = 20
MAX_SCHEMAS = 20
MAX_VALUE_CHARS = 200

# These list the surplus items of a list after the first ":" or "("
LISTS_ITEMS = {"additionalItems", "items", "unevaluatedItems"}

# What a schema that cannot check data raises. jsonschema does not check the schemas
# that a schema links to, so a mistake in one can raise nearly anything.
SCHEMA_ERRORS = (
    ArithmeticError,
    AttributeError,
    LookupError,
    OSError,
    RecursionError,
    SchemaError,
    ToolError,
    TypeError,
    UnknownType,
    Unresolvable,
    ValueError,
    YQError,
    re.error,
)


def unchecked_schema_message(schema: SchemaInfo, problem: UnusableSchemaError) -> str:
    """Say why a file's schema was not used, and how to give the file another one."""
    return (
        f"The schema for this file could not be used ({schema.url}): "
        f"{str(problem).rstrip('.')}. "
        "To have the file checked, save a working schema in the project, or in a "
        "folder that several projects share. Then call data_schema with "
        'action="associate", this file_path, and the file:// URL of the schema as '
        "schema_url. This server's MCP resource "
        "skill://schema-checks/playbooks/unusable-schema.md has the steps for each cause"
    )


CHOOSE_SCHEMA = (
    "To choose the schema, pass its URL as schema_url in the next set, delete, or edit "
    'of data, or in data_schema with action="validate". To save the choice for this file, call '
    'data_schema with action="associate", this file_path, and the URL as schema_url. '
    'Without these tools, name the schema in the file: with "$schema" in JSON, with a '
    'first line "# yaml-language-server: $schema=URL" in YAML, or "#:schema URL" in TOML'
)


def several_schemas_message(schemas: list[SchemaInfo]) -> str:
    """List the schemas that fit a file equally, and say how to choose one."""
    shown = [f"{schema.name} ({schema.url})" for schema in schemas[:MAX_SCHEMAS]]
    if len(schemas) > MAX_SCHEMAS:
        shown.append(f"and {len(schemas) - MAX_SCHEMAS} more")
    listed = "; ".join(shown)
    return (
        f"{len(schemas)} schemas fit this file equally, so none was used: "
        f"{listed}. {CHOOSE_SCHEMA}."
    )


def guess_note(schema: SchemaInfo) -> str:
    """Say that a schema is a guess and how to choose one. Empty if it was chosen."""
    if not schema.guessed:
        return ""
    return (
        f" This schema, {schema.name}, is only a guess from the file's path, so it can "
        f"be the wrong one. {CHOOSE_SCHEMA}."
    )


def validate_against_schema_documents(
    data: Any, schema_path: Path, document_index: int | None = None
) -> tuple[bool, str, list[dict[str, Any]] | None]:
    """Validate data against schema, including YAML multi-document content.

    Returns:
        Tuple of (is_valid, message, per_document_results).

    Raises:
        UnusableSchemaError: If the schema cannot check the data. A document that breaks
            the schema is reported first.
    """
    if not isinstance(data, MultiDocumentYaml):
        if document_index is not None and document_index != 0:
            return (
                False,
                f"Document index {document_index} out of range for single document",
                None,
            )
        is_valid, message = validate_against_schema(data, schema_path)
        return is_valid, message, None

    if document_index is None:
        documents_to_validate = list(enumerate(data))
    else:
        if document_index < 0:
            return False, "document_index must be >= 0", None
        if document_index >= len(data):
            return (
                False,
                f"Document index {document_index} out of range (found {len(data)} documents)",
                None,
            )
        documents_to_validate = [(document_index, data[document_index])]

    per_document_results: list[dict[str, Any]] = []
    all_valid = True
    problem = None
    for idx, document_data in documents_to_validate:
        try:
            is_valid, message = validate_against_schema(document_data, schema_path)
        except UnusableSchemaError as e:
            problem = e
            is_valid, message = False, str(e)
        else:
            all_valid = all_valid and is_valid
        per_document_results.append({
            "document_index": idx,
            "valid": is_valid,
            "message": message,
        })

    if all_valid and problem:
        problem.document_results = per_document_results
        raise problem
    if all_valid:
        return (
            True,
            "Schema validation passed for all checked documents",
            per_document_results,
        )

    failed_indexes = [
        str(result["document_index"])
        for result in per_document_results
        if not result["valid"]
    ]
    return (
        False,
        f"Schema validation failed for document(s): {', '.join(failed_indexes)}",
        per_document_results,
    )


def retrieve_linked_schema(uri: str) -> Resource:
    """Get a schema that another schema links to, from the cache if it is there."""
    if not uri.lower().startswith(("http://", "https://")):
        raise NoSuchResource(ref=uri)
    try:
        contents = schema_manager.fetch_schema(uri, linked=True)
    except UnusableSchemaError as e:
        raise NoSuchResource(ref=uri) from e
    return Resource.from_contents(contents, default_specification=DRAFT202012)


def load_schema(schema_path: Path) -> dict[str, Any]:
    """Load a JSON, YAML, or TOML schema file.

    Raises:
        TypeError: If the file does not hold a schema.
    """
    schema = execute_yq(
        ".",
        input_file=schema_path,
        input_format=detect_file_format(schema_path),
        output_format=FormatType.JSON,
    ).data
    if isinstance(schema, bool):
        # true accepts everything and false nothing. These objects mean the same.
        return {} if schema else {"not": {}}
    if not isinstance(schema, dict):
        raise TypeError(f"{schema_path} is not a schema (object or boolean)")
    return schema


def build_validator(schema: dict[str, Any]) -> Validator:
    """Build the validator for the schema's dialect, defaulting to Draft 2020-12.

    Raises:
        SchemaError: If the schema is not valid in its dialect.
    """
    validator_class = validator_for(schema, default=Draft202012Validator)
    validator_class.check_schema(schema)
    registry: Registry = Registry(retrieve=cache(retrieve_linked_schema))
    return validator_class(schema, registry=registry)


def describe_error(error: ValidationError) -> str:
    """Say what is wrong, without secrets and without the whole of a long value."""
    if error.validator in LISTS_ITEMS:
        return re.split(r": | \(", error.message, maxsplit=1)[0]
    if list(error.absolute_schema_path)[-2:-1] == ["propertyNames"]:
        # The value is a key, and the path leads to the object around it
        return error.message
    # Without a validator, the key of a value that the schema forbids is not known
    found = Found(error.instance, "", secret=error.validator is None)
    for key in error.absolute_path:
        found = found.child(key, error.instance)
    value = shown(found, MAX_VALUE_CHARS)
    exact = repr(error.instance)
    if len(exact) <= MAX_VALUE_CHARS and HIDDEN not in value:
        return error.message
    return error.message.replace(exact, value, 1)


def format_errors(errors: list[ValidationError]) -> str:
    """Describe validation errors with the path of each invalid value."""
    described = [
        f"{error.json_path}: {describe_error(error)}" for error in errors[:MAX_ERRORS]
    ]
    if len(errors) > MAX_ERRORS:
        described.append(f"and {len(errors) - MAX_ERRORS} more")
    return "; ".join(described)


def schema_problem(error: Exception, schema_path: Path) -> str:
    """Say why a schema could not check the data."""
    match error:
        case SchemaError():
            problem = f"Invalid schema: {error.message}"
        case UnknownType():
            problem = f"Invalid schema: unknown type {error.type!r}"
        case re.error():
            problem = f"Invalid schema: bad regex: {error}"
        case Unresolvable():
            problem = f"Cannot resolve schema reference: {error}"
        case RecursionError():
            problem = f"Schema references itself without end: {schema_path}"
        case YQError() | ToolError() | OSError():
            problem = f"Failed to load schema: {error}"
        case _:
            problem = f"Schema validation error: {error}"
    return problem


def add_forbidden_key(error: ValidationError, data: Any) -> None:
    """Complete the path of an error about a value that the schema forbids.

    For a schema of false, jsonschema often gives only the path of the container.
    """
    for key in error.absolute_path:
        data = data[key]
    if data is error.instance:
        error.validator = "false"
        return
    children = data.items() if isinstance(data, dict) else enumerate(data)
    keys = [key for key, value in children if value is error.instance]
    if len(keys) == 1:
        error.path.append(keys[0])
        error.validator = "false"


def find_errors(data: Any, schema_path: Path) -> list[ValidationError]:
    """Find everything in the data that breaks a JSON schema, sorted by path.

    Raises:
        UnusableSchemaError: If the schema cannot check all of the data, and the part
            that it did check has no errors.
        YQBinaryNotFoundError: If there is no yq to read the schema with.
    """
    errors: list[ValidationError] = []
    try:
        validator = build_validator(load_schema(schema_path))
        for error in validator.iter_errors(data):
            if error.validator is None:
                add_forbidden_key(error, data)
            insort(errors, error, key=lambda e: e.json_path)
    except YQBinaryNotFoundError:
        raise
    except SCHEMA_ERRORS as e:
        if not errors:
            raise UnusableSchemaError(schema_problem(e, schema_path)) from e
    return errors


def validate_against_schema(data: Any, schema_path: Path) -> tuple[bool, str]:
    """Validate data against JSON schema.

    Returns:
        Tuple of (is_valid, message). The message lists every error with its path.

    Raises:
        UnusableSchemaError: If the schema cannot check all of the data, and the part
            that it did check has no errors.
    """
    try:
        errors = find_errors(data, schema_path)
    except YQBinaryNotFoundError as e:
        return False, f"Failed to load schema: {e}"
    if errors:
        return False, f"Schema validation failed: {format_errors(errors)}"
    return True, "Schema validation passed"


__all__ = [
    "find_errors",
    "format_errors",
    "guess_note",
    "parse_content_for_validation",
    "several_schemas_message",
    "unchecked_schema_message",
    "validate_against_schema",
    "validate_against_schema_documents",
]
