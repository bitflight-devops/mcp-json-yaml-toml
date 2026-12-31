"""Say what is wrong with a value that fits none of the forms that a schema allows.

The errors of the closest form are reported as jsonschema words them. Which form is the
closest is found as yaml-language-server 2.0.0 does it, in the method
``genericComparison`` of its ``baseValidator``. That project has the MIT License,
Copyright (c) Red Hat, Inc. and Microsoft Corporation.
"""

from __future__ import annotations

import re
from collections import defaultdict
from contextlib import suppress
from functools import cache
from itertools import takewhile
from typing import TYPE_CHECKING, Any, NamedTuple

from jsonschema.exceptions import ValidationError
from referencing import Registry, Resource
from referencing.exceptions import Unresolvable
from referencing.jsonschema import DRAFT202012

from mcp_json_yaml_toml.services.exact_multiples import FORBIDDEN
from mcp_json_yaml_toml.uncertain_values import can_be_equal

if TYPE_CHECKING:
    from collections.abc import Iterable, Iterator

    from mcp_json_yaml_toml.uncertain_values import Path

    Forms = dict[int, list[ValidationError]]

UNIONS = ("anyOf", "oneOf")
FIXED = ("const", "enum")
UNEVALUATED = ("unevaluatedProperties", "unevaluatedItems")
# Links by scope. jsonschema names them in the path of a rule, but not "$ref"
LINKS = ("$dynamicRef", "$recursiveRef")
# Rules whose keys or items jsonschema counts as checked only if the value fits them
PARTS = {
    *UNIONS,
    "additionalProperties",
    "allOf",
    "contains",
    "dependentSchemas",
    "else",
    "then",
}
# A list of forms has room for at least MIN_FORMS, with their marks for a cut and "or"
MAX_CHOICE_CHARS = 240
MIN_FORMS = 3
MARK_CHARS = 12
MAX_FORM_VALUE_CHARS = 20


class Fit(NamedTuple):
    """How a schema fits a value. Of two forms, the one of higher rank is closer.

    Attributes:
        is_listed: Whether the value is one that the schema lists.
        good: The keys or items whose value fits and says something.
        described: The keys or items that the schema describes, also those it forbids.
        refused: The keys or items that the schema forbids with `false`.
    """

    is_listed: bool = False
    good: frozenset[Any] = frozenset()
    described: frozenset[Any] = frozenset()
    refused: frozenset[Any] = frozenset()

    @property
    def rank(self) -> tuple[bool, int, int]:
        """How close the schema is. A key that it forbids does not count."""
        good, described = self.good - self.refused, self.described - self.refused
        return self.is_listed, len(good), len(described)


class Cause(NamedTuple):
    """Something to correct.

    Attributes:
        error: What is wrong.
        guessed_from: How many forms the closest one was chosen from. 0 for a fact.
        options: What to correct for each form, if several are equally close.
    """

    error: ValidationError
    guessed_from: int = 0
    options: tuple[list[Cause], ...] = ()

    @property
    def said(self) -> tuple[Path, str]:
        """Where the error is and its message."""
        return tuple(self.error.absolute_path), self.error.message


def cut_middle(text: str, limit: int) -> str:
    """Cut the middle out of a long text."""
    half = limit // 2
    return text if len(text) <= limit else f"{text[:half]} [...] {text[-half:]}"


def short_message(error: ValidationError, value_chars: int) -> str:
    """Get the message of an error, with a long value cut."""
    value = repr(error.instance)
    return error.message.replace(value, cut_middle(value, value_chars))


def allowed_values(rule: Any) -> list[Any]:
    """Get the values that a schema lists."""
    if not isinstance(rule, dict):
        return []
    if "const" in rule:
        return [rule["const"]]
    return rule["enum"] if isinstance(rule.get("enum"), list) else []


def kind(value: Any) -> str:
    """Name the type of a value, with one name for all numbers."""
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return "number"
    return type(value).__name__


def errors_by_form(error: ValidationError) -> Forms:
    """Group the errors of a value by the form that they are from."""
    forms: defaultdict[int, list[ValidationError]] = defaultdict(list)
    for inner in error.context:
        forms[int(inner.schema_path[0])].append(inner)
    # A form that is `false` allows nothing, so there is nothing to correct for it
    return {
        index: errors
        for index, errors in forms.items()
        if not any(e.schema is False and len(e.schema_path) == 1 for e in errors)
    }


