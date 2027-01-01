"""JSON Schema validation logic extracted from server.py.

Provides schema validation using jsonschema, in the dialect each schema declares, after a
first check by jsonschema-rs that is fast and only finds data that fits.
Uses referencing.Registry for $ref resolution, with the schema cache.
"""

from __future__ import annotations

import re
import time
from collections import Counter
from contextlib import contextmanager
from dataclasses import dataclass, field
from functools import cache, cached_property
from typing import TYPE_CHECKING, Any, Literal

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
from mcp_json_yaml_toml.formats.base import (
    MultiDocumentYaml,
    detect_file_format,
    parse_content_for_validation,
)
from mcp_json_yaml_toml.formats.json_lines import JsonLines, Record
from mcp_json_yaml_toml.runtime import schema_manager
from mcp_json_yaml_toml.schemas.catalog_files import (
    SIDE_FILE_SCHEMA,
    side_file_validator,
)
from mcp_json_yaml_toml.schemas.manager import name_problems
from mcp_json_yaml_toml.schemas.models import UnusableSchemaError
from mcp_json_yaml_toml.services.exact_multiples import LatestValidator
from mcp_json_yaml_toml.services.first_check import (
    find_first_check,
    is_panic,
    meets_metaschema,
)
from mcp_json_yaml_toml.services.uncertain_check import (
    TEXT_WANTED,
    UncertainCheck,
    UndecidedError,
    describe_undecided,
)
from mcp_json_yaml_toml.services.union_errors import (
    Cause,
    UnionErrors,
    cut_middle,
    short_message,
)
from mcp_json_yaml_toml.uncertain_values import UncertainValue, as_text, uncertain_in

if TYPE_CHECKING:
    from collections.abc import Callable, Generator, Iterable, Iterator
    from pathlib import Path

    from jsonschema.protocols import Validator

    from mcp_json_yaml_toml.schemas import SchemaInfo
    from mcp_json_yaml_toml.schemas.models import FoundSchemas, SearchNotes

MAX_ERRORS = 20
MAX_ERROR_CHARS = 300
MAX_VALUE_CHARS = 100
MAX_SCHEMAS = 20

MAX_DESCRIPTION_CHARS = 200
MAX_PLACES = 3
MAX_PLACE_CHARS = 300

# A few long lines of errors still leave room on a page of 10,000 characters
MAX_LINES = 8
MAX_LINE_CHARS = 1000
LIST_INDEX = re.compile(r"\[\d+\]")

CHECK_SECONDS = 40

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


def address_of(schema: SchemaInfo) -> str:
    """Get the address of a schema, and the place that names it for the file, if any."""
    named_by = f", named by {schema.named_by}" if schema.named_by else ""
    return f"{place_of(schema.url, schema.file)}{named_by}"


def place_of(url: str, file: str) -> str:
    """Get the address of a schema, and the file that has it, if one is known."""
    return f"{url}, in {file}" if file else url


def way_to_choose(path: Path) -> str:
    """Say how to get from a file to its schemas. The reply there has the steps."""
    return (
        "To list, view, search for, or assign a schema: data_schema "
        f'action="find", file_path="{path}"'
    )


def unchecked_schema_message(
    path: Path, schema: SchemaInfo, problem: str, note: str
) -> str:
    """Say why a file's schema was not used, and how to give the file another one.

    Args:
        path: The file.
        schema: The schema.
        problem: Why it was not used.
        note: What ``implied_note`` says about it.
    """
    why = (
        f"{problem.rstrip('.')}. The file is not checked until that is corrected, or "
        "until it has another schema."
    )
    if note:
        return (
            "The implied schema for this file could not be used or looked up: "
            f"{why}\n{note}"
        )
    return (
        f"A schema for this file could not be used or looked up: {schema.name} "
        f"({address_of(schema)}): {why}\n{way_to_choose(path)}"
    )


def several_schemas_message(path: Path, schemas: list[SchemaInfo]) -> str:
    """Say how to choose one of the schemas that fit a file equally, and list them."""
    shown = [
        f"{schema.name} ({address_of(schema)})" for schema in schemas[:MAX_SCHEMAS]
    ]
    if len(schemas) > MAX_SCHEMAS:
        shown.append(f"and {len(schemas) - MAX_SCHEMAS} more")
    listed = "; ".join(shown)
    # The list is at the end, because the check after an edit cuts a long text there
    return (
        f"{len(schemas)} schemas fit this file equally, so none was used.\n"
        f"{way_to_choose(path)}\nThey are: {listed}."
    )


