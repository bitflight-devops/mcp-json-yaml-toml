"""YAML loading and serialization shared by the tools, done by yq.

yq reads and writes the YAML. Its JSON output would turn dates into strings and
``1.0`` into ``1``, so ``load_yaml_documents`` asks yq to mark those values.
"""

from __future__ import annotations

import datetime
import json
import math
import re
import secrets
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from mcp_json_yaml_toml.backends.base import FormatType, YQExecutionError
from mcp_json_yaml_toml.backends.yq_process import decode_json_values, run_yq

if TYPE_CHECKING:
    from collections.abc import Callable

_LOCAL_TIME_TAG = "!toml-local-time"

# yq's default lets a merge key replace a value the mapping sets itself.
_SPEC_MERGE = "--yaml-fix-merge-anchor-to-spec"

# YAML limits a key to 1024 characters unless it is marked with "?".
_MAX_SIMPLE_KEY_CHARS = 500

# Expanding aliases of aliases can fill the memory from a very small file.
_MIN_EXPANSION_LIMIT = 100_000
_MAX_EXPANSION_RATIO = 10

_TIMESTAMP = (
    r"([0-9]{4})-([0-9]{1,2})-([0-9]{1,2})"
    r"(?:(?:[Tt]|[ \t]+)([0-9]{1,2}):([0-9]{2}):([0-9]{2})(?:\.([0-9]*))?"
    r"(?:[ \t]*(?:(Z)|([-+])([0-9]{1,2})(?::?([0-9]{2}))?))?)?"
)
_TIMESTAMP_RE = re.compile(_TIMESTAMP)
_YQ_IS_DATE_TEXT = '(tag == "!!str" and (to_string | test("^{}$")))'.format(
    _TIMESTAMP.replace("\\", "\\\\")
)
_DATE_WITH_TIME_RE = re.compile(r"[0-9]{4}-[0-9]{1,2}-[0-9]{1,2}[Tt \t]+[0-9]")

# Characters that JSON allows in a string but YAML does not, or reads as a line break
_YAML_UNSAFE_RE = re.compile(r"[\x7f-\x9f\u2028\u2029\ufeff\ufffe\uffff]")


@dataclass(frozen=True)
class AnchorUse:
    """An anchor or an alias in a YAML document."""

    path: tuple[str, ...]
    name: str
    is_alias: bool
    is_key: bool


def _invalid_yaml(problem: str) -> YQExecutionError:
    """Build the error for YAML that this module cannot load."""
    return YQExecutionError(f"Invalid YAML: {problem}", stderr=problem, returncode=1)


def _is_blank(text: str) -> bool:
    """Check whether YAML text has no document, which yq reads as one null."""
    lines = text.removeprefix("\ufeff").splitlines()
    return all(not line.strip() or line.lstrip().startswith("#") for line in lines)


def _query_json(
    text: str, expression: str, decoder: json.JSONDecoder | None = None
) -> list[Any]:
    """Return each result of an expression on YAML text.

    Raises:
        YQExecutionError: If the text is not valid YAML or yq fails.
    """
    result = run_yq(
        expression,
        input_data=text,
        input_file=None,
        input_format=FormatType.YAML,
        output_format=FormatType.JSON,
        options=("-I0", _SPEC_MERGE),
    )
    return decode_json_values(result.stdout, decoder)


def query_first_document(text: str, expression: str) -> Any:
    """Return the first result of an expression on the first YAML document.

    Raises:
        YQExecutionError: If the text is not valid YAML or yq fails.
    """
    results = _query_json(text, f"select(documentIndex == 0) | ({expression})")
    return results[0] if results else None


def count_yaml_documents(text: str) -> int:
    """Count the documents in YAML text.

    Raises:
        YQExecutionError: If the text is not valid YAML.
    """
    return 0 if _is_blank(text) else len(_query_json(text, "documentIndex"))