def refuses_type(error: ValidationError) -> bool:
    """Tell whether an error says that a form takes no value of this type at all."""
    if error.path:
        return False
    if error.validator in FIXED:
        kinds = {kind(value) for value in allowed_values(error.schema)}
        return kind(error.instance) not in kinds
    if error.validator in UNIONS and error.context:
        return not taking_type(errors_by_form(error))
    if error.validator is None:
        # The schema `false` can apply only under a condition, as in dependentSchemas
        rules = {rule for rule in error.schema_path if isinstance(rule, str)}
        return rules <= {*LINKS, "allOf"}
    return error.validator == "type"


def taking_type(forms: Forms) -> Forms:
    """Keep the forms that take a value of this type."""
    return {
        index: errors
        for index, errors in forms.items()
        if not any(map(refuses_type, errors))
    }


def about_type(forms: Forms) -> Forms:
    """Keep one error of each form that says which types or values it takes."""
    return {
        index: [max(filter(refuses_type, errors), key=lambda e: e.validator != "type")]
        for index, errors in forms.items()
    }


def rule_and_place(error: ValidationError) -> tuple[Path, Path]:
    """Get the path of the rule that an error is about, without links, and its place."""
    rules = (rule for rule in error.schema_path if rule not in LINKS)
    return tuple(rules), tuple(error.absolute_path)


def without_side_effects(errors: list[ValidationError]) -> list[ValidationError]:
    """Leave out values that jsonschema calls unexpected because of another error.

    A part of a schema that a value fails does not count as having checked its keys
    or items, so the correct ones are reported too.
    """
    if not any(error.validator in UNEVALUATED for error in errors):
        return errors
    found = [(error, *rule_and_place(error)) for error in errors]
    failed_parts = {
        (rules[:length], place[:depth])
        for _, rules, place in found
        for length, rule in enumerate(rules)
        if rule in PARTS
        for depth in range(len(place) + 1)
    }
    return [
        error
        for error, rules, place in found
        if error.validator not in UNEVALUATED or (rules[:-1], place) not in failed_parts
    ]


def tell(cause: Cause, start: int) -> str:
    """Say what is wrong in a part of a value, after the path to that part."""
    message = short_message(cause.error, MAX_FORM_VALUE_CHARS)
    if cause.options:
        message = f"({message})"
    path = list(cause.error.absolute_path)[start:]
    inside = ValidationError("", path=path).json_path.removeprefix("$")
    return f"{inside.removeprefix('.')}: {message}" if inside else message


def choice(options: list[list[Cause]]) -> ValidationError:
    """Say what to correct for each of several forms that are equally close.

    Returns:
        An error at the place that all of them are about, with their errors as context.
    """
    errors = [cause.error for causes in options for cause in causes]
    names = zip(*(each.absolute_path for each in errors), strict=False)
    path = [first for first, *_ in takewhile(lambda same: len({*same}) == 1, names)]
    told = (" and ".join(tell(cause, len(path)) for cause in one) for one in options)
    texts = list(dict.fromkeys(told))
    size = MAX_CHOICE_CHARS // min(len(texts), MIN_FORMS) - MARK_CHARS
    shown: list[str] = []
    for text in texts:
        shown.append(cut_middle(text, size))
        if len(", or ".join(shown)) > MAX_CHOICE_CHARS:
            shown[-1] = f"{len(texts) - len(shown) + 1} more"
            break
    result = ValidationError(", or ".join(shown), path=path)
    # ValidationError(context=errors) would change the paths of these errors
    result.context = errors
    return result