def no_schema_message(path: Path, found: FoundSchemas) -> str:
    """Say why a file has no schema.

    Args:
        path: The file.
        found: What the search for its schema found.
    """
    stop = found.stop
    if stop and stop.source == "content":
        return f"{stop.why}, so its keys and values were not checked"
    if found.unavailable:
        why = f"The file was not checked, and {missed_schema(found.unavailable)}"
    elif stop:
        why = "No schema is assigned to this file, so its keys and values were not checked"
    else:
        why = "No schema matches this file's name, so its keys and values were not checked"
    stopped = f" {stop.why}." if stop else ""
    return f"{why}.{stopped}\n{way_to_choose(path)}"


def missed_schema(unavailable: dict[str, str]) -> str:
    """Say that a list of schemas is missing, as the end of a sentence about a file."""
    problems = "; ".join(name_problems(unavailable))
    return (
        "it can have a schema that was not found, because a list of schemas could not "
        f"be loaded ({problems})"
    )


def implied_note(
    path: Path, found: FoundSchemas, *, names_unavailable: bool = True
) -> str:
    """Say what links a file to its implied schema, and how to get to other schemas.

    Args:
        path: The file.
        found: What the search for its schema found. Without an implied schema, the note
            is empty.
        names_unavailable: Whether the note names the lists of schemas that could not be
            loaded. A reply can have them elsewhere.
    """
    if len(found.schemas) != 1 or not found.schemas[0].implied:
        return ""
    [schema] = found.schemas
    others = f"{'at least ' if found.unavailable else ''}{found.candidates - 1}"
    description = cut_middle(schema.description, MAX_DESCRIPTION_CHARS)
    start = f'"{description}", from' if description else "From"
    place = "the editor extension" if schema.source == "ide" else "the public list"
    lines = [
        (
            f"The file {path} associated schema {schema.name} is implied by the pattern "
            f"{schema.pattern}. There are {others} other possible schema it matches."
        ),
        f"{start} {place} {schema.named_by}: {place_of(schema.url, schema.file)}",
        way_to_choose(path),
    ]
    if found.unavailable and names_unavailable:
        lines.append(
            "A list of schemas could not be loaded, so the file can have another schema: "
            f"{list_places(name_problems(found.unavailable))}"
        )
    return "\n".join(lines)


SEARCH_NOTES = {
    "old_copies_used": "An old copy was used, because a refresh failed",
    "unknown_keys": "Keys that this server does not know have no effect",
    "catalogs_not_trusted": "Catalogs that are not trusted",
    "catalogs_not_read": "Places that could have the schema, and could not be read",
    "left_out": (
        "What assigns a schema to this file is not in its project, and the check leaves "
        "that out"
    ),
    "only_on_this_computer": (
        "What assigns this schema to the file is not in its project, and the commit check "
        "leaves that out"
    ),
    "copies_only_on_this_computer": (
        "Only this computer has the copy that gives a schema its content, and the commit "
        "check leaves that copy out"
    ),
    "copies_from_cache_dirs": (
        "A copy from MCP_SCHEMA_CACHE_DIRS gives a schema its content"
    ),
}


def search_note(notes: SearchNotes) -> str:
    """Say what a reader has to know about a search. Empty if there is nothing."""
    listed = {
        about: list_places([f"{place}: {text}" for place, text in places.items()])
        for about, places in notes.items()
    }
    return " ".join(f"{SEARCH_NOTES[about]}: {text}." for about, text in listed.items())


def unread_state(places: list[SchemaInfo]) -> str:
    """Say of a side file that it names catalogs or folders that could not be read."""
    listed = list_places([f"{place.url}: {place.problem}" for place in places])
    return (
        "names catalogs or folders that could not be read, and a file that needs one of "
        f"them is not checked: {listed.rstrip('.')}"
    )


def list_places(places: list[str]) -> str:
    """List the first places, each with what is said about it, and count the others."""
    listed = [cut_middle(place, MAX_PLACE_CHARS) for place in places[:MAX_PLACES]]
    if len(places) > MAX_PLACES:
        listed.append(f"and {len(places) - MAX_PLACES} more")
    return "; ".join(listed)


SchemaResult = Literal["valid", "invalid", "not checked"]


@dataclass
class SchemaCheck:
    """What the check of a file, or of one YAML document, against a schema found.

    Attributes:
        message: The errors, or why the schema could not check. Empty if valid.
        document_results: The result for each YAML document, if there are several.
        valid_part: What was checked, if it is valid and the rest was left out.
    """

    result: SchemaResult
    message: str = ""
    document_results: list[dict[str, Any]] | None = None
    valid_part: str = ""

    @property
    def whole_result(self) -> SchemaResult:
        """The result for all of the content.

        Content with parts that were left out is not valid, even if the rest is.
        """
        return "not checked" if self.valid_part else self.result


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


