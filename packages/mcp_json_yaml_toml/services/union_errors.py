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
from itertools import chain
from typing import TYPE_CHECKING, Any, NamedTuple
from urllib.parse import unquote

from jsonschema.exceptions import ValidationError

if TYPE_CHECKING:
    from collections.abc import Iterable, Iterator, Sequence

    Path = tuple[str | int, ...]
    # The errors of each form, by its position in the schema
    Forms = dict[int, list[ValidationError]]

UNIONS = ("anyOf", "oneOf")
FIXED = ("const", "enum")
UNEXPECTED = ("additionalProperties", "unevaluatedProperties")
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
        needed: The missing keys that the error is about. One of them is enough.
    """

    error: ValidationError
    needed: tuple[str, ...] = ()
    given: tuple[Path, Any] | None = None
    guessed_for: Path | None = None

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
            message = f"closest match of the allowed forms: {message}"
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
) -> ValidationError:
    """Copy an error with another message, and maybe for another place."""
    return ValidationError(
        message,
        validator=error.validator,
        path=error.absolute_path if path is None else path,
        context=context,
        validator_value=error.validator_value,
        instance=error.instance,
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


def allowed_values(rule: Any) -> list[Any] | None:
    """Get the values that a schema lists, or None if it lists none."""
    if not isinstance(rule, dict):
        return None
    if "const" in rule:
        return [rule["const"]]
    return rule["enum"] if isinstance(rule.get("enum"), list) else None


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
        kinds = {kind(value) for value in allowed_values(error.schema) or ()}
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


def missing_keys(error: ValidationError) -> tuple[str, ...]:
    """Get the key that an error says is missing, if it says that."""
    if error.validator != "required" or not isinstance(error.validator_value, list):
        return ()
    keys = [key for key in error.validator_value if error.message.startswith(repr(key))]
    return tuple(keys[:1])


def by_place(cause: Cause) -> dict[Path, Cause]:
    """Split a cause into one for each key or value that is wrong for sure."""
    error = cause.error
    if cause.guessed_for is not None or len(cause.needed) > 1:
        return {}
    if cause.needed:
        return {(*cause.path, *cause.needed): cause}
    if error.validator in UNEXPECTED and isinstance(error.instance, dict):
        message = "Additional properties are not allowed ({!r} was unexpected)"
        keys = [key for key in error.instance if repr(key) in error.message]
        return {
            (*cause.path, key): replace(
                cause, error=restated(error, message.format(key))
            )
            for key in keys
        }
    return {cause.path: cause}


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
        values = [allowed_values(error.schema) or () for error in errors]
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
        root: The whole schema, which links lead into.
        fits: What was found out about how a schema fits a value, by their identities.
    """

    def __init__(self, root: Any) -> None:
        """Start with a schema."""
        self.root = root
        self.fits: dict[tuple[int, int], Fit] = {}

    def target(self, link: Any) -> Any:
        """Find the schema that a link leads to. None if it is not in this file."""
        if not isinstance(link, str) or not (link == "#" or link.startswith("#/")):
            return None
        found = self.root
        for part in unquote(link).split("/")[1:]:
            name = part.replace("~1", "/").replace("~0", "~")
            found = found.get(name) if isinstance(found, dict) else None
        return found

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
                yield part
                waiting += part.get("allOf", ())
                if "$ref" in part:
                    waiting.append(self.target(part["$ref"]))

    def is_elsewhere(self, form: Any) -> bool:
        """Tell whether a form has a part that is not in this file."""
        links = [part["$ref"] for part in self.parts(form) if "$ref" in part]
        return any(self.target(link) is None for link in links)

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
        for part in self.parts(rule):
            is_listed |= value in (allowed_values(part) or ())
            for options in (part[name] for name in UNIONS if name in part):
                failed = next(
                    (
                        e
                        for path, e in errors
                        if not path and e.validator_value is options
                    ),
                    None,
                )
                forms = errors_by_form(failed) if failed else {}
                best = max(
                    self.fit(option, value, with_paths(forms.get(index, ())))
                    for index, option in enumerate(options)
                )
                is_listed |= best.is_listed
                values += best.values
                keys += best.keys
            for key, item, inner in children(part, value):
                below = [(path[1:], e) for path, e in errors if path and path[0] == key]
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
            index: {
                e.path[0] for e in errors if e.validator in FIXED and len(e.path) == 1
            }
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
            value in (allowed_values(part) or ())
            for rule in rules
            for part in self.parts(rule)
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
        return [cause for error in errors for cause in self.explain(error)]

    def closest(
        self, error: ValidationError, forms: Forms, causes: dict[int, list[Cause]]
    ) -> list[Cause]:
        """Find what to correct for the form that describes most of the value."""
        fits = self.fits_of(error, forms)
        # Of two that describe the same, the one with fewer things to correct is closer
        ranks = {index: (fit, -len(causes[index])) for index, fit in fits.items()}
        closest = max(ranks.values())
        best = {index: causes[index] for index in forms if ranks[index] == closest}
        if len(best) == 1:
            [found] = best.values()
        else:
            found = shared(best, error) or [Cause(choice(error, best.values()))]
        path = tuple(error.absolute_path)
        return [replace(cause, guessed_for=path) for cause in found]

    def fits_of(self, error: ValidationError, forms: Forms) -> dict[int, Fit]:
        """Count what each form describes, or the same for all if that is not possible."""
        rules = error.validator_value
        if isinstance(rules, list) and not any(
            self.is_elsewhere(rules[i]) for i in forms
        ):
            # jsonschema skips the forms after one that fits, so they can be broken
            with suppress(AttributeError, LookupError, TypeError, re.error):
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
    """Find what every form complains about. That is wrong whichever form is meant."""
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
