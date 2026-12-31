"""Say what is wrong with a value that fits none of the forms that a schema allows.

What every form that the data allows complains about is a fact. Where there is no fact,
the closest form is chosen as yaml-language-server 2.0.0 does it, in the methods
``genericComparison`` and ``mergeValidationMatches`` of its ``baseValidator``. That
project has the MIT License, Copyright (c) Red Hat, Inc. and Microsoft Corporation.
"""

from __future__ import annotations

import re
from collections import defaultdict
from contextlib import suppress
from dataclasses import dataclass, replace
from functools import cache
from itertools import chain
from typing import TYPE_CHECKING, Any, NamedTuple

from jsonschema.exceptions import ValidationError
from jsonschema.validators import Draft202012Validator, validator_for
from referencing import Registry, Resource
from referencing.exceptions import Unresolvable
from referencing.jsonschema import DRAFT202012

from mcp_json_yaml_toml.uncertain_values import can_be_equal

if TYPE_CHECKING:
    from collections.abc import Iterable, Iterator, Sequence

    Path = tuple[str | int, ...]
    Forms = dict[int, list[ValidationError]]

UNIONS = ("anyOf", "oneOf")
FIXED = ("const", "enum")
UNEXPECTED = ("additionalProperties", "unevaluatedProperties")
UNEVALUATED = ("unevaluatedProperties", "unevaluatedItems")
# Rules that hold schemas for the same value
PARTS = {*UNIONS, "$dynamicRef", "allOf", "dependentSchemas", "else", "then"}
MAX_FORMS = 3
MAX_CHOICE_CHARS = 240
MAX_FORM_VALUE_CHARS = 20


class Fit(NamedTuple):
    """How much of a value a schema describes. Of two forms, the greater one is closer.

    Attributes:
        is_listed: Whether the value is one that the schema lists.
        values: How many keys or items have a value that fits and says something.
        listed: How many keys or items have a value that the schema lists.
        keys: How many keys or items the schema describes.
    """

    is_listed: bool = False
    values: int = 0
    listed: int = 0
    keys: int = 0


@dataclass(frozen=True)
class Cause:
    """Something to correct.

    Attributes:
        error: What is wrong.
        given: The key whose constant decided which form is meant.
        guessed_for: Where the value is whose closest form this is about, if no rule
            proves that this form is meant.
        guessed_from: How many forms the closest one was chosen from.
        needed: The missing keys that the error is about. One of them is enough.
        unexpected: The unexpected key that the error is about, if it is about only one.
    """

    error: ValidationError
    needed: tuple[str, ...] = ()
    unexpected: tuple[str, ...] = ()
    given: tuple[Path, Any] | None = None
    guessed_for: Path | None = None
    guessed_from: int = 0

    @property
    def path(self) -> Path:
        """Where the wrong value is."""
        return tuple(self.error.absolute_path)

    def as_error(self) -> ValidationError:
        """Get the error, with what it depends on in its message."""
        message = self.error.message
        if self.guessed_for is not None:
            if len(self.needed) > 1:
                message = one_of(self.needed, MAX_FORMS)
            message = f"closest match of {self.guessed_from} allowed forms: {message}"
        if self.given:
            path, value = self.given
            message += f" (given {json_path(path)} = {value!r})"
        return restated(self.error, message, context=self.error.context)


def restated(
    error: ValidationError,
    message: str,
    path: Path | None = None,
    *,
    context: Sequence[ValidationError] = (),
    value: Any = None,
) -> ValidationError:
    """Copy an error with another message, and maybe for another place or value."""
    return ValidationError(
        message,
        validator=error.validator,
        path=error.absolute_path if path is None else path,
        context=context,
        validator_value=error.validator_value,
        instance=error.instance if value is None else value,
        schema=error.schema,
    )


def cut_middle(text: str, limit: int) -> str:
    """Cut the middle out of a long text."""
    half = limit // 2
    return text if len(text) <= limit else f"{text[:half]} [...] {text[-half:]}"