def check_document(data: Any, schema_path: Path) -> SchemaCheck:
    """Check one document against a schema."""
    try:
        validator = read_validator(schema_path)
        errors, undecided = find_problems(validator, data, schema_path)
    except UnusableSchemaError as e:
        return SchemaCheck("not checked", str(e))
    note = describe_undecided(
        undecided, quoting_fits=quoting_fits(validator, data, schema_path, undecided)
    )
    if errors:
        message = format_errors(errors, validator.schema)
        return SchemaCheck("invalid", f"{message}. {note}" if note else message)
    if note:
        rest = (
            "" if isinstance(data, UncertainValue) else "No other problem was found. "
        )
        return SchemaCheck("valid", valid_part=f"{rest}{note}.")
    return SchemaCheck("valid")


def quoting_fits(
    validator: SchemaValidator,
    data: Any,
    schema_path: Path,
    undecided: list[UndecidedError],
) -> bool:
    """Tell whether the schema fits the content once every date in it is written as text.

    Only then is putting quotes around a date or time the way to a checked file. A rule
    such as "not" or "oneOf" can make a date that fits the reason the file does not, so
    where the date is does not say it.
    """
    if not any(result.message == TEXT_WANTED for result in undecided):
        return False
    try:
        errors, _ = find_problems(validator, as_text(data), schema_path)
    except UnusableSchemaError:
        return False
    return not errors


def check_documents(
    data: MultiDocumentYaml, schema_paths: list[Path], document_index: int | None
) -> SchemaCheck:
    """Check each YAML document, or only one, against the schema at its position.

    One invalid document makes the result invalid. Otherwise one document that was not
    checked makes it not checked. The message names every document of both kinds, so
    that an invalid one does not hide a document that no schema checked.
    """
    indexes = range(len(data)) if document_index is None else [document_index]
    results: list[dict[str, Any]] = []
    checks: list[tuple[str, SchemaCheck]] = []
    for index in indexes:
        if index < len(schema_paths):
            check = check_document(data[index], schema_paths[index])
        else:
            check = SchemaCheck("not checked", "No schema path was given for it")
        message = check.message or check.valid_part
        checks.append((f"Document {index}: {message.rstrip('.')}", check))
        results.append({
            "document_index": index,
            "schema_check": check.whole_result,
            "message": message,
        })
    only = (
        "" if document_index is None else f"Only document {document_index} was checked"
    )
    reported = [
        text
        for result in ("invalid", "not checked")
        for text, check in checks
        if check.whole_result == result
    ]
    if not reported:
        valid_part = f"{only}, and it is valid." if only else ""
        return SchemaCheck("valid", document_results=results, valid_part=valid_part)
    shown = "; ".join(reported[:MAX_ERRORS])
    if len(reported) > MAX_ERRORS:
        shown += f"; and {len(reported) - MAX_ERRORS} more documents"
    if all(check.result == "valid" for _, check in checks):
        valid_part = f"{only}. {shown}." if only else f"{shown}."
        return SchemaCheck("valid", "", results, valid_part)
    worst = (
        "invalid"
        if any(check.result == "invalid" for _, check in checks)
        else "not checked"
    )
    return SchemaCheck(worst, shown, results)


def find_line_errors(
    records: list[Record], validator: SchemaValidator, schema_path: Path
) -> Iterator[tuple[int, list[ValidationError]]]:
    """Find what breaks a schema in each JSON line, one after the other.

    Yields:
        The number of a line and its errors, also if it has none.

    Raises:
        UnusableSchemaError: At the first line that the schema cannot check.
    """
    for record in records:
        yield record.line, find_errors_with(validator, record.value, schema_path)


@dataclass
class LineErrors:
    """What breaks the schema in the JSON lines that were checked.

    Attributes:
        schema: The schema.
        examples: The first line with each kind of errors, and its errors.
        times: How many lines have each kind.
    """

    schema: Any
    checked: int = 0
    examples: dict[Any, tuple[int, str]] = field(default_factory=dict)
    times: Counter[Any] = field(default_factory=Counter)

    def add(self, line: int, errors: list[ValidationError]) -> None:
        """Count a line that was checked."""
        self.checked += 1
        if not errors:
            return
        found = UnionErrors(self.schema).explain_all(errors)
        kind = tuple(kind_of(cause.error) for cause in found)
        self.times[kind] += 1
        if kind not in self.examples and len(self.examples) < MAX_LINES:
            text = cut_middle(describe_errors(found), MAX_LINE_CHARS)
            self.examples[kind] = line, text

    def __str__(self) -> str:
        """Show one line of each kind, so that a frequent error does not hide a rare one."""
        shown = []
        for kind, (line, text) in self.examples.items():
            alike = self.times[kind] - 1
            shown.append(
                f"Line {line}{f' and {alike:,} more like it' if alike else ''}: {text}"
            )
        if len(self.times) > len(self.examples):
            others = len(self.times) - len(self.examples)
            shown.append(f"and {others:,} other kinds of errors")
        return "; ".join(shown)


