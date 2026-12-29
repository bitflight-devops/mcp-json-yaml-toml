"""JSON Schema validation logic extracted from server.py.

Provides schema validation using jsonschema, in the dialect each schema declares.
Uses referencing.Registry for $ref resolution via httpx.
"""

from __future__ import annotations

import re
from bisect import insort
from typing import TYPE_CHECKING, Any

import httpx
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
from mcp_json_yaml_toml.schemas.models import (
    NO_SCHEMA,
    AmbiguousSchemaError,
    MismatchedSchemaError,
    UnusableSchemaError,
)

if TYPE_CHECKING:
    from pathlib import Path

    from jsonschema.protocols import Validator

    from mcp_json_yaml_toml.schemas import SchemaInfo

MAX_ERRORS = 20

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


def unchecked_schema_message(
    schema: SchemaInfo | None, problem: UnusableSchemaError
) -> str:
    """Say why a file was not checked, and how to give it a schema that works."""
    if isinstance(problem, AmbiguousSchemaError):
        return (
            f"{problem}. Find the right one in schema_candidates. Pass its url as "
            "schema_url in the next call, or save the choice for this file: call "
            'data_schema with action="associate", this file_path, and the url as '
            f'schema_url. If none is right, use "{NO_SCHEMA}" as schema_url'
        )
    if schema is None:
        return str(problem)
    if isinstance(problem, MismatchedSchemaError):
        return (
            "the file did not fit its schema before this change either, so the schema "
            f"may be the wrong one. {problem}{guessed_schema_note(schema)}"
        )
    return (
        f"The schema for this file could not be used ({schema.url}): "
        f"{str(problem).rstrip('.')}. "
        "To have the file checked, save a working schema in the project, or in a "
        "folder that several projects share. Then call data_schema with "
        'action="associate", this file_path, and the file:// URL of the schema as '
        "schema_url"
    )


def guessed_schema_note(schema: SchemaInfo | None) -> str:
    """Say how to replace a schema that was found by the file name alone.

    Returns:
        A sentence to put after a failed validation. Empty if the file, or somebody,
        named the schema.
    """
    if schema is None or not schema.is_guess():
        return ""
    return (
        f'. The schema is "{schema.name}" ({schema.url}), found by the file name. If '
        "this file belongs to another product, pass the URL of its schema as "
        f'schema_url, or "{NO_SCHEMA}" if it has no schema. To save that choice for '
        'this file, call data_schema with action="associate" and the same schema_url'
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


def retrieve_via_httpx(uri: str) -> Resource:
    """Retrieve schema from HTTP(S) URI using httpx."""
    try:
        response = httpx.get(uri, follow_redirects=True, timeout=10.0)
        response.raise_for_status()
        contents = response.json()
        return Resource.from_contents(contents, default_specification=DRAFT202012)
    except (httpx.HTTPError, httpx.TimeoutException, ValueError) as e:
        raise NoSuchResource(ref=uri) from e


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
    registry: Registry = Registry(retrieve=retrieve_via_httpx)
    return validator_class(schema, registry=registry)


def format_errors(errors: list[ValidationError]) -> str:
    """Describe validation errors with the path of each invalid value."""
    shown = [f"{error.json_path}: {error.message}" for error in errors[:MAX_ERRORS]]
    if len(errors) > MAX_ERRORS:
        shown.append(f"and {len(errors) - MAX_ERRORS} more")
    return "; ".join(shown)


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


def validate_against_schema(data: Any, schema_path: Path) -> tuple[bool, str]:
    """Validate data against JSON schema.

    Uses referencing.Registry to handle $ref resolution without deprecated auto-fetch.

    Returns:
        Tuple of (is_valid, message). The message lists every error with its path.

    Raises:
        UnusableSchemaError: If the schema cannot check all of the data, and the part
            that it did check has no errors.
    """
    errors: list[ValidationError] = []
    try:
        validator = build_validator(load_schema(schema_path))
        for error in validator.iter_errors(data):
            insort(errors, error, key=lambda e: e.json_path)
    except YQBinaryNotFoundError as e:
        return False, f"Failed to load schema: {e}"
    except SCHEMA_ERRORS as e:
        if not errors:
            raise UnusableSchemaError(schema_problem(e, schema_path)) from e
    if errors:
        return False, f"Schema validation failed: {format_errors(errors)}"
    return True, "Schema validation passed"


__all__ = [
    "parse_content_for_validation",
    "unchecked_schema_message",
    "validate_against_schema",
    "validate_against_schema_documents",
]
