"""A fast check that only says whether data surely fits a schema.

jsonschema-rs checks data many times faster than jsonschema, but the two differ in some
cases, and only jsonschema explains an error as this server shows it. So a "yes" from
here is one that jsonschema would give too. Everything else is for jsonschema to decide.
"""

from __future__ import annotations

import re
from functools import cache
from threading import local
from typing import TYPE_CHECKING, Any
from urllib.parse import unquote

import jsonschema_rs
from jsonschema.validators import (
    Draft3Validator,
    Draft4Validator,
    Draft6Validator,
    Draft7Validator,
    Draft201909Validator,
    Draft202012Validator,
    validator_for,
)

if TYPE_CHECKING:
    from collections.abc import Callable, Hashable, Iterator

    from jsonschema.protocols import Validator

    Dialect = type[Validator]
    FirstCheck = Callable[[Any], bool]

__all__ = ["find_first_check", "meets_metaschema"]

# A schema that passes one value on to more schemas in a row than this, or data that is
# nested deeper, can bring jsonschema to Python's recursion limit, which it reports as an
# error. In very deep data, jsonschema-rs would end the whole process.
MAX_STEPS = 9
MAX_LEVELS = 24

# Python and Rust read these differently, so jsonschema-rs calls jsonschema's rule
PYTHON_RULES = ("multipleOf", "pattern")

# Rules with a different result in at least one case of the official test suite
DIFFERENT_RULES = {
    "$dynamicRef",
    "$recursiveRef",
    "contentEncoding",
    "contentMediaType",
    "contentSchema",
    "unevaluatedItems",
    "unevaluatedProperties",
}
# A rule from another draft, which jsonschema-rs may know in this one
ALL_RULES = {
    *Draft3Validator.VALIDATORS,
    *Draft4Validator.VALIDATORS,
    *Draft6Validator.VALIDATORS,
    *Draft7Validator.VALIDATORS,
    *Draft201909Validator.VALIDATORS,
    *Draft202012Validator.VALIDATORS,
}
# Keys that change what the links and rules below them mean
SCOPES = ("$id", "$schema", "id")

# Rules that hold other schemas, for the same value or for a part of it
SAME_VALUE = {
    "allOf",
    "anyOf",
    "dependencies",
    "dependentSchemas",
    "else",
    "if",
    "not",
    "oneOf",
    "then",
}
PART_OF_VALUE = {
    "additionalItems",
    "additionalProperties",
    "contains",
    "items",
    "patternProperties",
    "prefixItems",
    "properties",
    "propertyNames",
}
BY_NAME = {"dependencies", "dependentSchemas", "patternProperties", "properties"}

# A pattern for keys that means the same in Python and in ECMAScript, for a key of
# printable ASCII characters. Each piece ends where Python ends it.
QUANTIFIER = r"(?:[*+?]|\{\d{1,3}(?:,\d{0,3})?\})\??(?![*+?{])"
CLASS_ITEM = r"(?:[^\]\[\\&~|-]|\\[dDwWsS\].\-/\\\[^$*+?(){}|]|-(?!-))"
REPEATABLE = (
    r"(?:[^\\\[\](){}*+?|^$]|\\[dDwWsSb.\-/\\\[\]^$*+?(){}|]"
    rf"|\[(?!\^\])\^?{CLASS_ITEM}+\]|\))"
)
NOT_REPEATABLE = r"(?:\((?:\?[:=!])?|[|^$])(?![*+?{])"
READ_ALIKE = re.compile(
    rf"(?:{REPEATABLE}(?:{QUANTIFIER})?|{NOT_REPEATABLE})+", re.ASCII
)
PRINTABLE_ASCII = "^[ -~]*$"


class DifferenceError(Exception):
    """jsonschema and jsonschema-rs may not agree about a schema or its data."""


class StoppedRule(local):
    """What stopped a Python rule in this thread, other than an error in the data.

    jsonschema-rs reads any exception as "does not fit", which is a "yes" below "not".
    """

    error: BaseException | None = None

    def forget(self) -> BaseException | None:
        """Get what stopped a rule since the last call."""
        error, self.error = self.error, None
        return error


STOPPED_RULE = StoppedRule()


def is_panic(error: BaseException) -> bool:
    """Tell whether code in Rust gave up. That error is no Exception, and has no import."""
    return type(error).__name__ == "PanicException"


def ask_rust(ask: Callable[..., Any], *args: Any, **options: Any) -> Any:
    """Call jsonschema-rs. If that goes wrong in any way, the answer is None."""
    try:
        return ask(*args, **options)
    except BaseException as e:
        if not isinstance(e, Exception) and not is_panic(e):
            raise
        return None