def short_message(error: ValidationError, value_chars: int) -> str:
    """Get the message of an error, with a long value cut."""
    value = repr(error.instance)
    return error.message.replace(value, cut_middle(value, value_chars))


def json_path(path: Path) -> str:
    """Write a path as errors do."""
    return ValidationError("", path=path).json_path


def allowed_values(rule: Any) -> list[Any]:
    """Get the values that a schema lists."""
    if not isinstance(rule, dict):
        return []
    if "const" in rule:
        return [rule["const"]]
    return rule["enum"] if isinstance(rule.get("enum"), list) else []


def is_listed_in(rule: Any, value: Any) -> bool:
    """Tell whether a schema lists a value, where true is not 1."""
    return any(can_be_equal(value, one) for one in allowed_values(rule))


def kind(value: Any) -> str:
    """Name the type of a value, with one name for all numbers."""
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return "number"
    return type(value).__name__


def errors_by_form(error: ValidationError) -> Forms:
    """Group the errors of a value by the form that they are from."""
    forms: defaultdict[int, list[ValidationError]] = defaultdict(list)
    for inner in error.context:
        # The error of a form that is `false` has no path
        if inner.schema_path:
            forms[int(inner.schema_path[0])].append(inner)
    return forms


def refuses_type(error: ValidationError) -> bool:
    """Tell whether an error says that a form takes no value of this type at all."""
    if error.path:
        return False
    if error.validator in FIXED:
        kinds = {kind(value) for value in allowed_values(error.schema)}
        return kind(error.instance) not in kinds
    if error.validator in UNIONS and error.context:
        return not taking_type(errors_by_form(error))
    return error.validator in {"type", None}


def taking_type(forms: Forms) -> Forms:
    """Keep the forms that take a value of this type."""
    return {
        index: errors
        for index, errors in forms.items()
        if not any(map(refuses_type, errors))
    }


def with_parents(paths: Iterable[Path]) -> set[Path]:
    """Get these paths and the paths of all that they are inside of."""
    return {path[:length] for path in paths for length in range(len(path) + 1)}


def without_side_effects(errors: list[ValidationError]) -> list[ValidationError]:
    """Leave out values that jsonschema calls unexpected because of another error.

    A part of a schema that a value fails does not count as having checked its keys
    or items, so the correct ones are reported too.
    """
    if not any(error.validator in UNEVALUATED for error in errors):
        return errors
    with_failed_part = {
        (tuple(error.schema_path)[:length], place)
        for error in errors
        for length, rule in enumerate(error.schema_path)
        if rule in PARTS
        for place in with_parents([tuple(error.absolute_path)])
    }
    return [
        error
        for error in errors
        if error.validator not in UNEVALUATED
        or (tuple(error.schema_path)[:-1], tuple(error.absolute_path))
        not in with_failed_part
    ]


def missing_keys(error: ValidationError) -> tuple[str, ...]:
    """Get the key that an error says is missing, if it says that."""
    if error.validator != "required" or not isinstance(error.validator_value, list):
        return ()
    keys = [key for key in error.validator_value if error.message.startswith(repr(key))]
    return tuple(keys[:1])


def unexpected_keys(error: ValidationError) -> list[str]:
    """Get the keys that an error calls unexpected, if it does that."""
    rule, value = error.schema, error.instance
    if error.validator not in UNEXPECTED or error.validator_value is not False:
        return []
    if not isinstance(rule, dict) or not isinstance(value, dict):
        return []
    described = {key for key, *_ in children(rule, value)}
    return [
        key
        for key in value
        if key not in described
        # Only the message says which keys the other parts of the schema describe
        and (error.validator not in UNEVALUATED or repr(key) in error.message)
    ]


