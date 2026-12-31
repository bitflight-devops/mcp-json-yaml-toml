"""YAML loading and serialization shared by the tools, done by yq.

yq reads and writes the YAML. Its JSON output would turn dates into strings
and fail on ``.inf``, so ``load_yaml_documents`` asks yq to mark those values.
"""

from __future__ import annotations

import datetime
import json
import math
import re
import secrets
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any

from mcp_json_yaml_toml.backends.base import FormatType, YQExecutionError
from mcp_json_yaml_toml.backends.yq_process import run_yq
from mcp_json_yaml_toml.json_text import decode_json_values
from mcp_json_yaml_toml.uncertain_values import TaggedValue, UnquotedDate, WrittenFloat

if TYPE_CHECKING:
    from collections.abc import Callable

LOCAL_TIME_TAG = "!toml-local-time"

# The parts of an expression whose brackets do not count
TEXT_OR_COMMENT = re.compile(r'"(?:\\.|[^"\\])*"|#[^\n]*')

ONLY_COMMENTS = re.compile(r"(?:\s|#[^\n]*)*+")

# Turns the one-line text of write_flow into YAML as a person writes it. A string that
# needs its single quotes and a value that needs its tag keep them.
TIDY_STYLE = '(... | select(style != "single" and style != "tagged")) style=""'
QUOTED = 'select(style == "single")'
IS_PLAIN_TEXT = '(to_string | from_yaml | tag) == "!!str"'
# Before an expression, text such as "15" has no quotes, because they would stay if the
# expression made it a number. yq adds them if it is still text. Text that yq itself
# takes for text without quotes, such as "2024-01-01T10:00:00", keeps them.
PLAIN_STYLE = (
    f'{TIDY_STYLE} | (... | {QUOTED} | select({IS_PLAIN_TEXT} | not)) style=""'
)
HAS_SECONDS = re.compile(r"\d\d:\d\d:\d\d")
EXPLICIT_FLOAT_TAG = "!!explicit-float"
UNKNOWN_TAG = "!!unknown"

# In a test, yq reached its 30-second time limit before it wrote this many values
MAX_ALIASED_VALUES = 1_000_000

TIMESTAMP = (
    r"([0-9]{4})-([0-9]{1,2})-([0-9]{1,2})"
    r"(?:(?:[Tt]|[ \t]+)([0-9]{1,2}):([0-9]{2}):([0-9]{2})(?:\.([0-9]*))?"
    r"(?:[ \t]*(?:(Z)|([-+])([0-9]{1,2})(?::([0-9]{2}))?))?)?"
)
TIMESTAMP_RE = re.compile(TIMESTAMP)
DATE_WITH_TIME_RE = re.compile(r"[0-9]{4}-[0-9]{1,2}-[0-9]{1,2}[Tt \t]+[0-9]")
# Base 16, 8, or 2. yq reads such a number as text if it does not fit in 64 bits.
BASED_INTEGER = "[-+]?0(?:x_*[0-9a-fA-F][0-9a-fA-F_]*|o_*[0-7][0-7_]*|b_*[01][01_]*)"
# A line that is only a comment, which can hold no tag, in or out of a long scalar
COMMENT_LINE_RE = re.compile(r"(?m)^[ \t]*#[^\n]*")


def yq_is_text_like(pattern: str) -> str:
    """Write a yq condition for plain text that matches a whole pattern."""
    escaped = pattern.replace("\\", "\\\\")
    return f'(style == "" and tag == "!!str" and (to_string | test("^({escaped})$")))'


# Text that yq reads as a string without quotes, but other YAML readers may not
AMBIGUOUS_TEXT_RE = re.compile(
    rf"(=|{TIMESTAMP}|{BASED_INTEGER}"
    r"|[-+]?([0-9]+(\.[0-9]*)?|\.[0-9]+)([eE][-+]?[0-9]+)?)"
)

