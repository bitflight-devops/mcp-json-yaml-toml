"""JSON Schema validation logic extracted from server.py.

Provides schema validation using jsonschema, in the dialect each schema declares, after a
first check by jsonschema-rs that is fast and only finds data that fits.
Uses referencing.Registry for $ref resolution, with the schema cache.
"""

from __future__ import annotations

import re
from contextlib import contextmanager
from dataclasses import dataclass
from functools import cache, cached_property
from typing import TYPE_CHECKING, Any

from jsonschema.exceptions import SchemaError, UnknownType, ValidationError
from jsonschema.validators import validator_for
from referencing import Registry, Resource
from referencing.exceptions import (
    NoSuchAnchor,
    NoSuchResource,
    PointerToNowhere,
    Unresolvable,
)
from referencing.jsonschema import DRAFT202012

from mcp_json_yaml_toml.backends.base import FormatType, YQBinaryNotFoundError, YQError
from mcp_json_yaml_toml.backends.yq import execute_yq
from mcp_json_yaml_toml.errors import InputError
from mcp_json_yaml_toml.formats.base import detect_file_format
from mcp_json_yaml_toml.runtime import schema_manager
from mcp_json_yaml_toml.schemas.catalog_files import (
    SIDE_FILE_SCHEMA,
    side_file_validator,
)
from mcp_json_yaml_toml.schemas.messages import cut_middle
from mcp_json_yaml_toml.schemas.models import UnusableSchemaError
from mcp_json_yaml_toml.services.exact_multiples import LatestValidator
from mcp_json_yaml_toml.services.first_check import (
    find_first_check,
    is_panic,
    meets_metaschema,
)
from mcp_json_yaml_toml.services.uncertain_check import UncertainCheck, UndecidedError
from mcp_json_yaml_toml.services.union_errors import Cause, short_message
from mcp_json_yaml_toml.uncertain_values import uncertain_in

if TYPE_CHECKING:
    from collections.abc import Callable, Generator, Iterable
    from pathlib import Path

    from jsonschema.protocols import Validator

MAX_ERRORS = 20
MAX_ERROR_CHARS = 300
MAX_VALUE_CHARS = 100

MAX_PROBLEM_CHARS = 1000


# What a schema that cannot check data raises. jsonschema does not check the schemas
# that a schema links to, so a mistake in one can raise nearly anything.
SCHEMA_ERRORS = (
    ArithmeticError,
    AttributeError,
    InputError,
    LookupError,
    OSError,
    RecursionError,
    SchemaError,
    TypeError,
    UnknownType,
    Unresolvable,
    ValueError,
    YQError,
    re.error,
)


@dataclass(frozen=True)
class SchemaValidator:
    """A valid schema, ready to check data.

    Attributes:
        explainer: Finds and explains everything in data that breaks the schema.
    """

    explainer: Validator

    @property
    def schema(self) -> Any:
        """The schema."""
        return self.explainer.schema

    @cached_property
    def surely_fits(self) -> Callable[[Any], bool]:
        """A fast check that says "yes" only if ``explainer`` finds nothing."""
        return find_first_check(type(self.explainer), self.schema)


def retrieve_linked_schema(uri: str) -> Resource:
    """Get a schema that another schema links to, from the cache if it is there."""
    if not uri.lower().startswith(("http://", "https://")):
        raise NoSuchResource(ref=uri)
    try:
        contents = schema_manager.fetch_schema(uri)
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
    except InputError:
        schema_format = FormatType.JSON
    schema = execute_yq(".", input_file=schema_path, input_format=schema_format).data
    if isinstance(schema, bool):
        # true accepts everything and false nothing. These objects mean the same.
        return {} if schema else {"not": {}}
    if not isinstance(schema, dict):
        raise TypeError(f"{schema_path} is not a schema (object or boolean)")
    return schema


def build_validator(schema: dict[str, Any]) -> SchemaValidator:
    """Build the validator for the schema's dialect, defaulting to Draft 2020-12.

    Raises:
        SchemaError: If the schema is not valid in its dialect.
        TypeError: If it has no rule, as in JSON that is not a schema. Any data fits it.
    """
    validator_class = validator_for(schema, default=LatestValidator)
    if not meets_metaschema(validator_class, schema):
        validator_class.check_schema(schema)
    if schema.keys().isdisjoint(validator_class.VALIDATORS):
        raise TypeError("it is not a schema, or it has no rules to check a file with")
    registry: Registry = Registry(retrieve=cache(retrieve_linked_schema))
    return SchemaValidator(validator_class(schema, registry=registry))


