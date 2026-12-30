"""JSON Schema validation logic extracted from server.py.

Provides schema validation using jsonschema, in the dialect each schema declares.
Uses referencing.Registry for $ref resolution, with the schema cache.
"""

from __future__ import annotations

import re
from bisect import insort
from collections import defaultdict
from dataclasses import dataclass
from functools import cache
from typing import TYPE_CHECKING, Any, Literal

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
from mcp_json_yaml_toml.schemas.loading import (
    extract_schema_url_from_content,
    turns_schema_off,
)
from mcp_json_yaml_toml.schemas.models import UnusableSchemaError

if TYPE_CHECKING:
    from pathlib import Path

    from jsonschema.protocols import Validator

    from mcp_json_yaml_toml.schemas import SchemaInfo

MAX_ERRORS = 20
MAX_ERROR_CHARS = 300
MAX_VALUE_CHARS = 100
UNEVALUATED = {"unevaluatedProperties", "unevaluatedItems"}
MAX_SCHEMAS = 20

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


def unchecked_schema_message(schema: SchemaInfo, problem: str) -> str:
    """Say why a file's schema was not used, and how to give the file another one."""
    return (
        f"The schema for this file could not be used ({schema.url}): "
        f"{problem.rstrip('.')}. "
        f"The file was not checked. {CHOOSE_SCHEMA}"
    )