ANCHOR_ERROR_RE = re.compile(
    r"while scanning an (?:anchor|alias)\) at L([0-9]+)\.C([0-9]+)"
)
NON_ASCII_ANCHOR_RE = re.compile(r"[&*][^\s,\[\]{}]*[^\x00-\x7f]")
# The start of the name after each "&" and "*", in quoted text too. In "*a: 1" the
# colon is not part of the name, but a name can begin with one.
ALIAS_NAME = r"([^ \t\r\n,\[\]{}][^ \t\r\n,\[\]{}:]*)"
ANCHOR_RE = re.compile("&" + ALIAS_NAME)
ALIAS_RE = re.compile(r"\*" + ALIAS_NAME)
ANCHOR_NAME_RE = re.compile(r"[&*][^\s,\[\]{}]*[^\s,\[\]{}:]")

# Characters that JSON allows in a string but YAML does not, or reads as a line break
YAML_UNSAFE_RE = re.compile(r"[\x7f-\x9f\u2028\u2029\ufeff\ufffe\uffff]")


@dataclass(frozen=True)
class AnchorUse:
    """An anchor or an alias in a YAML document."""

    path: tuple[str, ...]
    name: str
    is_alias: bool
    is_key: bool
    size: int
    """The number of keys and values here, with an alias counted as one."""


def invalid_yaml(problem: str) -> YQExecutionError:
    return YQExecutionError(f"Invalid YAML: {problem}", stderr=problem, returncode=1)


def is_blank(text: str) -> bool:
    """Check whether YAML text has no document, which yq reads as one null."""
    lines = text.removeprefix("\ufeff").splitlines()
    return all(not line.strip() or line.lstrip().startswith("#") for line in lines)


def query_json(
    source: str | Path, expression: str, decoder: json.JSONDecoder | None = None
) -> list[Any]:
    """Evaluate an expression on YAML text or a YAML file, and decode the results.

    yq reads a file itself, so that its error names the file and not ``-``.
    """
    from_file = isinstance(source, Path)
    result = run_yq(
        expression,
        input_data=None if from_file else source,
        input_file=source if from_file else None,
        input_format=FormatType.YAML,
        output_format=FormatType.JSON,
        options=("-I0",),
    )
    return decode_json_values(result.stdout, decoder)


def select_document(expression: str, document_index: int | None) -> str:
    """Restrict a yq expression to one document of a file, by its index."""
    if document_index is None:
        return expression
    return f"select(documentIndex == {document_index}) | ({expression})"


def query_first_document(text: str, expression: str) -> Any:
    """Return the first result of an expression on the first YAML document.

    Raises:
        YQExecutionError: If the text is not valid YAML or yq fails.
    """
    results = query_json(text, f"select(documentIndex == 0) | ({expression})")
    return results[0] if results else None


def count_yaml_documents(text: str) -> int:
    """Count the documents in YAML text.

    Raises:
        YQExecutionError: If the text is not valid YAML.
    """
    return 0 if is_blank(text) else len(query_json(text, "documentIndex"))


def find_anchor_uses(source: str | Path) -> list[list[AnchorUse]]:
    """List the anchors and aliases of each YAML document, in file order.

    The list is empty if no anchor has an alias, because yq needs several times
    longer for the list than for a query.

    Args:
        source: YAML text, or a YAML file for yq to read.

    Raises:
        YQExecutionError: If the YAML is not valid.
    """
    # A byte that is not UTF-8 is replaced, because this read only decides whether
    # to look for anchors at all. yq's own error names the byte.
    text = (
        source.read_text(encoding="utf-8", errors="replace")
        if isinstance(source, Path)
        else source
    )
    if set(ANCHOR_RE.findall(text)).isdisjoint(ALIAS_RE.findall(text)):
        return []
    # yq gives an alias used as a key the path of a key with the anchor's name, and
    # lists only one node for each path. A random prefix keeps the paths apart.
    prefix = secrets.token_hex(8)
    is_alias_key = f'(is_key and (to_string | test("^{prefix}")))'
    documents = query_json(
        source,
        f'(... | select(is_key and kind == "alias")) |= ("{prefix}" + alias)'
        f' | [... | select(anchor != "" or kind == "alias" or {is_alias_key})'
        " | [(path | map(to_string)), anchor,"
        f' kind == "alias" or {is_alias_key}, alias, is_key, [...] | length]]',
    )
    return [
        [
            AnchorUse(
                path=tuple(part.replace(prefix, "*") for part in path),
                name=alias.removeprefix(prefix) if is_alias else anchor,
                is_alias=is_alias,
                is_key=is_key,
                size=size,
            )
            # yq writes an empty selection as one empty item
            for path, anchor, is_alias, alias, is_key, size in filter(None, document)
        ]
        for document in documents
    ]


