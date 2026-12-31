"""TOML serialization with tomlkit, and the judgement of TOML text.

yq reads TOML, but its writer drops nulls, turns ``1.0`` into ``1`` when the
source is JSON, and emits invalid escapes for control characters. tomlkit writes
TOML correctly.

tomlkit keeps a file's layout, and for that it reads text that other programs refuse.
The standard library's ``tomllib`` says what is TOML, so it judges the text.
"""

from __future__ import annotations

import datetime
import re
import tomllib
from collections.abc import Mapping
from functools import cache
from typing import Any

import tomli
import tomlkit
from tomlkit.items import Date, DateTime, Item, Time

from mcp_json_yaml_toml.uncertain_values import UnquotedDate, WrittenFloat

MIN_INTEGER = -(2**63)
MAX_INTEGER = 2**63 - 1

# TOML allows a tab, a line feed, and a carriage return before a line feed. Every other
# control character is outside the language, in a comment and in a string as well.
OUTSIDE_TOML = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]|\r(?!\n)")

# A comma after the last value of an inline table, and a time without seconds
TOML_1_1 = "a = {b = 1,}\nc = 07:32\n"

# What tomllib says when a file fills a key or a table twice. TOML 1.1 forbids that as
# much as TOML 1.0, so a tomllib that stops at TOML 1.0 is right about it.
FILLED_TWICE = (
    "Cannot declare",
    "Cannot mutate immutable namespace",
    "Cannot overwrite a value",
    "Duplicate inline table key",
)


# A time with a fraction, or with a zero offset that is not "Z"
UNUSUAL_TIME = re.compile(r":\d\d(\.\d|[+-]00:00)")

# A string or a comment, which can hold what looks like a time, or else a time
TEXT_OR_TIME = re.compile(
    r'''"""(?:\\.|[^\\])*?"{3,5}|"(?:\\.|[^"\\])*"'''
    r"""|'''.*?'{3,5}|'[^']*'|#[^\n]*"""
    r"|(?P<clock>[0-9]{2}:[0-9]{2}:[0-9]{2})(?:\.[0-9]+)?"
    r"(?P<offset>[Zz]|[+-][0-9]{2}:[0-9]{2})?",
    re.DOTALL,
)
MAX_NUMBERED_TIMES = 999_999


@cache
def reads_toml_1_1() -> bool:
    """Tell whether this Python's tomllib reads TOML 1.1, as the one of 3.15 does."""
    try:
        tomllib.loads(TOML_1_1)
    except tomllib.TOMLDecodeError:
        return False
    return True


def judges_toml(error: tomllib.TOMLDecodeError, content: str) -> bool:
    """Tell whether this Python's tomllib is right that TOML text has a fault.

    Before Python 3.15 it refuses TOML 1.1, so what it says about syntax holds only for
    the Python that runs the server. It still judges a key or a table that a file fills
    twice, and a character that the language allows nowhere.
    """
    return (
        reads_toml_1_1()
        or str(error).startswith(FILLED_TWICE)
        or OUTSIDE_TOML.search(content) is not None
    )


def with_unquoted_dates(value: Any) -> Any:
    """Turn TOML data into plain data, but mark its dates and times."""
    match value:
        case dict():
            return {key: with_unquoted_dates(item) for key, item in value.items()}
        case list():
            return [with_unquoted_dates(item) for item in value]
        case Date() | DateTime() | Time():
            return UnquotedDate(value.as_string(), value.unwrap())
        case Item():
            return value.unwrap()
        case _:
            return value


def has_times(value: Any) -> bool:
    """Tell whether TOML data has a time, alone or with a date, at any depth."""
    match value:
        case dict():
            return any(map(has_times, value.values()))
        case list():
            return any(map(has_times, value))
        case _:
            return isinstance(value, datetime.datetime | datetime.time)


