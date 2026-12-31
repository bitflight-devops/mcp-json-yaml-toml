"""The dialects of jsonschema, with two corrections.

jsonschema divides binary floats for multipleOf, and then 19.99 is not a multiple of 0.01.
It also does not say where the schema `false` stands, and which value it forbids.
"""

from __future__ import annotations

import math
import sys
from fractions import Fraction
from typing import TYPE_CHECKING, Any

from jsonschema.exceptions import ValidationError
from jsonschema.validators import (
    Draft3Validator,
    Draft4Validator,
    Draft6Validator,
    Draft7Validator,
    Draft201909Validator,
    Draft202012Validator,
    extend,
)

if TYPE_CHECKING:
    from collections.abc import Iterator

    from jsonschema.protocols import Validator


def is_multiple(number: float, step: float) -> bool:
    """Tell whether a number is a multiple of a step. Infinity and NaN never are."""
    if isinstance(number, float) and not math.isfinite(number):
        return False
    # The shortest decimal of a float is what a person wrote
    unit = Fraction(step if isinstance(step, int) else repr(step))
    exact = Fraction(number)
    nearest = round(exact / unit) * unit
    if isinstance(number, int):
        return nearest == exact
    # A float stands for every number that rounds to it, and one of them is in the file.
    # The nearest multiple of a number near the largest float can be beyond it.
    return abs(nearest) <= sys.float_info.max and Fraction(float(nearest)) == exact


def multiple_of(
    validator: Validator, step: float, value: Any, *_: object
) -> Iterator[ValidationError]:
    """Check one value, for jsonschema.

    Yields:
        The error, if the value is a number that breaks the rule.
    """
    if validator.is_type(value, "number") and not is_multiple(value, step):
        yield ValidationError(f"{value!r} is not a multiple of {step}")


# Stands for the rule in an error about a key or item that the schema `false` forbids
FORBIDDEN = "false"


def adapt(dialect: Any, keyword: str, version: str) -> Any:
    """Copy a dialect, with the exact rule and with the place of a forbidden value.

    The version makes jsonschema use the copy also for a schema that another one links to.
    """
    adapted = extend(dialect, {keyword: multiple_of}, version=version)

    def descend(
        validator: Any,
        instance: Any,
        schema: Any,
        path: Any = None,
        schema_path: Any = None,
        **others: Any,
    ) -> Iterator[ValidationError]:
        errors: Iterator[ValidationError] = dialect.descend(
            validator, instance, schema, path, schema_path, **others
        )
        if schema is not False:
            return errors
        # jsonschema leaves out both paths here
        error = next(errors)
        if path is not None:
            error.validator = FORBIDDEN
            error.path.appendleft(path)
        if schema_path is not None:
            error.schema_path.appendleft(schema_path)
        return iter([error])

    adapted.descend = descend
    return adapted


adapt(Draft3Validator, "divisibleBy", "draft3")
adapt(Draft4Validator, "multipleOf", "draft4")
adapt(Draft6Validator, "multipleOf", "draft6")
adapt(Draft7Validator, "multipleOf", "draft7")
adapt(Draft201909Validator, "multipleOf", "draft2019-09")
LatestValidator = adapt(Draft202012Validator, "multipleOf", "draft2020-12")