def check_aliases(source: str | Path) -> None:
    """Check that yq can expand every alias in YAML text or a YAML file.

    yq cuts off a value that contains itself, and runs out of memory on aliases
    that multiply.
    """
    total = 0
    earlier_names: set[str] = set()
    for uses in find_anchor_uses(source):
        total += count_aliased_values(uses, earlier_names)
        earlier_names |= {use.name for use in uses if not use.is_alias}
    if total > MAX_ALIASED_VALUES:
        raise invalid_yaml(f"The aliases expand to too many values ({total})")


def count_aliased_values(uses: list[AnchorUse], earlier_names: set[str]) -> int:
    """Count the keys and values that a document's aliases stand for.

    ``earlier_names`` are the anchors of earlier documents. An alias cannot refer to
    them, but yq lets it.
    """
    expansions: list[int] = []
    latest: dict[str, int] = {}
    enclosing: list[int] = []
    total = 0
    for position, use in enumerate(uses):
        expansions.append(0)
        while enclosing and not path_contains(uses[enclosing[-1]].path, use.path):
            enclosing.pop()
        if not use.is_alias:
            latest[use.name] = position
            if not use.is_key:
                enclosing.append(position)
            continue
        target = latest.get(use.name)
        if target is None and use.name in earlier_names:
            raise invalid_yaml(f"unknown anchor '{use.name}' referenced")
        if target is None:
            # yq lists only one of the values that have the same path
            raise invalid_yaml("duplicate key")
        if target in enclosing:
            raise invalid_yaml(
                f"The alias at '{'.'.join(use.path)}' refers to a value that "
                "contains it"
            )
        added = uses[target].size + expansions[target]
        total += added
        for anchor in enclosing:
            expansions[anchor] += added
    return total


HAS_MERGE_KEYS = '((to_entries | map(select(.key | tag == "!!merge")) | length) > 1)'


def check_merge_keys(text: str) -> None:
    """Check that no mapping has two merge keys. yq accepts them."""
    if text.count("<<") > 1 and any(
        query_json(text, f'[.. | select(kind == "map" and {HAS_MERGE_KEYS})] | length')
    ):
        raise invalid_yaml("duplicate key '<<'")


LIST_KEY = "list-key"
MERGE_KEY = "merge-key"
REPEATED_KEY = "repeated-key"

# Each result is the kind, the path of the mapping that holds the key, and the key,
# as a list, so that a tab or a dot in a key keeps its place.
KEY_FAULTS = (
    '[(... | select(is_key and ([.] | explode(.) | .[0] | kind) != "scalar")'
    f' | ["{LIST_KEY}", (path | .[:-1] | map(to_string)), ""]),'
    f' (.. | select(kind == "map" and {HAS_MERGE_KEYS})'
    f' | ["{MERGE_KEY}", (path | map(to_string)), ""]),'
    ' (.. | select(kind == "map" and ((keys | length) != (keys | unique | length)))'
    f' | ["{REPEATED_KEY}", (path | map(to_string)),'
    " (keys | group_by(.) | map(select(length > 1) | .[0]) | .[0] | to_string)])]"
)

PLAIN_KEY_RE = re.compile(r"[A-Za-z0-9_-]+")


def key_path_text(parts: list[str]) -> str:
    """Write a path as a key path, with quotes around a part that needs them."""
    return "".join(
        f".{part}" if PLAIN_KEY_RE.fullmatch(part) else f"[{json.dumps(part)}]"
        for part in parts
    )


