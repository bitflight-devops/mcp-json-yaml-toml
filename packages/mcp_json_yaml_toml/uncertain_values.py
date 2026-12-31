"""Values whose meaning depends on the program that reads the file."""

from __future__ import annotations

import datetime
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Self

if TYPE_CHECKING:
    from collections.abc import Iterator

Path = tuple[str | int, ...]


class UncertainValue:
    """A value that a schema can only partly check.

    Its ``repr`` is how a message shows it.
    """


@dataclass(frozen=True, order=True, repr=False)
class UnquotedDate(UncertainValue):
    """A date or time in TOML. A program can take it as one, as text, or refuse it.

    It has an order, because jsonschema sorts a list to find equal items quickly.
    """

    text: str
    value: datetime.date | datetime.time

    def __repr__(self) -> str:
        """Show the date as it is in the file."""
        return self.text

    @property
    def format(self) -> str:
        """The JSON Schema format for this kind of date or time."""
        if isinstance(self.value, datetime.datetime):
            return "date-time"
        return "date" if isinstance(self.value, datetime.date) else "time"


class WrittenFloat(float):
    """A float that keeps the text of the file, such as ``3.10`` for a version."""

    def __new__(cls, text: str) -> Self:
        """Read the text as a float."""
        number = super().__new__(cls, text)
        number.text = text.replace("_", "").removeprefix("+")
        return number

    text: str


@dataclass(frozen=True, eq=False, repr=False)
class TaggedValue(UncertainValue):
    """A YAML value with a tag such as ``!Ref``, which can stand for any data."""

    tag: str

    def __repr__(self) -> str:
        """Show the tag, because the content is not the value."""
        return f"{self.tag} ..."


def uncertain_in(data: Any) -> Iterator[tuple[Path, UncertainValue]]:
    """Find the uncertain values in data, or the data itself if it is one.

    Yields:
        The path of each value, and the value.
    """
    waiting: list[tuple[Path, Any]] = [((), data)]
    while waiting:
        path, value = waiting.pop()
        match value:
            case UncertainValue():
                yield path, value
            case dict():
                waiting += [((*path, key), item) for key, item in value.items()]
            case list():
                waiting += [((*path, index), item) for index, item in enumerate(value)]


def as_text(data: Any) -> Any:
    """Copy data with every date or time written as the text that is in the file."""
    match data:
        case UnquotedDate():
            return data.text
        case dict():
            return {key: as_text(value) for key, value in data.items()}
        case list():
            return [as_text(value) for value in data]
        case _:
            return data


def can_be_equal(one: Any, two: Any) -> bool:
    """Tell whether two values are equal for at least one meaning of their parts."""
    match one, two:
        case (TaggedValue(), _) | (_, TaggedValue()):
            return True
        case UnquotedDate(), UnquotedDate():
            return one.value == two.value
        case (UnquotedDate(), str()) | (str(), UnquotedDate()):
            # Programs write a date as text in different ways
            return True
        case dict(), dict():
            return one.keys() == two.keys() and all(
                can_be_equal(value, two[key]) for key, value in one.items()
            )
        case list(), list():
            return len(one) == len(two) and all(map(can_be_equal, one, two))
        case _:
            return isinstance(one, bool) == isinstance(two, bool) and one == two


def some_can_be_equal(items: list[Any]) -> bool:
    """Tell whether two items, of which one is uncertain, can be equal.

    A list can hold thousands of dates, so they are not compared one by one.
    """
    dates = [item.value for item in items if isinstance(item, UnquotedDate)]
    others = [item for item in items if not isinstance(item, UnquotedDate)]
    if len(set(dates)) < len(dates):
        return True
    if dates and any(isinstance(item, str | TaggedValue) for item in others):
        return True
    return any(
        can_be_equal(one, two)
        for one in others
        if any(uncertain_in(one))
        for two in others
        if one is not two
    )


__all__ = [
    "TaggedValue",
    "UncertainValue",
    "UnquotedDate",
    "as_text",
    "can_be_equal",
    "some_can_be_equal",
    "uncertain_in",
]