def by_place(cause: Cause) -> dict[Path, Cause]:
    """Split a cause into one for each key or value that is wrong for sure."""
    error, value = cause.error, cause.error.instance
    if cause.guessed_for is not None or len(cause.needed) > 1:
        return {}
    keys = [] if cause.unexpected else unexpected_keys(error)
    if not keys or not isinstance(value, dict):
        return {(*cause.path, *cause.needed, *cause.unexpected): cause}
    message = "Additional properties are not allowed ({!r} was unexpected)"
    return {
        (*cause.path, key): replace(
            cause,
            error=restated(error, message.format(key), value=value[key]),
            unexpected=(key,),
        )
        for key in keys
    }


def distinct(values: Iterable[Any]) -> list[Any]:
    """Leave out repeated values, also of a type that a set cannot hold."""
    return list({repr(value): value for value in values}.values())


def merged(causes: list[Cause], path: Path) -> Cause:
    """Say in one cause what each form has against the same key or value."""
    # A form that allows the key says more than one that does not know it
    causes = [cause for cause in causes if cause.path == path] or causes
    errors = [cause.error for cause in causes]
    first = errors[0]
    messages = distinct(error.message for error in errors)
    message = f"fits no allowed form: {', or '.join(messages[:MAX_FORMS])}"
    if len(messages) == 1:
        message = first.message
    elif all(error.validator in FIXED for error in errors):
        values = [allowed_values(error.schema) for error in errors]
        allowed = distinct(value for listed in values for value in listed)
        message = f"{first.instance!r} is not one of {allowed!r}"
    elif all(error.validator == "type" for error in errors):
        types = [error.validator_value for error in errors]
        names = [held if isinstance(held, list) else [held] for held in types]
        named = ", ".join(map(repr, distinct(name for held in names for name in held)))
        message = f"{first.instance!r} is not of type {named}"
    given = next((cause.given for cause in causes if cause.given), None)
    return replace(causes[0], error=restated(first, message), given=given)


