"""JSON Schema rules for data with values that only the reading program understands.

A rule can find that data is wrong whatever such a value means, that it is right whatever
the value means, or that the result depends on it. jsonschema knows two of the three, so
``UndecidedError`` stands for the third one among its errors.
"""

from __future__ import annotations

from functools import partial
from itertools import combinations, starmap
from typing import TYPE_CHECKING, Any

from attrs import fields
from jsonschema.exceptions import ValidationError
from jsonschema.validators import extend, validator_for

from mcp_json_yaml_toml.uncertain_values import (
    TaggedValue,
    UncertainValue,
    UnquotedDate,
    can_be_equal,
    uncertain_in,
)

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable

    from jsonschema.protocols import Validator

    from mcp_json_yaml_toml.uncertain_values import Path

    # What jsonschema calls for a keyword: with the validator, the keyword's value, the
    # data, and the schema that holds the keyword
    Rule = Callable[[Any, Any, Any, Any], Iterable[ValidationError] | None]

# Rules that only pass the value on to other schemas, or that jsonschema does not check
OUTER_RULES = {
    "$dynamicRef",
    "$recursiveRef",
    "$ref",
    "allOf",
    "anyOf",
    "extends",
    "format",
    "if",
    "not",
    "oneOf",
}
BRANCHES = ("then", "else")
DATE_FORMATS = {"date", "date-time", "time"}
TEXT_WANTED = (
    "The schema asks for text there, so put quotes around it, unless the program needs "
    "a real date"
)
OTHER_FORMAT_WANTED = "The schema asks for another kind of date or time there"
MAX_NAMES = 10


class UndecidedError(ValidationError):
    """A result that depends on an uncertain value, which is not an error.

    ``instance`` is the value, ``path`` leads to it, and ``message`` is the advice, if
    there is any.
    """