def load_toml(content: str) -> dict[str, Any]:
    """Read TOML text.

    tomli cuts a fraction of a second to six digits, and does not tell ``+00:00`` from
    ``Z``. So if a file has such a time, tomli reads it once more with a number in place
    of each fraction, and the number says which text of the file belongs to the time.
    A file with a million times is read once, because the numbers have six digits.

    Raises:
        ValueError: If the text is not TOML.
    """
    data = tomli.loads(content, parse_float=WrittenFloat)
    if not (UNUSUAL_TIME.search(content) and has_times(data)):
        return data
    times: list[re.Match[str]] = []

    def number(time: re.Match[str]) -> str:
        if time["clock"] is None:
            return time[0]
        times.append(time)
        return f"{time['clock']}.{len(times):06}{time['offset'] or ''}"

    numbered = TEXT_OR_TIME.sub(number, content)
    if len(times) > MAX_NUMBERED_TIMES:
        return data
    return with_text_of_times(data, tomli.loads(numbered), times)


def with_text_of_times(value: Any, numbered: Any, times: list[re.Match[str]]) -> Any:
    """Give each time the text that the file has for it.

    Args:
        value: Data of the file.
        numbered: The same data, but the microseconds of a time are its place in times.
        times: The text of each time in the file.
    """
    match value:
        case dict():
            return {
                key: with_text_of_times(item, other, times)
                for (key, item), other in zip(
                    value.items(), numbered.values(), strict=True
                )
            }
        case list():
            return [
                with_text_of_times(item, other, times)
                for item, other in zip(value, numbered, strict=True)
            ]
        case datetime.datetime() | datetime.time() if numbered.microsecond:
            day = f"{value.date()}T" if isinstance(value, datetime.datetime) else ""
            return UnquotedDate(day + times[numbered.microsecond - 1][0], value)
        case _:
            return value


def check_toml(content: str) -> None:
    """Raise if TOML text has a fault, and say where the first one is.

    tomlkit reads a form feed and a lone carriage return where only a space or a line
    break belongs, counts a lone return as a line break in the position it names, and a
    table that a key earlier in the file already filled it either takes in silence or
    refuses only once that table is read. So tomllib says whether the text is TOML.

    Raises:
        TOMLDecodeError: If the text is not TOML.
    """
    try:
        tomllib.loads(content)
    except tomllib.TOMLDecodeError as e:
        if judges_toml(e, content):
            raise


def to_toml_value(value: Any, path: str = "") -> Any:
    """Convert parsed data to values that TOML can represent.

    Args:
        value: Parsed JSON or YAML data.
        path: Location of the value, used in error messages.

    Raises:
        TypeError: If a mapping key is a list.
        ValueError: If the data contains a value TOML cannot store.
    """
    if value is None:
        raise ValueError(f"TOML cannot store null (at '{path or '.'}')")
    if isinstance(value, Mapping):
        if any(isinstance(key, tuple) for key in value):
            raise TypeError(f"TOML cannot use a list as a key (at '{path or '.'}')")
        return {
            key: to_toml_value(item, f"{path}.{key}" if path else key)
            for key, item in value.items()
        }
    if isinstance(value, list | tuple):
        return [to_toml_value(item, f"{path}[{i}]") for i, item in enumerate(value)]
    if isinstance(value, int) and not MIN_INTEGER <= value <= MAX_INTEGER:
        raise ValueError(f"TOML integers are limited to 64 bits (at '{path or '.'}')")
    return value


def dump_toml(data: Mapping[Any, Any]) -> str:
    """Serialize a mapping to TOML.

    Raises:
        TypeError: If a mapping key is a list.
        ValueError: If the data contains a value TOML cannot store.
    """
    return serialize(to_toml_value(data))


def serialize(data: Mapping[str, Any]) -> str:
    """Write TOML text, and check that UTF-8 can hold it.

    Raises:
        ValueError: If a string has half of a surrogate pair.
    """
    content = tomlkit.dumps(data)
    content.encode("utf-8")
    return content