class UnionErrors:
    """Explains the errors of the values that fit none of their forms.

    Attributes:
        target: Finds the schema that a link leads to, or None if that is another file.
        only_links: Whether rules beside a link do not count, as in Draft 7 and older.
        fits: What was found out about how a schema fits a value, by their identities.
    """

    def __init__(self, root: Any) -> None:
        """Start with a schema."""
        resource = Resource.from_contents(root, default_specification=DRAFT202012)
        look_up = Registry().resolver_with_root(resource).lookup

        @cache
        def target(link: str) -> Any:
            with suppress(Unresolvable):
                return look_up(link).contents
            return None

        self.target = target
        rules = validator_for(root, default=Draft202012Validator).VALIDATORS
        self.only_links = "unevaluatedProperties" not in rules
        self.fits: dict[tuple[int, int], Fit] = {}

    def parts(self, rule: Any) -> Iterator[dict[str, Any]]:
        """Find the schemas that all apply to the same value.

        Yields:
            The schema itself, and each one that it links to or holds in "allOf".
        """
        waiting = [rule]
        seen = set()
        while waiting:
            part = waiting.pop()
            if isinstance(part, dict) and id(part) not in seen:
                seen.add(id(part))
                if self.only_links and "$ref" in part:
                    part = {"$ref": part["$ref"]}
                yield part
                waiting += part.get("allOf", ())
                if "$ref" in part:
                    waiting.append(self.target(part["$ref"]))

    def fit(self, rule: Any, value: Any, errors: list[tuple[Path, Any]]) -> Fit:
        """Count what a schema describes in a value.

        Args:
            rule: The schema.
            value: The value.
            errors: What breaks the schema there, each with its path from the value.
        """
        known = id(rule), id(value)
        if known not in self.fits:
            # A schema that leads back to itself for the same value adds nothing
            self.fits[known] = Fit()
            self.fits[known] = self.count(rule, value, errors)
        return self.fits[known]

    def count(self, rule: Any, value: Any, errors: list[tuple[Path, Any]]) -> Fit:
        """Count for ``fit``."""
        is_listed, values, listed, keys = Fit()
        here = [error for path, error in errors if not path]
        inside: defaultdict[Any, list[tuple[Path, Any]]] = defaultdict(list)
        for path, error in errors:
            if path:
                inside[path[0]].append((path[1:], error))
        for part in self.parts(rule):
            is_listed |= is_listed_in(part, value)
            for options in (part[name] for name in UNIONS if name in part):
                failed = next((e for e in here if e.validator_value is options), None)
                forms = errors_by_form(failed) if failed else {}
                fits = (
                    self.fit(option, value, with_paths(forms.get(index, ())))
                    for index, option in enumerate(options)
                )
                best = max(fits, default=Fit())
                is_listed |= best.is_listed
                values += best.values
                keys += best.keys
            for key, item, inner in children(part, value):
                below = inside.get(key, [])
                found = self.fit(inner, item, below)
                keys += 1
                listed += found.is_listed
                values += found.is_listed or bool(found.keys and not below)
        return Fit(is_listed, values, listed, keys)

    def with_constant(
        self, error: ValidationError, forms: Forms
    ) -> tuple[Forms, tuple[Path, Any] | None]:
        """Keep the forms that list the value of a key, if all others refuse it.

        Returns:
            The forms, and where the key is and its value if there is one.
        """
        value, options = error.instance, error.validator_value
        if not isinstance(value, dict) or not isinstance(options, list):
            return forms, None
        refused = {
            index: dict.fromkeys(
                e.path[0] for e in errors if e.validator in FIXED and len(e.path) == 1
            )
            for index, errors in forms.items()
        }
        left, given = forms, None
        for key in dict.fromkeys(key for keys in refused.values() for key in keys):
            some = {i: errors for i, errors in forms.items() if key not in refused[i]}
            if 0 < len(some) < len(left) and all(
                self.lists(options[index], key, value[key]) for index in some
            ):
                left, given = some, ((*error.absolute_path, key), value[key])
        return left, given

    def lists(self, form: Any, key: str | int, value: Any) -> bool:
        """Tell whether a form lists a value for a key."""
        rules = [
            part["properties"].get(key)
            for part in self.parts(form)
            if isinstance(part.get("properties"), dict)
        ]
        return any(
            is_listed_in(part, value) for rule in rules for part in self.parts(rule)
        )

    def explain(self, error: ValidationError) -> list[Cause]:
        """Find what to correct, as facts if that is possible."""
        forms = errors_by_form(error) if error.validator in UNIONS else {}
        if not forms:
            return [Cause(error, missing_keys(error))]
        left, given = self.with_constant(error, taking_type(forms) or forms)
        causes = {i: self.explain_all(errors) for i, errors in left.items()}
        if len(causes) == 1:
            [found] = causes.values()
        else:
            found = shared(causes, error) or self.closest(error, left, causes)
        return [replace(cause, given=cause.given or given) for cause in found]

    def explain_all(self, errors: list[ValidationError]) -> list[Cause]:
        """Find what to correct for each of several errors."""
        return [
            cause
            for error in without_side_effects(errors)
            for cause in self.explain(error)
        ]

    def closest(
        self, error: ValidationError, forms: Forms, causes: dict[int, list[Cause]]
    ) -> list[Cause]:
        """Find what to correct for the form that describes most of the value."""
        fits = self.fits_of(error, forms)
        ranks = {index: (fit, -len(causes[index])) for index, fit in fits.items()}
        closest = max(ranks.values())
        best = {index: causes[index] for index in forms if ranks[index] == closest}
        if len(best) == 1:
            [found] = best.values()
        else:
            found = shared(best, error) or [Cause(choice(error, best.values()))]
        path = tuple(error.absolute_path)
        return [
            replace(
                cause, guessed_for=path, guessed_from=cause.guessed_from or len(forms)
            )
            for cause in found
        ]

    def fits_of(self, error: ValidationError, forms: Forms) -> dict[int, Fit]:
        """Count what each form describes, or the same for all if that is not possible."""
        rules = error.validator_value
        if isinstance(rules, list) and not any(
            "$ref" in part and self.target(part["$ref"]) is None
            for index in forms
            for part in self.parts(rules[index])
        ):
            # jsonschema skips the forms after one that fits, so they can be broken
            with suppress(
                AttributeError, LookupError, RecursionError, TypeError, re.error
            ):
                return {
                    index: self.fit(rules[index], error.instance, with_paths(errors))
                    for index, errors in forms.items()
                }
        return dict.fromkeys(forms, Fit())