class UncertainCheck:
    """One check of data that holds uncertain values.

    Attributes:
        undecided_values: The uncertain values that a rule could not decide, in the
            order the rules met them.
        accepted_dates: The dates that a rule took for their text, because a "format"
            next to the rule asks for a date. That holds only where the data fits if
            the date does, so a rule that turns a fit into a refusal looks here.
        uncertain_fits: Whether a rule that an uncertain value reaches counts as one
            that the data fits.
        undecided_if: Whether an "if" was undecided while ``uncertain_fits`` was set.
    """

    def __init__(self) -> None:
        """Start a check with no results."""
        self.undecided_values: list[UncertainValue] = []
        self.accepted_dates: list[UnquotedDate] = []
        self.uncertain_fits = False
        self.undecided_if = False
        self.classes: dict[Any, Any] = {}
        self.rules = {
            "anyOf": self.any_of,
            "const": self.const,
            "contains": self.contains,
            "disallow": self.whole,
            "enum": self.enum,
            "if": self.if_,
            "not": self.not_,
            "oneOf": self.one_of,
            "type": self.type_,
            "unevaluatedItems": self.unevaluated,
            "unevaluatedProperties": self.unevaluated,
            "uniqueItems": self.unique_items,
        }

    def adapt(self, validator: Validator) -> Validator:
        """Copy a validator, with rules that know uncertain values."""
        return self.build(type(validator), validator, {})

    def build(self, dialect: Any, validator: Any, changes: dict[str, Any]) -> Validator:
        """Copy a validator with changes and with the rules of a dialect."""
        kept = {
            field.alias: getattr(validator, field.name)
            for field in fields(type(validator))
            if field.init
        }
        return self.adapted_class(dialect)(**kept | changes)

    def adapted_class(self, dialect: Any) -> Any:
        """Get the validator class for a dialect, with rules that know uncertain values."""
        if dialect not in self.classes:
            rules = {
                keyword: partial(self.apply, keyword, rule)
                for keyword, rule in dialect.VALIDATORS.items()
            }
            adapted = extend(dialect, rules)

            def evolve(validator: Any, **changes: Any) -> Validator:
                # At a schema with "$schema", jsonschema's own takes a standard class
                schema = changes.get("schema", validator.schema)
                inner = validator_for(schema, default=dialect)
                return self.build(inner, validator, changes)

            decide = adapted.is_valid

            def is_valid(validator: Any, data: Any) -> bool:
                if self.uncertain_fits and any(uncertain_in(data)):
                    return self.fits_for_now(validator, data)
                return decide(validator, data)

            adapted.evolve = evolve
            adapted.is_valid = is_valid
            self.classes[dialect] = adapted
        return self.classes[dialect]

    def apply(
        self,
        keyword: str,
        rule: Rule,
        validator: Any,
        value: Any,
        data: Any,
        schema: Any,
    ) -> Iterable[ValidationError]:
        """Apply a rule of a schema to data."""
        if self.uncertain_fits and any(uncertain_in(data)):
            return ()
        if isinstance(data, TaggedValue) and keyword not in OUTER_RULES:
            return self.undecided(data)
        if keyword in self.rules:
            return self.rules[keyword](rule, validator, value, data, schema)
        if isinstance(data, UnquotedDate) and keyword == "format":
            other = value in DATE_FORMATS and value != data.format
            return self.undecided(data, OTHER_FORMAT_WANTED) if other else ()
        if isinstance(data, UnquotedDate) and keyword in {
            "pattern",
            "minLength",
            "maxLength",
        }:
            fits_as_text = not list(rule(validator, value, data.text, schema) or ())
            # Quotes would not help, because the text is what the rule just refused
            return () if fits_as_text else self.undecided(data)
        return rule(validator, value, data, schema) or ()

    def undecided(self, data: Any, advice: str = "") -> list[ValidationError]:
        """Say that a result depends on the uncertain values in data, if there are any."""
        return self.depends_on(list(uncertain_in(data)), advice)

    def depends_on(
        self, found: list[tuple[Path, UncertainValue]], advice: str = ""
    ) -> list[ValidationError]:
        """Say that a result depends on the values at these places in the data.

        The advice is about a date without quotes, so a tagged value never carries it.
        """
        self.undecided_values += [value for _, value in found]
        return [
            UndecidedError(
                advice if isinstance(value, UnquotedDate) else "",
                path=path,
                instance=value,
            )
            for path, value in found
        ]

    def check(
        self, validator: Any, data: Any, schema: Any, **paths: Any
    ) -> tuple[list[ValidationError], list[ValidationError]]:
        """Check data against a part of the schema.

        Returns:
            The errors, and what was undecided if there are none. The data fits if both
            are empty.
        """
        errors: list[ValidationError] = []
        undecided: list[ValidationError] = []
        for error in validator.descend(data, schema, **paths):
            (undecided if isinstance(error, UndecidedError) else errors).append(error)
        return errors, [] if errors else undecided

    def type_(
        self, rule: Rule, validator: Any, value: Any, data: Any, schema: Any
    ) -> Iterable[ValidationError]:
        """Apply "type", which holds the schemas of some types in Draft 3."""
        errors = list(rule(validator, value, data, schema) or ())
        types = [value] if isinstance(value, str) else value
        if errors and any(isinstance(option, dict) for option in types):
            return self.undecided(data) or errors
        if errors and isinstance(data, UnquotedDate) and "string" in types:
            if schema.get("format") in DATE_FORMATS:
                self.accepted_dates.append(data)
                return ()
            return self.undecided(data, TEXT_WANTED)
        return errors

    def enum(
        self, rule: Rule, validator: Any, values: Any, data: Any, schema: Any
    ) -> Iterable[ValidationError]:
        """Apply "enum". A value can be equal for one meaning and different for another."""
        errors = list(rule(validator, values, data, schema) or ())
        if errors and any(can_be_equal(data, value) for value in values):
            return self.undecided(data, text_advice(data, values))
        return errors

    def const(
        self, rule: Rule, validator: Any, value: Any, data: Any, schema: Any
    ) -> Iterable[ValidationError]:
        """Apply "const", in the way of "enum"."""
        errors = list(rule(validator, value, data, schema) or ())
        if errors and can_be_equal(data, value):
            return self.undecided(data, text_advice(data, [value]))
        return errors

    def unique_items(
        self, rule: Rule, validator: Any, value: Any, data: Any, schema: Any
    ) -> Iterable[ValidationError]:
        """Apply "uniqueItems". Items can be equal for one meaning only."""
        errors = list(rule(validator, value, data, schema) or ())
        if (
            not errors
            and value
            and isinstance(data, list)
            and any(uncertain_in(data))
            and any(starmap(can_be_equal, combinations(data, 2)))
        ):
            return self.undecided(data)
        return errors

    def any_of(
        self, _rule: Rule, validator: Any, options: Any, data: Any, _schema: Any
    ) -> Iterable[ValidationError]:
        """Apply "anyOf". An option with an error does not matter, whatever else it has."""
        context: list[ValidationError] = []
        undecided: list[ValidationError] = []
        for index, option in enumerate(options):
            errors, depends = self.check(validator, data, option, schema_path=index)
            if not errors and not depends:
                return ()
            context += errors
            undecided += depends
        return undecided or [no_option_fits(data, context)]

    def one_of(
        self, rule: Rule, validator: Any, options: Any, data: Any, schema: Any
    ) -> Iterable[ValidationError]:
        """Apply "oneOf". Two options that fit are an error whatever the others do.

        An option that only a date taken for its text lets fit is no second option,
        because the date can mean something that the option refuses.
        """
        context: list[ValidationError] = []
        undecided: list[ValidationError] = []
        accepted: list[UnquotedDate] = []
        fitting = 0
        sure = 0
        for index, option in enumerate(options):
            mark = len(self.accepted_dates)
            errors, depends = self.check(validator, data, option, schema_path=index)
            context += errors
            undecided += depends
            if errors or depends:
                continue
            fitting += 1
            taken = self.accepted_dates[mark:]
            sure += not taken
            accepted += taken
        if fitting > 1:
            if sure > 1:
                return rule(validator, options, data, schema) or ()
            return self.depends_on(places_of(data, accepted))
        if undecided or fitting:
            return undecided
        return [no_option_fits(data, context)]

    def not_(
        self, rule: Rule, validator: Any, value: Any, data: Any, schema: Any
    ) -> Iterable[ValidationError]:
        """Apply "not". A date that fits only as text leaves the result open."""
        mark = len(self.accepted_dates)
        errors, undecided = self.check(validator, data, value)
        if errors:
            return ()
        accepted = self.accepted_dates[mark:]
        if accepted and not undecided:
            undecided = self.depends_on(places_of(data, accepted))
        return undecided or rule(validator, value, data, schema) or ()

    def if_(
        self, _rule: Rule, validator: Any, value: Any, data: Any, schema: Any
    ) -> Iterable[ValidationError]:
        """Apply "if". When it is undecided, the result holds if both branches give it."""
        mark = len(self.accepted_dates)
        errors, undecided = self.check(validator, data, value)
        accepted = [] if errors else self.accepted_dates[mark:]
        if accepted and not undecided:
            undecided = self.depends_on(places_of(data, accepted))
        if not undecided:
            branch = "else" if errors else "then"
            if branch not in schema:
                return ()
            return validator.descend(data, schema[branch], schema_path=branch)
        checked = [
            self.check(validator, data, schema[branch], schema_path=branch)
            for branch in BRANCHES
            if branch in schema
        ]
        refused = [errors for errors, _ in checked if errors]
        if len(refused) == len(BRANCHES):
            return [no_option_fits(data, [*refused[0], *refused[1]])]
        return (
            undecided if any(errors or depends for errors, depends in checked) else ()
        )

    def contains(
        self, rule: Rule, validator: Any, value: Any, data: Any, schema: Any
    ) -> Iterable[ValidationError]:
        """Apply "contains" for the fewest and for the most items that can match.

        A date taken for its text is a match for the minimum, and no sure one for the
        maximum.
        """
        if not isinstance(data, list):
            return ()
        undecided: list[ValidationError] = []
        accepted: list[UnquotedDate] = []
        fewest: list[bool] = []
        likely: list[bool] = []
        most: list[bool] = []
        for index, item in enumerate(data):
            mark = len(self.accepted_dates)
            errors, depends = self.check(validator, item, value, path=index)
            undecided += depends
            taken = [] if errors else self.accepted_dates[mark:]
            accepted += taken
            most.append(not errors)
            likely.append(not errors and not depends)
            fewest.append(likely[-1] and not taken)
        if not undecided and not accepted:
            return rule(validator, value, data, schema) or ()
        no_maximum = {k: v for k, v in schema.items() if k != "maxContains"}

        def count(matches: list[bool], rules: Any) -> list[ValidationError]:
            return list(rule(validator, {"const": True}, matches, rules) or ())

        if too_few := count(most, no_maximum):
            return too_few
        too_many = count(fewest, schema)
        if too_many and not count(fewest, no_maximum):
            return too_many
        if count(likely, schema) or count(most, schema):
            return [*undecided, *self.depends_on(places_of(data, accepted))]
        return ()

    def whole(
        self, rule: Rule, validator: Any, value: Any, data: Any, schema: Any
    ) -> Iterable[ValidationError]:
        """Apply a rule that asks jsonschema which parts of the schema fit the data.

        jsonschema takes an undecided part for one that does not fit. Only the values
        that the rule could not decide are named, not every uncertain value beside them.
        """
        mark = len(self.undecided_values)
        accepted_mark = len(self.accepted_dates)
        errors = list(rule(validator, value, data, schema) or ())
        blamed: list[UncertainValue] = self.undecided_values[mark:]
        if errors and not blamed:
            blamed = [*self.accepted_dates[accepted_mark:]]
        return self.depends_on(places_of(data, blamed)) or errors

    def fits_for_now(self, validator: Any, data: Any) -> bool:
        """Tell jsonschema whether data fits a schema, while uncertain values count as fitting.

        jsonschema asks this for an "if", and then looks at one branch only. So here a
        value counts for what it is, and an "if" that depends on it is remembered.
        """
        self.uncertain_fits = False
        mark = len(self.accepted_dates)
        try:
            errors = list(validator.iter_errors(data))
        finally:
            self.uncertain_fits = True
        fits = all(isinstance(error, UndecidedError) for error in errors)
        depends = bool(errors) or len(self.accepted_dates) > mark
        self.undecided_if |= depends and fits
        return fits

    def unevaluated(
        self, rule: Rule, validator: Any, value: Any, data: Any, schema: Any
    ) -> Iterable[ValidationError]:
        """Apply "unevaluatedProperties" or "unevaluatedItems".

        These rules blame the keys and items that the rest of the schema leaves
        unchecked, and jsonschema counts an undecided part of the schema as one that
        the data does not fit, so as checking nothing. Counting every uncertain value
        as fitting instead leaves the keys and items that stay unchecked whatever the
        values mean, unless a value decides which branch of an "if" checks them.
        """
        # A rule of the same kind can run inside this one, and must not end the count
        before = self.uncertain_fits, self.undecided_if
        self.uncertain_fits, self.undecided_if = True, False
        try:
            errors = list(rule(validator, value, data, schema) or ())
            certain = not self.undecided_if
        finally:
            self.uncertain_fits, self.undecided_if = before
        if errors and certain:
            return errors
        return self.whole(rule, validator, value, data, schema)