def key_fault_message(kind: str, parts: list[str], key: str) -> str:
    """Say what the JSON of a document holds for a key that it cannot keep."""
    where = f"'{key_path_text(parts)}'" if parts else "the top level"
    if kind == LIST_KEY:
        return f'A list or mapping is a key in {where}, and JSON has "" for it.'
    if kind == MERGE_KEY:
        return f"There are two merge keys in {where}, and yq merges both."
    return (
        f"The key '{key}' is twice in {where}. "
        "JSON and a path to the key give the last one."
    )


def describe_key_faults(path: Path, document_index: int | None) -> str | None:
    """Say how the JSON of a YAML file holds its keys differently from the file.

    yq reads a repeated key, or a list or mapping as a key, without an error, but
    JSON cannot hold both of a repeated key or a key that is not text.

    Args:
        path: The YAML file.
        document_index: The document to look at, or None for every document.

    Returns:
        A description of the first such key, or None if the keys are sound.

    Raises:
        YQExecutionError: If the file is not valid YAML.
    """
    faults = [
        fault
        for document in query_json(path, select_document(KEY_FAULTS, document_index))
        # yq writes an empty selection as one empty item
        for fault in filter(None, document)
    ]
    return key_fault_message(*faults[0]) if faults else None


def with_ascii_anchor_names(text: str) -> str:
    """Rename anchors that have non-ASCII letters, which yq rejects.

    yq's error gives the position of the first one, so text that only looks like an
    anchor stays as it is.
    """
    # A random part keeps the new names apart from the names in the file
    prefix = secrets.token_hex(8)
    while NON_ASCII_ANCHOR_RE.search(text):
        try:
            count_yaml_documents(text)
        except YQExecutionError as e:
            error = ANCHOR_ERROR_RE.search(e.stderr)
            if error is None:
                raise
            line, column = map(int, error.groups())
            lines = re.split(r"(?<=\n)|(?<=\r)(?!\n)", text)
            start = sum(map(len, lines[: line - 1])) + column - 1
            name = ANCHOR_NAME_RE.match(text, start)
            if name is None or name[0].isascii():
                raise
            ascii_name = re.sub(
                r"[^\x00-\x7f]", lambda match: f"_{prefix}_{ord(match[0]):x}_", name[0]
            )
            text = text[:start] + ascii_name + text[name.end() :]
        else:
            break
    return text


def path_contains(path: tuple[str, ...], other: tuple[str, ...]) -> bool:
    return len(path) < len(other) and other[: len(path)] == path


def mark_with_tag(marker: str, tag: str) -> str:
    """Write a yq mapping that marks a value with its tag. ``tag`` is an expression."""
    return f'{{"{marker}": {tag} + " " + to_string}}'


def can_hold_a_tag(text: str) -> bool:
    """Tell whether YAML text can hold a tag, which costs a walk of the file to find."""
    return "!" in COMMENT_LINE_RE.sub("", text)