@cache
def plain_data(*, with_ascii_keys: bool) -> Any:
    """Build the check that data is JSON, not nested too deeply, with all numbers finite.

    jsonschema-rs raises an error for a value of any other type, but only if a rule looks
    at the value.
    """
    levels: dict[str, Any] = {
        "level-0": {"type": ["boolean", "null", "number", "string"]}
    }
    for level in range(1, MAX_LEVELS + 1):
        below = {"$ref": f"#/$defs/level-{level - 1}"}
        levels[f"level-{level}"] = {
            "type": ["array", "boolean", "null", "number", "object", "string"],
            "additionalProperties": below,
            "items": below,
        }
        if with_ascii_keys:
            levels[f"level-{level}"]["propertyNames"] = {"pattern": PRINTABLE_ASCII}
    schema = {"$ref": f"#/$defs/level-{MAX_LEVELS}", "$defs": levels}
    return jsonschema_rs.Draft202012Validator(schema, offline=True)


@cache
def metaschema_check(dialect: Dialect) -> Any:
    """Build the check that data is a schema, with the formats that Python knows.

    There is none for draft 3, which jsonschema-rs does not know.
    """
    formats = validator_for(dialect.META_SCHEMA, default=dialect).FORMAT_CHECKER
    return ask_rust(
        jsonschema_rs.validator_for,
        dialect.META_SCHEMA,
        formats={
            name: lambda value, name=name: formats.conforms(value, name)
            for name in ("regex", "uri", "uri-reference")
        },
        validate_formats=True,
        offline=True,
    )


def meets_metaschema(dialect: Dialect, schema: Any) -> bool:
    """Tell whether jsonschema surely accepts a schema as one of its dialect."""
    metaschema = metaschema_check(dialect)
    plain = plain_data(with_ascii_keys=False)
    return bool(
        metaschema
        and ask_rust(plain.is_valid, schema)
        and ask_rust(metaschema.is_valid, schema)
    )


def comparable(value: Any) -> Hashable:
    """Turn JSON data into a value that is the same for all data that is equal.

    It is also the same for 1 and true, which are not equal in JSON.
    """
    if isinstance(value, dict):
        return frozenset((key, comparable(item)) for key, item in value.items())
    if isinstance(value, list):
        return tuple(map(comparable, value))
    return value


class PythonRule:
    """A rule that jsonschema-rs calls. A subclass says what the rule is."""

    def __init__(self, schema: Any, value: Any, path: Any) -> None:
        """Take the schema that has the rule, and the value of the rule in it."""
        self.schema = schema
        self.value = value

    def find_error(self, data: Any) -> Exception | None:
        """Get the first error in the data."""
        raise NotImplementedError

    def validate(self, data: Any) -> None:
        """Raise the first error in the data."""
        try:
            error = self.find_error(data)
        except BaseException as e:
            STOPPED_RULE.error = e
            raise
        if error:
            raise error


class UniqueItems(PythonRule):
    """The rule "uniqueItems", for which jsonschema compares each item with each other."""

    def find_error(self, data: Any) -> None:
        """Leave a list to jsonschema if two of its items may be equal."""
        if (
            self.value
            and isinstance(data, list)
            and len(set(map(comparable, data))) < len(data)
        ):
            raise DifferenceError("uniqueItems")


@cache
def python_rules(dialect: Dialect) -> dict[str, type[PythonRule]]:
    """Make jsonschema's rules callable for jsonschema-rs."""
    validator = dialect({})

    def adapt(rule: Callable[..., Any]) -> type[PythonRule]:
        class RuleOfJsonschema(PythonRule):
            def find_error(self, data: Any) -> Exception | None:
                return next(
                    iter(rule(validator, self.value, data, self.schema) or ()), None
                )

        return RuleOfJsonschema

    adapted = {keyword: adapt(dialect.VALIDATORS[keyword]) for keyword in PYTHON_RULES}
    return {**adapted, "uniqueItems": UniqueItems}