def places_of(data: Any, values: list[Any]) -> list[tuple[Path, UncertainValue]]:
    """Find where these values of the data are, leaving the other values out."""
    return [
        (path, value)
        for path, value in uncertain_in(data)
        if any(value is one for one in values)
    ]


def no_option_fits(data: Any, errors: list[ValidationError]) -> ValidationError:
    """Make the error that jsonschema makes, but without undecided results in it."""
    return ValidationError(
        f"{data!r} is not valid under any of the given schemas", context=errors
    )


def not_checked(one: str, several: str, times: int, names: list[str]) -> str:
    """Say how many values of a kind were not checked, and name them or their places."""
    shown = ", ".join(names[:MAX_NAMES])
    if len(names) > MAX_NAMES:
        shown += f", and {len(names) - MAX_NAMES} more"
    values = f"1 {one} was" if times == 1 else f"{times:,} {several} were"
    return f"{values} not checked ({shown})"


def text_advice(data: Any, values: Iterable[Any]) -> str:
    """Give the advice to put quotes around a date where one of the values is its text."""
    if isinstance(data, UnquotedDate) and any(data.text == value for value in values):
        return TEXT_WANTED
    return ""


def describe_undecided(undecided: list[UndecidedError], *, quoting_fits: bool) -> str:
    """Say which values were not checked and what to do. Empty if there are none.

    Args:
        undecided: What the rules could not decide.
        quoting_fits: Whether the schema fits the content once every date or time in
            it is written as text. The advice to put quotes around one holds only then.
    """
    tags: list[str] = []
    places: dict[str, list[str]] = {}
    for result in undecided:
        if isinstance(result.instance, TaggedValue):
            tags.append(result.instance.tag)
            continue
        advice = result.message
        if advice == TEXT_WANTED and not quoting_fits:
            advice = ""
        places.setdefault(advice, []).append(result.json_path)
    one, several = "date or time without quotes", "dates or times without quotes"
    notes = []
    for advice, paths in places.items():
        said = not_checked(one, several, len(paths), paths)
        notes.append(f"{said}. {advice}" if advice else said)
    if tags:
        names = sorted(set(tags))
        notes.append(
            not_checked("value with a tag", "values with tags", len(tags), names)
        )
    return ". ".join(notes)


__all__ = ["TEXT_WANTED", "UncertainCheck", "UndecidedError", "describe_undecided"]