def marking_expression(text: str, marker: str, *, for_check: bool) -> str:
    typed = [
        'tag == "!!float"',
        'tag == "!!timestamp"',
        # JSON output fails for some notations, such as 0b1, and above 63 bits
        '(tag == "!!int" and (to_string | test("^(0|-?[1-9][0-9]{0,17})$") | not))',
    ]
    if DATE_WITH_TIME_RE.search(text):
        # yq takes dates with "T" and a time but no zone as text
        typed.append(yq_is_text_like(TIMESTAMP))
    steps = ["explode(.)"]
    if can_hold_a_tag(text):
        custom = (
            '.. | select(kind == "scalar" and (tag | '
            'test("^!!(str|int|float|bool|null|timestamp)$") | not))'
        )
        tagged_plain = f'{custom} | select(style == "tagged" and tag != "!!binary")'
        # A value of any kind whose tag YAML does not define, for a check against a
        # schema. The tags that YAML defines stand for data that a schema can check.
        known = "str|int|float|bool|null|timestamp|map|seq|merge|set|omap|binary"
        unknown = (
            f'.. | select(tag | test("^(!|!!({known}))$|^{LOCAL_TIME_TAG}$") | not)'
        )
        local_time = f'{custom} | select(tag == "{LOCAL_TIME_TAG}")'
        # In a list, because "---" or "..." alone would mark a document. The parser
        # for "!!timestamp" returns text that is not a date as it is.
        tag_implied_by_text = (
            '(("- " + (to_string | sub("\\n", " "))) | from_yaml | .[0] | tag'
            ' | sub("!!(merge|str)", "!!timestamp"))'
        )
        string_tag = '"!!str"'
        explicit_float = '.. | select(tag == "!!float" and style != "")'
        # One walk of the file either way: a tagged value is marked once, with the
        # tag that its text implies, or with the tag itself for a check
        # The value stays next to its tag, so that a repeated key in it is found. It is
        # in a list, because yq drops a repeated key when it copies a mapping.
        with_its_tag = (
            f'({unknown}) |= {{"{marker}": "{UNKNOWN_TAG} " + tag, "value": [.]}}'
            if for_check
            else f"({tagged_plain}) |= {mark_with_tag(marker, tag_implied_by_text)}"
        )
        steps += [
            f"({local_time}) |= {mark_with_tag(marker, 'tag')}",
            with_its_tag,
            f"({custom}) |= {mark_with_tag(marker, string_tag)}",
            f"({explicit_float}) |= "
            + mark_with_tag(marker, f'"{EXPLICIT_FLOAT_TAG}"'),
        ]
    text_as_timestamp = '(tag | sub("!!str", "!!timestamp"))'
    steps.append(
        f"(.. | select({' or '.join(typed)}))"
        f" |= {mark_with_tag(marker, text_as_timestamp)}"
    )
    return " | ".join(steps)


def parse_plain_text(text: str) -> datetime.date | str:
    """Read a date, or a date that yq takes for text."""
    match = TIMESTAMP_RE.fullmatch(text)
    has_short_date = len(text) < len("2024-01-02")
    if match is None or has_short_date:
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


def parse_integer(text: str) -> int:
    """Read an integer in any YAML notation. ``0123`` is decimal, as yq reads it."""
    text = text.replace("_", "")
    is_decimal = text.lstrip("+-").isdigit()
    return int(text, 10 if is_decimal else 0)


def parse_float(text: str) -> float:
    return float(re.sub(r"\.(?=inf|nan)", "", text.replace("_", "").lower()))


def parse_last_styleged_float(text: str) -> int | float:
    """Read what yq takes for a float: also ``08``, ``-0``, and large integers."""
    if re.fullmatch(r"[-+]?(0[0-9]*|[0-9]{19,})", text.replace("_", "")):
        return parse_integer(text)
    return parse_float(text)


PARSERS: dict[str, Callable[[str], Any]] = {
    "!!bool": lambda text: text.lower() == "true",
    "!!float": parse_last_styleged_float,
    "!!int": parse_integer,
    "!!null": lambda _text: None,
    "!!str": str,
    "!!timestamp": parse_plain_text,
    EXPLICIT_FLOAT_TAG: parse_float,
    LOCAL_TIME_TAG: datetime.time.fromisoformat,
}
PARSERS_FOR_CHECK = PARSERS | {"!!timestamp": str, UNKNOWN_TAG: TaggedValue}


def load_yaml_documents(
    text: str, expression: str = ".", *, for_check: bool = False
) -> list[Any]:
    """Load every document in YAML text as plain Python data.

    A value with an unknown tag is read as if it had no tag. A key is the text in
    the file, because Python would treat the YAML keys ``1`` and ``true`` as equal.

    Args:
        text: The YAML text.
        expression: yq expression whose results to load in place of the documents.
        for_check: Load a date as its text in the file, and a value with an unknown tag
            as a ``TaggedValue``, for a check against a schema.

    Raises:
        YQExecutionError: If the text is not valid YAML, or Python data cannot hold
            it: a duplicate key, a list or mapping as a key, a value that
            contains itself, or aliases that stand for far too many values.
    """
    if expression == "." and is_blank(text):
        return []
    text = with_ascii_anchor_names(text)
    check_aliases(text)
    check_merge_keys(text)
    if expression != ".":
        text = evaluate_as_documents(text, expression)
        if not text:
            return []
    random_key = secrets.token_hex(8)
    return load_rejecting_unsafe_keys(
        text,
        marking_expression(text, random_key, for_check=for_check),
        random_key,
        PARSERS_FOR_CHECK if for_check else PARSERS,
    )