def by_position(path: Iterable[str | int]) -> list[tuple[int, str, int]]:
    """Order a path by where it is in the data, so that item 2 comes before item 10."""
    return [(1, part, 0) if isinstance(part, str) else (0, "", part) for part in path]


def describe_error(cause: Cause) -> str:
    """Say what is wrong with a value. Long values and lists of options are cut."""
    message = cut_middle(short_message(cause.error, MAX_VALUE_CHARS), MAX_ERROR_CHARS)
    if cause.guessed_from:
        message = f"closest match of {cause.guessed_from} allowed forms: {message}"
    return f"{cause.error.json_path}: {message}"


def schema_problem(error: Exception, schema_path: Path) -> str:
    """Say why a schema could not check the data."""
    match error:
        case SchemaError():
            problem = f"Invalid schema: {error.message}"
        case UnknownType():
            problem = f"Invalid schema: unknown type {error.type!r}"
        case re.error():
            problem = f"Invalid schema: bad regex: {error}"
        # The texts of these two errors hold all of the document that the link leads to
        case (
            PointerToNowhere(ref=missing)
            | NoSuchAnchor(anchor=missing)
            | Unresolvable(
                __cause__=PointerToNowhere(ref=missing) | NoSuchAnchor(anchor=missing)
            )
        ):
            problem = (
                f"Cannot resolve schema reference: {missing!r} does not exist "
                "in the schema that the link leads to"
            )
        case Unresolvable():
            problem = f"Cannot resolve schema reference: {error}"
        case RecursionError():
            problem = f"Schema references itself without end: {schema_path}"
        case YQError() | InputError() | OSError():
            problem = f"Failed to load schema: {error}"
        case _:
            problem = f"Schema validation error: {error}"
    return cut_middle(problem, MAX_PROBLEM_CHARS)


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


def read_validator(schema_path: Path) -> SchemaValidator:
    """Load a schema file to check data with.

    Raises:
        UnusableSchemaError: If the file cannot be read or is not a valid schema.
        YQBinaryNotFoundError: If there is no yq to read the schema with.
    """
    if schema_path == SIDE_FILE_SCHEMA:
        # The check of a side file has to find what its reader refuses
        return SchemaValidator(side_file_validator())
    schema = read_schema(schema_path)
    try:
        return build_validator(schema)
    except SCHEMA_ERRORS as e:
        raise UnusableSchemaError(schema_problem(e, schema_path)) from e


@contextmanager
def recursion_errors() -> Generator[None, None, None]:
    """Raise RecursionError also where the limit is reached inside rpds.

    jsonschema finds schemas with rpds, a library in Rust. If Python's limit is reached
    while rpds compares keys, it raises an error that would end the server.
    """
    try:
        yield
    except BaseException as e:
        if is_panic(e) and "RecursionError" in str(e):
            raise RecursionError from e
        raise


def find_problems_and_gap(
    validator: SchemaValidator, data: Any, schema_path: Path
) -> tuple[list[ValidationError], list[UndecidedError], UnusableSchemaError | None]:
    """Find what breaks a JSON schema in the data, and what it cannot decide.

    Returns:
        The errors, sorted by path, one result for each uncertain value on which it depends
        whether the data fits, and why the schema could not check all of the data, if so.
    """
    if validator.surely_fits(data):
        return [], [], None
    errors: list[ValidationError] = []
    undecided: dict[tuple[str | int, ...], UndecidedError] = {}
    gap = None
    explainer = validator.explainer
    if any(uncertain_in(data)):
        explainer = UncertainCheck().adapt(explainer)
    try:
        with recursion_errors():
            for error in explainer.iter_errors(data):
                if isinstance(error, UndecidedError):
                    undecided.setdefault(tuple(error.absolute_path), error)
                else:
                    errors.append(error)
    except SCHEMA_ERRORS as e:
        gap = UnusableSchemaError(schema_problem(e, schema_path))
        gap.__cause__ = e
    errors.sort(key=lambda error: by_position(error.absolute_path))
    return errors, [undecided[p] for p in sorted(undecided, key=by_position)], gap


__all__ = [
    "MAX_ERRORS",
    "SchemaValidator",
    "describe_error",
    "find_problems_and_gap",
    "read_validator",
]
