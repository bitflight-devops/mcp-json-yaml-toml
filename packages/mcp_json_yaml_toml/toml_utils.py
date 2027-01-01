"""Reading TOML text, and the judgement of it.

tomlkit keeps a file's layout, and for that it reads text that other programs refuse.
The standard library's ``tomllib`` says what is TOML, so it judges the text.
"""

from __future__ import annotations

import re
import tomllib
from functools import cache
from typing import Any

from tomlkit.items import Date, DateTime, Item, Time

from mcp_json_yaml_toml.uncertain_values import UnquotedDate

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