def find_anchor_uses(text: str) -> list[list[AnchorUse]]:
    """List the anchors and aliases of each YAML document, in file order.

    Raises:
        YQExecutionError: If the text is not valid YAML.
    """
    if "&" not in text:
        return []
    documents = _query_json(
        text,
        '[... | select(anchor != "" or kind == "alias")'
        ' | [(path | map(to_string)), anchor, kind == "alias", alias, is_key]]',
    )
    return [
        [
            AnchorUse(tuple(path), alias if is_alias else anchor, is_alias, is_key)
            # yq writes an empty selection as one empty item
            for path, anchor, is_alias, alias, is_key in filter(None, document)
        ]
        for document in documents
    ]


def _check_aliases(uses: list[AnchorUse]) -> None:
    """Check that yq can expand every alias in a document.

    yq cuts off a value that contains itself, and runs out of memory on aliases
    that multiply.

    Raises:
        YQExecutionError: If a value contains itself, or the aliases stand for far
            more values than the file has.
    """
    expansions: list[int] = []
    latest: dict[str, int] = {}
    enclosing: list[int] = []
    total = 0
    for position, use in enumerate(uses):
        expansions.append(0)
        while enclosing and not _contains(uses[enclosing[-1]].path, use.path):
            enclosing.pop()
        if not use.is_alias:
            latest[use.name] = position
            if not use.is_key:
                enclosing.append(position)
            continue
        target = latest.get(use.name)
        if target is None:
            # yq lists only one of the values that have the same path
            raise _invalid_yaml("duplicate key")
        if target in enclosing:
            raise _invalid_yaml(
                f"The alias at '{'.'.join(use.path)}' refers to a value that "
                "contains it"
            )
        added = 1 + expansions[target]
        total += added
        for anchor in enclosing:
            expansions[anchor] += added
    if total > max(_MIN_EXPANSION_LIMIT, _MAX_EXPANSION_RATIO * len(uses)):
        raise _invalid_yaml(f"The aliases expand to too many values ({total})")


def _contains(path: tuple[str, ...], other: tuple[str, ...]) -> bool:
    """Check whether the value at one path holds the value at another."""
    return len(path) < len(other) and other[: len(path)] == path


def _marking_expression(text: str, marker: str) -> str:
    """Build the expression that marks the values JSON would change.

    A marked value becomes a mapping from the marker to the value's tag and text.
    """
    typed = [
        'tag == "!!float"',
        'tag == "!!timestamp"',
        # JSON output fails for some notations, such as 0b1, and above 63 bits
        '(tag == "!!int" and (to_string | test("^(0|-?[1-9][0-9]{0,17})$") | not))',
    ]
    if _DATE_WITH_TIME_RE.search(text):
        # yq takes dates with a time but no zone as text
        typed.append(f'(style == "" and {_YQ_IS_DATE_TEXT})')
    steps = ["explode(.)"]
    if "!" in text:
        custom = (
            '.. | select(kind == "scalar" and (tag | '
            'test("^!!(str|int|float|bool|null|timestamp)$") | not))'
        )
        plain = (
            f'{custom} | select(style == "tagged" and tag != "!!binary"'
            ' and to_string != "")'
        )
        local_time = f'{custom} | select(tag == "{_LOCAL_TIME_TAG}")'
        steps += [
            f'({local_time}) |= {{"{marker}": tag + " " + to_string}}',
            # Without its tag, a plain value has the type its text implies
            f'({plain}) |= {{"{marker}": (to_string | from_yaml | tag) + " " + to_string}}',
            f'({custom}) |= {{"{marker}": "!!str " + to_string}}',
        ]
    steps.append(
        f"(.. | select({' or '.join(typed)}))"
        f' |= {{"{marker}": (tag | sub("!!str", "!!timestamp")) + " " + to_string}}'
    )
    return " | ".join(steps)


def _parse_timestamp(text: str) -> datetime.date | str:
    """Return a date, with a time if the text has one. An impossible date is text."""
    match = _TIMESTAMP_RE.fullmatch(text)
    if match is None:
        return text
    year, month, day, hour, minute, second, fraction, utc, sign, *offset = (
        match.groups()
    )
    iso_text = f"{year}-{month:0>2}-{day:0>2}"
    if hour is not None:
        iso_text += f"T{hour:0>2}:{minute}:{second}.{(fraction or '')[:6]:0<6}"
    if utc or sign:
        iso_text += "Z" if utc else f"{sign}{offset[0]:0>2}:{offset[1] or '00'}"
    date_type = datetime.date if hour is None else datetime.datetime
    try:
        return date_type.fromisoformat(iso_text)
    except ValueError:
        return text