CHOOSE_SCHEMA = (
    "To choose a schema, pass its URL as schema_url to data_schema with "
    'action="validate", or save it for this file with action="associate"'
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


def no_schema_message(path: Path, unavailable: dict[str, str]) -> str:
    """Say why a file has no schema.

    Args:
        path: The file.
        unavailable: Why each catalog that could not be loaded is missing, by its URL.
    """
    if turns_schema_off(extract_schema_url_from_content(path)):
        return (
            "The file turns its schema off with $schema=none, so its keys and values "
            "were not checked"
        )
    if not unavailable:
        return (
            "No schema matches this file's name, so its keys and values were not "
            'checked. Search the public schemas: data_schema with action="find" and the '
            f"tool or format as schema_name. {CHOOSE_SCHEMA}"
        )
    problems = "; ".join(f"{uri}: {why}" for uri, why in unavailable.items())
    return (
        "The file was not checked, and it can have a schema that was not found, because "
        f"a list of schemas could not be loaded ({problems}). {CHOOSE_SCHEMA}"
    )


def guess_note(schema: SchemaInfo) -> str:
    """Say that a schema is a guess and how to choose one. Empty if it was chosen."""
    if not schema.guessed:
        return ""
    return (
        f" This schema, {schema.name}, is only a guess from the file's path, so it can "
        f"be the wrong one. {CHOOSE_SCHEMA}."
    )


SchemaResult = Literal["valid", "invalid", "not checked"]


@dataclass
class SchemaCheck:
    """What the check of a file, or of one YAML document, against a schema found.

    Attributes:
        message: The errors, or why the schema could not check. Empty if valid.
        document_results: The result for each YAML document, if there are several.
        only_document: The one YAML document that was checked, if the others were not.
    """

    result: SchemaResult
    message: str = ""
    document_results: list[dict[str, Any]] | None = None
    only_document: int | None = None


def check_document(data: Any, schema_path: Path) -> SchemaCheck:
    """Check one document against a schema."""
    try:
        errors = find_errors(data, schema_path)
    except UnusableSchemaError as e:
        return SchemaCheck("not checked", str(e))
    if errors:
        return SchemaCheck("invalid", format_errors(errors))
    return SchemaCheck("valid")


def check_documents(
    data: MultiDocumentYaml, schema_paths: list[Path], document_index: int | None
) -> SchemaCheck:
    """Check each YAML document, or only one, against the schema at its position.

    One invalid document makes the result invalid. Otherwise one document that was not
    checked makes it not checked.
    """
    indexes = range(len(data)) if document_index is None else [document_index]
    results: list[dict[str, Any]] = []
    messages: dict[SchemaResult, list[str]] = defaultdict(list)
    for index in indexes:
        if index < len(schema_paths):
            check = check_document(data[index], schema_paths[index])
        else:
            check = SchemaCheck("not checked", "No schema path was given for it")
        messages[check.result].append(f"Document {index}: {check.message}")
        results.append({
            "document_index": index,
            "schema_check": check.result,
            "message": check.message,
        })
    for result in ("invalid", "not checked"):
        if found := messages[result]:
            shown = found[:MAX_ERRORS]
            if len(found) > MAX_ERRORS:
                shown.append(f"and {len(found) - MAX_ERRORS} more documents")
            return SchemaCheck(result, "; ".join(shown), results)
    return SchemaCheck("valid", document_results=results, only_document=document_index)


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

    Any other extension, such as ".jsonschema", is read as JSON.

    Raises:
        TypeError: If the file does not hold a schema.
    """
    try:
        schema_format = detect_file_format(schema_path)
    except ToolError:
        schema_format = FormatType.JSON
    schema = execute_yq(
        ".",
        input_file=schema_path,
        input_format=schema_format,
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
        TypeError: If it has no rule, as in JSON that is not a schema. Any data fits it.
    """
    validator_class = validator_for(schema, default=Draft202012Validator)
    validator_class.check_schema(schema)
    if schema.keys().isdisjoint(validator_class.VALIDATORS):
        raise TypeError("it is not a schema, or it has no rules to check a file with")
    registry: Registry = Registry(retrieve=cache(retrieve_linked_schema))
    return validator_class(schema, registry=registry)


def cut_middle(text: str, limit: int) -> str:
    """Cut the middle out of a long text."""
    half = limit // 2
    return text if len(text) <= limit else f"{text[:half]} [...] {text[-half:]}"


def causes(error: ValidationError) -> list[ValidationError]:
    """Find the errors in a value that fits none of its options.

    Only if a single option allows the type of the value, such as an object where an
    object or null is allowed. Among several, nothing says which one was meant, and
    the errors of another one would blame values that are right.
    """
    if error.validator not in {"anyOf", "oneOf"}:
        return [error]
    options: defaultdict[Any, list[ValidationError]] = defaultdict(list)
    for inner in error.context:
        # The error of an option that is `false` has no path
        if inner.schema_path:
            options[inner.schema_path[0]].append(inner)
    fitting = [
        errors
        for errors in options.values()
        if not any(e.validator in {"type", None} and not e.path for e in errors)
    ]
    if len(fitting) != 1:
        return [error]
    return [cause for inner in fitting[0] for cause in causes(inner)]


def without_side_effects(errors: list[ValidationError]) -> list[ValidationError]:
    """Leave out values that jsonschema calls unexpected because of another error.

    A part of a schema that a value fails does not count as having checked its keys
    or items, so the correct ones are reported too.
    """
    explained: set[tuple[Any, ...]] = set()
    for error in errors:
        path = tuple(error.absolute_path)
        explained.update(path[:length] for length in range(len(path)))
        if error.validator not in UNEVALUATED:
            explained.add(path)
    return [
        error
        for error in errors
        if error.validator not in UNEVALUATED
        or tuple(error.absolute_path) not in explained
    ]


def describe_error(error: ValidationError) -> str:
    """Say what is wrong with a value. Long values and lists of options are cut."""
    value = repr(error.instance)
    message = error.message.replace(value, cut_middle(value, MAX_VALUE_CHARS))
    return f"{error.json_path}: {cut_middle(message, MAX_ERROR_CHARS)}"


def format_errors(errors: list[ValidationError]) -> str:
    """Describe validation errors with the path of each invalid value."""
    found = without_side_effects([c for error in errors for c in causes(error)])
    shown = [describe_error(error) for error in found[:MAX_ERRORS]]
    if len(found) > MAX_ERRORS:
        shown.append(f"and {len(found) - MAX_ERRORS} more")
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


def read_schema(schema_path: Path) -> dict[str, Any]:
    """Load a schema file, and say why if that is not possible.

    Raises:
        UnusableSchemaError: If the file cannot be read or does not hold a schema.
        YQBinaryNotFoundError: If there is no yq to read the schema with.
    """
    try:
        return load_schema(schema_path)
    except YQBinaryNotFoundError:
        raise
    except SCHEMA_ERRORS as e:
        raise UnusableSchemaError(schema_problem(e, schema_path)) from e


def read_validator(schema_path: Path) -> Validator:
    """Load a schema file to check data with.

    Raises:
        UnusableSchemaError: If the file cannot be read or is not a valid schema.
        YQBinaryNotFoundError: If there is no yq to read the schema with.
    """
    schema = read_schema(schema_path)
    try:
        return build_validator(schema)
    except SCHEMA_ERRORS as e:
        raise UnusableSchemaError(schema_problem(e, schema_path)) from e


def find_errors(data: Any, schema_path: Path) -> list[ValidationError]:
    """Find everything in the data that breaks a schema file.

    Raises:
        UnusableSchemaError: As ``read_validator`` and ``find_errors_with``.
        YQBinaryNotFoundError: If there is no yq to read the schema with.
    """
    return find_errors_with(read_validator(schema_path), data, schema_path)


def find_errors_with(
    validator: Validator, data: Any, schema_path: Path
) -> list[ValidationError]:
    """Find everything in the data that breaks a JSON schema, sorted by path.

    Raises:
        UnusableSchemaError: If the schema cannot check all of the data, and the part
            that it did check has no errors.
    """
    errors: list[ValidationError] = []
    try:
        for error in validator.iter_errors(data):
            insort(errors, error, key=lambda e: e.json_path)
    except SCHEMA_ERRORS as e:
        if not errors:
            raise UnusableSchemaError(schema_problem(e, schema_path)) from e
    return errors


__all__ = [
    "SchemaCheck",
    "check_document",
    "check_documents",
    "find_errors",
    "find_errors_with",
    "format_errors",
    "guess_note",
    "no_schema_message",
    "parse_content_for_validation",
    "read_schema",
    "read_validator",
    "several_schemas_message",
    "unchecked_schema_message",
]
