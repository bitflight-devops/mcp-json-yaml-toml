"""JSON Schema validation logic extracted from server.py.

Provides schema validation using jsonschema, in the dialect each schema declares.
Uses referencing.Registry for $ref resolution via httpx.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

import httpx
from jsonschema import Draft202012Validator
from jsonschema.exceptions import SchemaError, ValidationError
from jsonschema.validators import validator_for
from referencing import Registry, Resource
from referencing.exceptions import NoSuchResource, Unresolvable
from referencing.jsonschema import DRAFT202012

from mcp_json_yaml_toml.backends.base import FormatType, YQError
from mcp_json_yaml_toml.backends.yq import execute_yq
from mcp_json_yaml_toml.formats.base import (
    MultiDocumentYaml,
    _detect_file_format,
    _parse_content_for_validation,
)

if TYPE_CHECKING:
    from pathlib import Path

    from jsonschema.protocols import Validator

    from mcp_json_yaml_toml.schemas import SchemaInfo

MAX_ERRORS = 20


def unavailable_schema_message(schema: SchemaInfo) -> str:
    """Say that a file's schema is known but could not be loaded."""
    return f"The schema for this file could not be loaded ({schema.url})"


def _validate_against_schema_documents(
    data: Any, schema_path: Path, document_index: int | None = None
) -> tuple[bool, str, list[dict[str, Any]] | None]:
    """Validate data against schema, including YAML multi-document content.

    Args:
        data: Parsed data value or list of parsed YAML documents.
        schema_path: Path to schema file.
        document_index: Optional specific document index to validate.

    Returns:
        Tuple of (is_valid, message, per_document_results).
    """
    if not isinstance(data, MultiDocumentYaml):
        # For single-document content, index 0 refers to the only document.
        if document_index is not None and document_index != 0:
            return (
                False,
                f"Document index {document_index} out of range for single document",
                None,
            )
        is_valid, message = _validate_against_schema(data, schema_path)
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
    for idx, document_data in documents_to_validate:
        is_valid, message = _validate_against_schema(document_data, schema_path)
        per_document_results.append({
            "document_index": idx,
            "valid": is_valid,
            "message": message,
        })
        all_valid = all_valid and is_valid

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


def _retrieve_via_httpx(uri: str) -> Resource:
    """Retrieve schema from HTTP(S) URI using httpx."""
    try:
        response = httpx.get(uri, follow_redirects=True, timeout=10.0)
        response.raise_for_status()
        contents = response.json()
        return Resource.from_contents(contents, default_specification=DRAFT202012)
    except (httpx.HTTPError, httpx.TimeoutException, ValueError) as e:
        raise NoSuchResource(ref=uri) from e


def _load_schema(schema_path: Path) -> dict[str, Any]:
    """Load a JSON, YAML, or TOML schema file.

    Raises:
        TypeError: If the file does not hold a schema.
    """
    schema = execute_yq(
        ".",
        input_file=schema_path,
        input_format=_detect_file_format(schema_path),
        output_format=FormatType.JSON,
    ).data
    if isinstance(schema, bool):
        # true accepts everything and false nothing. These objects mean the same.
        return {} if schema else {"not": {}}
    if not isinstance(schema, dict):
        raise TypeError(f"{schema_path} is not a schema (object or boolean)")
    return schema


def _build_validator(schema: dict[str, Any]) -> Validator:
    """Build the validator for the schema's dialect, defaulting to Draft 2020-12.

    Raises:
        SchemaError: If the schema is not valid in its dialect.
    """
    validator_class = validator_for(schema, default=Draft202012Validator)
    validator_class.check_schema(schema)
    registry: Registry = Registry(retrieve=_retrieve_via_httpx)
    return validator_class(schema, registry=registry)


def _format_errors(errors: list[ValidationError]) -> str:
    """Describe validation errors with the path of each invalid value."""
    shown = [f"{error.json_path}: {error.message}" for error in errors[:MAX_ERRORS]]
    if len(errors) > MAX_ERRORS:
        shown.append(f"and {len(errors) - MAX_ERRORS} more")
    return "; ".join(shown)


def _validate_against_schema(data: Any, schema_path: Path) -> tuple[bool, str]:
    """Validate data against JSON schema.

    Uses referencing.Registry to handle $ref resolution without deprecated auto-fetch.

    Args:
        data: Data to validate (parsed from JSON/YAML)
        schema_path: Path to schema file

    Returns:
        Tuple of (is_valid, message). The message lists every error with its path.
    """
    problem = ""
    try:
        schema = _load_schema(schema_path)
        errors = sorted(
            _build_validator(schema).iter_errors(data), key=lambda e: e.json_path
        )
    except SchemaError as e:
        problem = f"Invalid schema: {e.message}"
    except Unresolvable as e:
        problem = f"Cannot resolve schema reference: {e}"
    except RecursionError:
        problem = f"Schema references itself without end: {schema_path}"
    except YQError as e:
        problem = f"Failed to load schema: {e}"
    except (OSError, TypeError, ValueError) as e:
        problem = f"Schema validation error: {e}"
    else:
        if errors:
            problem = f"Schema validation failed: {_format_errors(errors)}"
    return not problem, problem or "Schema validation passed"


__all__ = [
    "_parse_content_for_validation",
    "_validate_against_schema",
    "_validate_against_schema_documents",
    "unavailable_schema_message",
]