def children(rule: dict[str, Any], value: Any) -> Iterator[tuple[Any, Any, Any]]:
    """Find the keys or items of a value that a schema describes.

    Yields:
        The key or position, what is there, and the schema for it.
    """
    if isinstance(value, dict):
        named = rule.get("properties", {})
        patterns = rule.get("patternProperties", {})
        others = rule.get("additionalProperties")
        for key, item in value.items():
            found = [named[key]] if key in named else []
            found += [inner for p, inner in patterns.items() if re.search(p, key)]
            if not found and isinstance(others, dict):
                found = [others]
            for inner in found:
                yield key, item, inner
    elif isinstance(value, list):
        items = rule.get("items")
        first = rule.get("prefixItems", items if isinstance(items, list) else [])
        others = rule.get("additionalItems") if isinstance(items, list) else items
        for index, item in enumerate(value):
            inner = first[index] if index < len(first) else others
            if isinstance(inner, dict):
                yield index, item, inner


def with_paths(errors: Iterable[ValidationError]) -> list[tuple[Path, ValidationError]]:
    """Put its path in front of each error."""
    return [(tuple(error.path), error) for error in errors]


def shared(causes: dict[int, list[Cause]], error: ValidationError) -> list[Cause]:
    """Find what every form complains about."""
    places = [
        {path: part for cause in found for path, part in by_place(cause).items()}
        for found in causes.values()
    ]
    common = [path for path in places[0] if all(path in place for place in places)]
    whole = tuple(error.absolute_path)
    if len(common) > 1 and whole in common:
        common.remove(whole)
    if common:
        return [merged([place[path] for place in places], path) for path in common]
    alone = [found[0] for found in causes.values() if len(found) == 1]
    parents = {cause.path for cause in alone}
    if len(alone) < len(causes) or len(parents) > 1:
        return []
    if not all(cause.needed and cause.guessed_for is None for cause in alone):
        return []
    needed = tuple(distinct(key for cause in alone for key in cause.needed))
    return [Cause(restated(error, one_of(needed), *parents), needed)]


def one_of(keys: tuple[str, ...], limit: int | None = None) -> str:
    """Say that one of these keys is missing, and maybe name only the first ones."""
    more = f", or {len(keys) - limit} more" if limit and len(keys) > limit else ""
    return f"one of these keys is required: {', '.join(map(repr, keys[:limit]))}{more}"


def choice(error: ValidationError, options: Iterable[list[Cause]]) -> ValidationError:
    """Say what to correct for each of several forms that are equally close.

    Returns:
        An error with the errors of the forms in its context, by paths from the value.
    """
    start = len(error.absolute_path)
    forms = [
        [restated(c.error, c.error.message, c.path[start:]) for c in found]
        for found in options
    ]
    texts = distinct(" and ".join(map(tell, errors)) for errors in forms)
    shown = texts[:MAX_FORMS]
    room = MAX_CHOICE_CHARS // len(shown)
    message = ", or ".join(cut_middle(text, room) for text in shown)
    if len(texts) > MAX_FORMS:
        message += f", or {len(texts) - MAX_FORMS} more"
    return restated(error, message, context=list(chain.from_iterable(forms)))


def tell(error: ValidationError) -> str:
    """Say what is wrong in a part of a value, after the path to that part."""
    message = short_message(error, MAX_FORM_VALUE_CHARS)
    inside = error.json_path.removeprefix("$").removeprefix(".")
    return f"{inside}: {message}" if inside else message