class SchemaWalk:
    """A look at every part of a schema that data can meet.

    Attributes:
        has_key_patterns: Whether a rule finds keys by a pattern.
    """

    def __init__(self, dialect: Dialect, schema: dict[str, Any]) -> None:
        """Look at a schema.

        Raises:
            DifferenceError: If jsonschema and jsonschema-rs may not agree about it.
        """
        self.dialect = dialect
        self.root = schema
        # Also a rule that this server added, which jsonschema-rs would pass over
        self.different = DIFFERENT_RULES | (ALL_RULES ^ dialect.VALIDATORS.keys())
        self.has_key_patterns = False
        self.targets: dict[str, Any] = {}
        self.steps: dict[int, int] = {}
        self.waiting: list[Any] = [schema]
        while self.waiting:
            self.count_steps(self.waiting.pop(), 0)

    def count_steps(self, schema: Any, above: int) -> int:
        """Count the schemas that check the same value, one inside the other.

        Args:
            schema: The first of them.
            above: How many were counted before it. A link without end reaches the limit.
        """
        if isinstance(schema, bool):
            return 0
        if id(schema) not in self.steps:
            if above == MAX_STEPS:
                raise DifferenceError("too many steps")
            below = [
                self.count_steps(inner, above + 1) for inner in self.same_value(schema)
            ]
            self.steps[id(schema)] = 1 + max(below, default=0)
        if above + self.steps[id(schema)] > MAX_STEPS:
            raise DifferenceError("too many steps")
        return self.steps[id(schema)]

    def same_value(self, schema: dict[str, Any]) -> Iterator[Any]:
        """Look at the rules of a schema, and queue the schemas for parts of its value.

        Yields:
            Each schema that checks the same value.
        """
        for keyword, value in schema.items():
            if keyword in self.different:
                raise DifferenceError(keyword)
            if keyword in SCOPES and schema is not self.root and isinstance(value, str):
                raise DifferenceError(keyword)
            # jsonschema stops with an error here
            if keyword == "additionalItems" and isinstance(schema.get("items"), bool):
                raise DifferenceError(keyword)
            if keyword == "$ref":
                yield self.follow(value)
            elif keyword in SAME_VALUE:
                yield from held(keyword, value)
            elif keyword in PART_OF_VALUE:
                self.waiting += held(keyword, value)
            if keyword == "patternProperties":
                self.has_key_patterns = True
                if not all(map(read_alike, value)):
                    raise DifferenceError(keyword)

    def follow(self, link: str) -> Any:
        """Find the schema that a link leads to, if it is in the same file."""
        if link in self.targets:
            return self.targets[link]
        if link != "#" and not link.startswith("#/"):
            raise DifferenceError(link)
        found: Any = self.root
        for part in unquote(link).split("/")[1:]:
            name = part.replace("~1", "/").replace("~0", "~")
            found = found[int(name) if isinstance(found, list) else name]
            if isinstance(found, dict) and any(
                isinstance(found.get(key), str) for key in SCOPES
            ):
                raise DifferenceError(link)
        # A link can lead to a place where the metaschema of the file expects no schema
        if not isinstance(found, bool) and not meets_metaschema(self.dialect, found):
            raise DifferenceError(link)
        self.targets[link] = found
        return found


def read_alike(pattern: str) -> bool:
    """Tell whether Python and jsonschema-rs find the same keys with a pattern."""
    if not READ_ALIKE.fullmatch(pattern):
        return False
    try:
        re.compile(pattern)
    except (re.error, RecursionError):
        return False
    return True


def held(keyword: str, value: Any) -> list[Any]:
    """List the schemas that a rule holds."""
    if keyword in BY_NAME:
        # In "dependencies", a list has the names of keys
        return [item for item in value.values() if not isinstance(item, list)]
    return value if isinstance(value, list) else [value]


def find_first_check(dialect: Dialect, schema: dict[str, Any]) -> FirstCheck:
    """Get a function that tells whether data surely fits a schema.

    Args:
        dialect: The class of jsonschema that checks the schema.
        schema: A schema that is valid in its dialect.
    """
    metaschema = metaschema_check(dialect)
    if metaschema is None:
        return never_sure
    try:
        walk = SchemaWalk(dialect, schema)
    except (AttributeError, DifferenceError, LookupError, TypeError, ValueError):
        return never_sure
    validator = ask_rust(
        # The two read some values of these keys differently. jsonschema has chosen the
        # draft, and all links stay in the file.
        type(metaschema),
        {key: value for key, value in schema.items() if key not in SCOPES},
        keywords=python_rules(dialect),
        validate_formats=False,
        # This server loads linked schemas itself
        offline=True,
    )
    if validator is None:
        return never_sure
    plain = plain_data(with_ascii_keys=walk.has_key_patterns)

    def surely_fits(data: Any) -> bool:
        STOPPED_RULE.forget()
        fits = ask_rust(plain.is_valid, data) and ask_rust(validator.is_valid, data)
        stopped_by = STOPPED_RULE.forget()
        if stopped_by and not isinstance(stopped_by, Exception):
            raise stopped_by
        return bool(fits) and stopped_by is None

    return surely_fits


def never_sure(_data: Any) -> bool:
    """Leave all data to jsonschema."""
    return False