class UnionErrors:
    """Explains the errors of the values that fit none of their forms.

    Attributes:
        target: Finds the schema that a link leads to, or None if that is another file.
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
                yield part
                waiting += part.get("allOf", ())
                if "$ref" in part:
                    waiting.append(self.target(part["$ref"]))

    def fit(self, rule: Any, value: Any, errors: Iterable[tuple[Path, Any]]) -> Fit:
        """Count what a schema describes in a value.

        Args:
            rule: The schema.
            value: The value.
            errors: What breaks the schema there, each with its path from the value.
        """
        known = id(rule), id(value)
        if known not in self.fits:
            self.fits[known] = self.count(rule, value, errors)
        return self.fits[known]

    def count(self, rule: Any, value: Any, errors: Iterable[tuple[Path, Any]]) -> Fit:
        """Count for ``fit``."""
        is_listed = False
        inside: defaultdict[Any, list[tuple[Path, Any]]] = defaultdict(list)
        for path, error in errors:
            inside[path[0] if path else None].append((path[1:], error))
        refused = {
            key
            for key, found in inside.items()
            if any(not path and e.validator == FORBIDDEN for path, e in found)
        }
        good: set[Any] = set()
        described: set[Any] = set()
        for part in self.parts(rule):
            is_listed |= any(can_be_equal(value, one) for one in allowed_values(part))
            for forms in (part[name] for name in UNIONS if name in part):
                failed = (e for _, e in inside[None] if e.validator_value is forms)
                by_form = {i: es for e in failed for i, es in errors_by_form(e).items()}
                best = max(
                    (
                        self.fit(form, value, with_paths(by_form.get(index, ())))
                        for index, form in enumerate(forms)
                    ),
                    key=lambda fit: fit.rank,
                    default=Fit(),
                )
                is_listed |= best.is_listed
                good |= best.good
                described |= best.described
                refused |= best.refused
            for key, item, inner in children(part, value):
                found = self.fit(inner, item, inside[key])
                described.add(key)
                if found.is_listed or (found.described and not inside[key]):
                    good.add(key)
        # Most are empty, and all empty frozensets are one object
        return Fit(is_listed, *map(frozenset, (good, described, refused)))

    def explain(self, error: ValidationError) -> list[Cause]:
        """Find what to correct in a value, by the form that it is closest to."""
        forms = errors_by_form(error) if error.validator in UNIONS else {}
        if not forms:
            return [Cause(error)]
        close = self.closest(error, taking_type(forms) or about_type(forms))
        if len(forms) == 1:
            return close[0]
        number = len(forms)
        same = set.intersection(*({cause.said for cause in one} for one in close))
        found = [cause for cause in close[0] if cause.said in same]
        others = [[cause for cause in one if cause.said not in same] for one in close]
        if others[0]:
            options: list[list[Cause]] = []
            for causes in others:
                if len(causes) == 1 and causes[0].options:
                    options += causes[0].options
                    number += causes[0].guessed_from - 1
                else:
                    options.append(causes)
            found.append(Cause(choice(options), options=tuple(options)))
        return [
            cause._replace(guessed_from=cause.guessed_from or number) for cause in found
        ]

    def closest(self, error: ValidationError, forms: Forms) -> list[list[Cause]]:
        """Find what to correct for each form that describes most of the value.

        If several do, only those count that have the fewest things to correct.
        """
        fits = self.fits_of(error, forms)
        best = max(fit.rank for fit in fits.values())
        found = [
            self.explain_all(forms[index])
            for index in forms
            if fits[index].rank == best
        ]
        fewest = min(map(len, found))
        return [causes for causes in found if len(causes) == fewest]

    def explain_all(self, errors: list[ValidationError]) -> list[Cause]:
        """Find what to correct for each of several errors, each thing once."""
        found: dict[tuple[Path, str], Cause] = {}
        for error in without_side_effects(errors):
            for cause in self.explain(error):
                # A form can repeat an error that is a fact
                if cause.said not in found or not cause.guessed_from:
                    found[cause.said] = cause
        return list(found.values())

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

    A key that fits only "additionalProperties" does not count, because any key does.

    Yields:
        The key or position, what is there, and the schema for it.
    """
    if isinstance(value, dict):
        named = rule.get("properties", {})
        patterns = rule.get("patternProperties", {})
        for key, item in value.items():
            if key in named:
                yield key, item, named[key]
            for pattern, inner in patterns.items():
                if re.search(pattern, key):
                    yield key, item, inner
    elif isinstance(value, list) and isinstance(rule.get("items"), dict):
        for index, item in enumerate(value):
            yield index, item, rule["items"]


def with_paths(errors: Iterable[ValidationError]) -> Iterator[tuple[Path, Any]]:
    """Put its path in front of each error."""
    return ((tuple(error.path), error) for error in errors)
