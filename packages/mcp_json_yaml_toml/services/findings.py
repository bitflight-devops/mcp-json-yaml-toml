"""What an agent is told about a file that it changed."""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field
from itertools import chain
from typing import TYPE_CHECKING, NamedTuple

from mcp_json_yaml_toml.schemas.messages import (
    cut_middle,
    implied_note,
    place_of,
    search_note,
    unread_state,
)
from mcp_json_yaml_toml.services.git_reads import way_to_ignore
from mcp_json_yaml_toml.services.json_note import json_note

if TYPE_CHECKING:
    from pathlib import Path

    from mcp_json_yaml_toml.backends.core import FileReport
    from mcp_json_yaml_toml.services.file_check import FileCheck

__all__ = ["Odd", "Told", "shorten", "tell"]

# The program lists up to 8,000 bytes, and a client shows only so much of a report
MAX_LIST_CHARS = 3000
MAX_ABOUT_CHARS = 1700
MAX_REMINDER_CHARS = 300
MAX_REMINDER_PATH_CHARS = 120
CUT_CHARS = len(" [...] ")


class Odd(NamedTuple):
    """What a check saw in a file that is no fault, so that the next one need not say it.

    Attributes:
        comment: Whether a ``.json`` file has comments, and its schema does not allow it.
        comma: The same for trailing commas.
        notes: What the other sentences were about, by the numbers in ``note_ids``.
    """

    comment: bool = False
    comma: bool = False
    notes: tuple[int, ...] = ()


@dataclass(frozen=True, slots=True)
class Told:
    """What there is to tell about a file.

    Attributes:
        report: What is wrong with it, or why it was not checked.
        reminder: The first thing that an edit could have corrected.
        notes: What is odd about it. They are no fault, and each is said once.
        print: The same for the same findings, also if they move to other lines.
        odd: What the next check need not say.
    """

    report: str = ""
    reminder: str = ""
    notes: str = ""
    print: int = 0
    odd: Odd = field(default_factory=Odd)


def tell(checked: FileCheck, known: Odd, *, was_emptied: bool) -> Told:
    """Word what is known about a file, for the agent that changed it.

    Args:
        checked: What is known about it, without what the last commit had too.
        known: What the last check said about it that is no fault.
        was_emptied: Whether it is empty, and had content in the last commit.
    """
    broken = list(checked.report.broken) if checked.report else []
    if was_emptied:
        broken = ["The file is empty, and the last commit had content."]
    way = way_to_ignore(checked.path) if broken and not was_emptied else ""
    about_broken = shorten("\n".join(broken), MAX_LIST_CHARS) + way
    # The path and the lines below it stand as the command ``check`` prints them
    parts = [
        f"{checked.path}: {part}".replace("\n", "\n  ")
        for part in (about_broken, tell_schema(checked))
        if part
    ]
    notes, odd = "", known
    if not broken and checked.report and not checked.timed_out:
        notes, odd = tell_odd(checked.path, checked.report, known)
    return Told(
        "\n".join(parts), remind(checked, broken), notes, identity(checked), odd
    )


def tell_schema(checked: FileCheck) -> str:
    """Say how a file breaks its schema, or why nobody knows. Else the text is empty."""
    report, found = checked.report, checked.found
    if checked.timed_out:
        return checked.message
    if not report or not report.verdict:
        return ""
    # A value that JSON has no type for is no news. The agent cannot do anything about it
    is_open = report.gap or found.unread
    if not checked.schema_file:
        is_open = checked.problem or len(found.schemas) > 1 or found.unavailable
    about = [search_note(found.notes)]
    if report.faults:
        # Only the list can be cut
        listed = shorten("\n".join(checked.findings()), MAX_LIST_CHARS)
        text = f"{checked.breach}: {listed}"
        about.insert(0, implied_note(checked.path, found))
    elif is_open and not report.empty:
        text = shorten(checked.message, MAX_LIST_CHARS)
    else:
        return ""
    after = shorten("\n".join(filter(None, about)), MAX_ABOUT_CHARS)
    return "\n".join(filter(None, (text, after)))


def tell_odd(path: Path, report: FileReport, known: Odd) -> tuple[str, Odd]:
    """Say what is odd about a file, unless it was said before."""
    note = json_note(
        path,
        None if known.comment else report.comment,
        None if known.comma else report.comma,
    )
    said = [f"{path} {note}"] if note else []
    ids = tuple(chain.from_iterable(report.note_ids))
    # Two things can have the same number, such as the same key twice in two items
    new = Counter(ids) - Counter(known.notes)
    said += [
        f"{path}: {text}"
        for text, about in zip(report.notes, report.note_ids, strict=True)
        if any(number in new for number in about)
    ]
    odd = Odd(report.comment is not None, report.comma is not None, ids)
    return "\n".join(said), odd


def remind(checked: FileCheck, broken: list[str]) -> str:
    """Name the first fault that an edit left as it was.

    Nobody is reminded of an implied schema, which can be the wrong one.
    """
    is_explicit = checked.schema and not checked.schema.implied
    faults = checked.report.faults if checked.report and is_explicit else []
    left = [*broken, *faults]
    if not left:
        return ""
    path = cut_middle(str(checked.path), MAX_REMINDER_PATH_CHARS)
    state = "broken" if broken else "breaks its schema"
    start = f"{path}: still {state}, as in the last report: "
    end = " The rest of that report still holds, too." if len(left) > 1 else ""
    room = MAX_REMINDER_CHARS - len(start) - len(end) - CUT_CHARS
    return f"{start}{cut_middle(left[0], room)}{end}"


def identity(checked: FileCheck) -> int:
    """Get a number that stays the same as long as the findings do."""
    return hash((
        checked.report.print if checked.report else "",
        place_of(checked.schema.url, checked.schema.file) if checked.schema else "",
        "" if checked.timed_out or checked.schema_file else checked.message,
        unread_state(checked.found.unread),
        search_note(checked.found.notes),
    ))


def shorten(text: str, limit: int) -> str:
    """Cut the end of a text that is too long."""
    return text if len(text) <= limit else f"{text[:limit]}... (cut)"