def _parse_integer(text: str) -> int:
    """Read an integer in any YAML notation. ``0123`` is decimal, as yq reads it."""
    digits = text.lstrip("+-")
    is_decimal = digits.replace("_", "").isdigit()
    return int(text, 10 if is_decimal else 0)


def _parse_float(text: str) -> int | float:
    """Read a float. yq also calls ``08`` and integers over 64 bits floats."""
    if re.fullmatch(r"[-+]?(0[0-9]+|[0-9]{19,})", text):
        return int(text)
    # Python has no dot in "inf" and "nan"
    return float(re.sub(r"\.(?=inf|nan)", "", text.lower()))


_PARSERS: dict[str, Callable[[str], Any]] = {
    "!!bool": lambda text: text.lower() == "true",
    "!!float": _parse_float,
    "!!int": _parse_integer,
    "!!null": lambda _text: None,
    "!!str": str,
    "!!timestamp": _parse_timestamp,
    _LOCAL_TIME_TAG: datetime.time.fromisoformat,
}


def _parse_marked(marked: str) -> Any:
    """Return the value for a tag and text that yq marked.

    Raises:
        ValueError: If the text does not fit its tag.
    """
    tag, _, text = marked.partition(" ")
    return _PARSERS[tag](text)


def load_yaml_documents(text: str, expression: str = ".") -> list[Any]:
    """Load every document in YAML text as plain Python data.

    A value with an unknown tag is read as if it had no tag. A key is the text in
    the file, because Python would treat the YAML keys ``1`` and ``true`` as equal.

    Args:
        text: The YAML text.
        expression: yq expression whose results to load in place of the documents.

    Raises:
        YQExecutionError: If the text is not valid YAML, or Python data cannot hold
            it: a duplicate key, a list or mapping as a key, or a value that
            contains itself.
    """
    if _is_blank(text):
        return []
    for uses in find_anchor_uses(text):
        _check_aliases(uses)
    if expression != ".":
        text = _evaluate_as_documents(text, expression)
    # Random, so that no key in the file can equal it
    marker = secrets.token_hex(8)
    return _load_strictly(text, _marking_expression(text, marker), marker)


def check_yaml_as_json(text: str) -> int:
    """Check that yq's JSON output for YAML text will hold all of its data.

    This is faster than loading the text, because dates and floats are not kept.

    Returns:
        The number of documents.

    Raises:
        YQExecutionError: For the same reasons as ``load_yaml_documents``.
    """
    if _is_blank(text):
        return 0
    for uses in find_anchor_uses(text):
        _check_aliases(uses)
    return len(_load_strictly(text, "explode(.)"))


def _load_strictly(text: str, expression: str, marker: str | None = None) -> list[Any]:
    """Load the results of an expression, and reject keys that JSON cannot hold.

    Raises:
        YQExecutionError: If yq fails, or a key is a duplicate, a list or a mapping.
    """
    has_empty_key = False

    def build_mapping(items: list[tuple[str, Any]]) -> Any:
        nonlocal has_empty_key
        if len(items) == 1 and items[0][0] == marker:
            return _parse_marked(items[0][1])
        mapping: dict[str, Any] = {}
        for key, value in items:
            if key in mapping:
                raise ValueError(f"duplicate key '{key}'")
            mapping[key] = value
        has_empty_key = has_empty_key or "" in mapping
        return mapping

    decoder = json.JSONDecoder(object_pairs_hook=build_mapping)
    try:
        documents = _query_json(text, expression, decoder)
    except ValueError as e:
        raise _invalid_yaml(str(e)) from e
    if has_empty_key:
        _reject_collection_keys(text)
    return documents


def _evaluate_as_documents(text: str, expression: str) -> str:
    """Return the results of an expression as the documents of one YAML text.

    Raises:
        YQExecutionError: If yq fails.
    """
    result = run_yq(
        f"({expression}) | explode(.)",
        input_data=text,
        input_file=None,
        input_format=FormatType.YAML,
        output_format=FormatType.YAML,
        options=("-0", "--unwrapScalar=false", _SPEC_MERGE),
    )
    return "\n".join(f"---\n{item}" for item in result.stdout.split("\0")[:-1])