def check_lines(data: JsonLines, schema_path: Path, deadline: float) -> SchemaCheck:
    """Check each JSON line against the same schema.

    Args:
        data: The lines.
        schema_path: The schema.
        deadline: When ``time.monotonic`` reaches this, the check stops also before its
            own time is over.
    """
    stopped = ""
    deadline = min(deadline, time.monotonic() + CHECK_SECONDS)
    try:
        validator = read_validator(schema_path)
    except UnusableSchemaError as e:
        return SchemaCheck("not checked", str(e))
    found = LineErrors(validator.schema)
    try:
        for line, errors in find_line_errors(data.records, validator, schema_path):
            found.add(line, errors)
            if time.monotonic() > deadline and found.checked < len(data.records):
                stopped = "the time for the check was over"
                break
    except UnusableSchemaError as e:
        if not found.times:
            return SchemaCheck("not checked", str(e))
        stopped = str(e).rstrip(".")

    kind = " that are JSON" if data.bad_lines else ""
    lines = f"{len(data.records):,} lines{kind}"
    if stopped:
        lines = (
            f"the first {found.checked:,} lines{kind}, out of {len(data.records):,},"
        )
        stopped = f" The others were not checked: {stopped}."
    if found.times:
        message = f"{found.times.total():,} of {lines} do not fit the schema.{stopped}"
        return SchemaCheck("invalid", f"{message} {found}")
    if data.bad_lines or stopped:
        valid_part = f"Only {lines} were checked, and they are valid.{stopped}"
        return SchemaCheck("valid", valid_part=valid_part)
    return SchemaCheck("valid")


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


def kind_of(error: ValidationError) -> tuple[Any, ...]:
    """Describe an error without the value and the list positions that it is about."""
    path = LIST_INDEX.sub("[]", error.json_path)
    if error.context:
        return path, *map(kind_of, error.context)
    return path, error.message.replace(repr(error.instance), "", 1)


def format_errors(errors: list[ValidationError], schema: Any) -> str:
    """Describe validation errors with the path of each invalid value."""
    return describe_errors(UnionErrors(schema).explain_all(errors))


def describe_errors(found: list[Cause]) -> str:
    """Describe the first errors with the path of each invalid value."""
    shown = [describe_error(cause) for cause in found[:MAX_ERRORS]]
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
    return cut_middle(problem, MAX_LINE_CHARS)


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


def find_problems(
    validator: SchemaValidator, data: Any, schema_path: Path
) -> tuple[list[ValidationError], list[UndecidedError]]:
    """Find what breaks a JSON schema in the data, and what it cannot decide.

    Returns:
        The errors, sorted by path, and one result for each uncertain value on which it
        depends whether the data fits.

    Raises:
        UnusableSchemaError: If the schema cannot check all of the data, and the part
            that it did check has no errors.
    """
    errors, undecided, gap = find_problems_and_gap(validator, data, schema_path)
    if gap and not errors:
        raise gap
    return errors, undecided


def find_problems_and_gap(
    validator: SchemaValidator, data: Any, schema_path: Path
) -> tuple[list[ValidationError], list[UndecidedError], UnusableSchemaError | None]:
    """Find what ``find_problems`` does, and why the schema could not check all of it."""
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


def find_errors_with(
    validator: SchemaValidator, data: Any, schema_path: Path
) -> list[ValidationError]:
    """Find everything in the data that breaks a JSON schema, sorted by path.

    Raises:
        UnusableSchemaError: If the schema cannot check all of the data, and the part
            that it did check has no errors.
    """
    errors, _ = find_problems(validator, data, schema_path)
    return errors


__all__ = [
    "SEARCH_NOTES",
    "SchemaCheck",
    "address_of",
    "check_document",
    "check_documents",
    "check_lines",
    "find_errors_with",
    "find_line_errors",
    "find_problems_and_gap",
    "format_errors",
    "implied_note",
    "list_places",
    "missed_schema",
    "no_schema_message",
    "parse_content_for_validation",
    "place_of",
    "read_schema",
    "read_validator",
    "search_note",
    "several_schemas_message",
    "unchecked_schema_message",
    "unread_state",
]