def load_rejecting_unsafe_keys(
    text: str, expression: str, marker: str, parsers: dict[str, Callable[[str], Any]]
) -> list[Any]:
    has_empty_key = False

    def build_mapping(items: list[tuple[str, Any]]) -> Any:
        nonlocal has_empty_key
        if items and items[0][0] == marker:
            tag, _, value_text = items[0][1].partition(" ")
            return parsers[tag](value_text)
        mapping: dict[str, Any] = {}
        for key, value in items:
            if key in mapping:
                raise ValueError(f"duplicate key '{key}'")
            mapping[key] = value
        has_empty_key = has_empty_key or "" in mapping
        return mapping

    decoder = json.JSONDecoder(object_pairs_hook=build_mapping)
    try:
        documents = query_json(text, expression, decoder)
    except ValueError as e:
        raise invalid_yaml(str(e)) from e
    if has_empty_key:
        reject_collection_keys(text)
    return documents


def evaluate_as_documents(text: str, expression: str) -> str:
    result = run_yq(
        f"({expression}) | explode(.)",
        input_data=text,
        input_file=None,
        input_format=FormatType.YAML,
        output_format=FormatType.YAML,
        options=("-0", "--unwrapScalar=false"),
    )
    separator = "---\n"
    # yq starts a result from a later document with its own separator
    results = [item.removeprefix(separator) for item in result.stdout.split("\0")]
    return "".join(f"{separator}{item}\n" for item in results[:-1])


def reject_collection_keys(text: str) -> None:
    """Check that no key is a list or mapping, which yq writes to JSON as ``""``."""
    for paths in query_json(
        text,
        'explode(.) | [... | select(is_key and (kind == "seq" or kind == "map"))'
        " | (parent | path | map(to_string))]",
    ):
        if paths:
            raise invalid_yaml(
                "Cannot use a list or mapping as a key "
                f"(at '{'.'.join(paths[0]) or '.'}')"
            )


def quote_text(text: str) -> str:
    if AMBIGUOUS_TEXT_RE.fullmatch(text):
        # ``dump_yaml`` keeps single quotes and lets yq drop the others
        return f"'{text}'"
    return YAML_UNSAFE_RE.sub(
        lambda match: f"\\u{ord(match[0]):04x}", json.dumps(text, ensure_ascii=False)
    )


@dataclass(frozen=True)
class Tags:
    """The values to mark with a tag, because plain YAML would change them.

    YAML has no local times, so ``times`` marks them for ``load_yaml_documents``. yq
    writes ``.inf`` and ``.nan`` as they are, and cannot calculate with them, so
    ``not_finite`` writes the form that yq can use, such as ``!!float inf``.
    """

    times: bool = False
    not_finite: bool = False


NO_TAGS = Tags()


def closes_a_bracket_too_early(expression: str) -> bool:
    """Tell whether text such as ``.a) | (.b`` would fit between two brackets."""
    depth = 0
    for bracket in re.findall(r"[()]", TEXT_OR_COMMENT.sub("", expression)):
        depth += 1 if bracket == "(" else -1
        if depth < 0:
            return True
    return False


