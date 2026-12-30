"""The rule multipleOf for numbers as a person writes them.

jsonschema divides binary floats, and then 19.99 is not a multiple of 0.01.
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


# The version makes jsonschema use the rule also in a schema that another one links to
extend(Draft3Validator, {"divisibleBy": multiple_of}, version="draft3")
extend(Draft4Validator, {"multipleOf": multiple_of}, version="draft4")
extend(Draft6Validator, {"multipleOf": multiple_of}, version="draft6")
extend(Draft7Validator, {"multipleOf": multiple_of}, version="draft7")
extend(Draft201909Validator, {"multipleOf": multiple_of}, version="draft2019-09")
LatestValidator = extend(
    Draft202012Validator, {"multipleOf": multiple_of}, version="draft2020-12"
)