def _reject_collection_keys(text: str) -> None:
    """Check that no key is a list or mapping, which yq writes to JSON as ``""``.

    Raises:
        YQExecutionError: If there is one.
    """
    for paths in _query_json(
        text,
        '[... | select(is_key and (kind == "seq" or kind == "map"))'
        " | (parent | path | map(to_string))]",
    ):
        if paths:
            raise _invalid_yaml(
                "Cannot use a list or mapping as a key "
                f"(at '{'.'.join(paths[0]) or '.'}')"
            )


def _quote(text: str) -> str:
    """Write text as a double-quoted YAML string."""
    return _YAML_UNSAFE_RE.sub(
        lambda match: f"\\u{ord(match[0]):04x}", json.dumps(text, ensure_ascii=False)
    )


def _write_key(key: str) -> str:
    """Write a mapping key, marked with "?" if it is long."""
    text = _quote(key)
    return f"? {text}" if len(text) > _MAX_SIMPLE_KEY_CHARS else text


def _write_float(value: float) -> str:
    """Write a float so that YAML reads it as one."""
    if math.isnan(value):
        return ".nan"
    if math.isinf(value):
        return ".inf" if value > 0 else "-.inf"
    return repr(float(value))


def _write_date(value: datetime.date | datetime.time, *, tag_times: bool) -> str:
    """Write a date in RFC 3339 form, which JSON and TOML also use."""
    text = value.isoformat()
    if isinstance(value, datetime.time):
        return f"{_LOCAL_TIME_TAG} {text}" if tag_times else _quote(text)
    return text.replace("+00:00", "Z")


def _write_scalar(value: Any, *, tag_times: bool) -> str:
    """Write a value that holds no other value.

    Raises:
        TypeError: If the value has a type YAML has no form for.
    """
    match value:
        case None | bool():
            return json.dumps(value)
        case str():
            return _quote(value)
        case int():
            return str(int(value))
        case float():
            return _write_float(value)
        case datetime.date() | datetime.time():
            return _write_date(value, tag_times=tag_times)
        case _:
            raise TypeError(f"Cannot write {type(value).__name__} as YAML")


def _write_flow(value: Any, *, tag_times: bool) -> str:
    """Write a value as YAML on one line.

    Raises:
        TypeError: If the value has a type YAML has no form for.
    """
    if isinstance(value, dict):
        items = [
            f"{_write_key(key)}: {_write_flow(item, tag_times=tag_times)}"
            for key, item in value.items()
        ]
        return "{" + ", ".join(items) + "}"
    if isinstance(value, list):
        items = [_write_flow(item, tag_times=tag_times) for item in value]
        return "[" + ", ".join(items) + "]"
    return _write_scalar(value, tag_times=tag_times)


def dump_yaml(data: Any, *, tag_times: bool = False) -> str:
    """Serialize data to YAML, keeping dates and floats typed.

    Args:
        data: Data to serialize.
        tag_times: Mark local times with a tag that ``load_yaml_documents`` reads
            back as times. YAML has no such type, so they are strings otherwise.

    Returns:
        The YAML text.

    Raises:
        TypeError: If the data has a type YAML has no form for.
        ValueError: If a string has half of a surrogate pair.
        YQExecutionError: If yq fails.
    """
    text = _write_flow(data, tag_times=tag_times)
    expression = '... style=""'
    if _DATE_WITH_TIME_RE.search(text):
        # yq would drop the quotes that keep some of these from being dates
        expression = f'(... | select({_YQ_IS_DATE_TEXT} | not)) style=""'
    return run_yq(
        expression,
        input_data=text,
        input_file=None,
        input_format=FormatType.YAML,
        output_format=FormatType.YAML,
    ).stdout


__all__ = [
    "AnchorUse",
    "check_yaml_as_json",
    "count_yaml_documents",
    "dump_yaml",
    "find_anchor_uses",
    "load_yaml_documents",
    "query_first_document",
]