def rewrite_not_finite(expression: str, output_format: FormatType) -> str:
    """Make an expression return infinity and NaN in a form that the output allows.

    yq writes a result that it calculated as ``+Inf``, which is a string in YAML and an
    error in TOML. YAML output would also show the tag of ``!!float inf``.
    """
    if output_format == FormatType.YAML:
        prefix, form = "", ".${1}"
        last_style = (
            ' | (.. | select(tag == "!!float") | select(style == "tagged")'
            ' | select(to_string | test("^-?[.](inf|nan)$"))) style=""'
            # A text such as "2024-01-01T10:00:00" that the expression made a date
            f' | (.. | {QUOTED} | select(tag == "!!timestamp") | select({IS_PLAIN_TEXT}))'
            ' style=""'
        )
    else:
        prefix, form = "!!float ", "${1}"
        # An expression that sets another style would drop the tag
        last_style = (
            ' | (.. | select(tag == "!!float")'
            ' | select(to_string | test("^-?(inf|nan)$"))) style="tagged"'
        )
    # The line breaks end a comment in the expression
    return (
        f"(\n{'.' if ONLY_COMMENTS.fullmatch(expression) else expression}\n)"
        ' | (.. | select(tag == "!!float")'
        ' | select(to_string | test("(?i)^[+-]?(inf|nan)$")))'
        ' |= (to_string | downcase | sub("^[+]", "")'
        f' | sub("[.]?(inf|nan)", "{form}") | "{prefix}" + . | from_yaml){last_style}'
    )


def write_float(value: float, tags: Tags) -> str:
    if tags.not_finite and not math.isfinite(value):
        return f"!!float {float(value)}"
    if math.isnan(value):
        return ".nan"
    if math.isinf(value):
        return ".inf" if value > 0 else "-.inf"
    return value.text if isinstance(value, WrittenFloat) else repr(float(value))


def date_text(value: datetime.date | datetime.time | UnquotedDate) -> str:
    """Write a date or time as YAML text, with the digits and offset of a TOML file.

    TOML 1.1 allows a time without seconds, which YAML does not take as a date.
    """
    if isinstance(value, UnquotedDate):
        if value.format == "date" or HAS_SECONDS.search(value.text):
            return value.text.upper().replace(" ", "T")
        value = value.value
    return value.isoformat().replace("+00:00", "Z")


def write_date(value: datetime.date | datetime.time | UnquotedDate, tags: Tags) -> str:
    text = date_text(value)
    kind = value.value if isinstance(value, UnquotedDate) else value
    if isinstance(kind, datetime.date):
        return text
    return f"{LOCAL_TIME_TAG} {text}" if tags.times else quote_text(text)


def write_scalar(value: Any, tags: Tags) -> str:
    match value:
        case None | bool():
            return json.dumps(value)
        case str():
            return quote_text(value)
        case int():
            return str(int(value))
        case float():
            return write_float(value, tags)
        case datetime.date() | datetime.time() | UnquotedDate():
            return write_date(value, tags)
        case _:
            raise TypeError(f"Cannot write {type(value).__name__} as YAML")


def write_flow(value: Any, tags: Tags) -> str:
    """Write data as YAML on one line, with quotes around all text."""
    if isinstance(value, dict):
        items = [
            f"{quote_text(key)}: {write_flow(item, tags)}"
            for key, item in value.items()
        ]
        return "{" + ", ".join(items) + "}"
    if isinstance(value, list):
        items = [write_flow(item, tags) for item in value]
        return "[" + ", ".join(items) + "]"
    return write_scalar(value, tags)


def dump_yaml(data: Any, tags: Tags = NO_TAGS) -> str:
    """Serialize data to YAML, keeping dates and floats typed.

    Args:
        data: Data to serialize.
        tags: The values to mark. Without a tag, a local time becomes a string.

    Returns:
        The YAML text.

    Raises:
        TypeError: If the data has a type YAML has no form for.
        ValueError: If a string has half of a surrogate pair.
        YQExecutionError: If yq fails.
    """
    text = write_flow(data, tags)
    return run_yq(
        TIDY_STYLE,
        input_data=text,
        input_file=None,
        input_format=FormatType.YAML,
        output_format=FormatType.YAML,
    ).stdout


__all__ = [
    "PLAIN_STYLE",
    "TIDY_STYLE",
    "AnchorUse",
    "Tags",
    "check_aliases",
    "closes_a_bracket_too_early",
    "count_yaml_documents",
    "describe_key_faults",
    "dump_yaml",
    "find_anchor_uses",
    "load_yaml_documents",
    "query_first_document",
    "rewrite_not_finite",
    "select_document",
    "write_flow",
]
