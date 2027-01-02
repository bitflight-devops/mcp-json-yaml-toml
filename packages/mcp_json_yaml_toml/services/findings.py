"""What a check of a changed file finds, and how an agent is told about it."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from mcp_json_yaml_toml.json_text import OutsideJson
from mcp_json_yaml_toml.schemas.messages import cut_middle
from mcp_json_yaml_toml.services.schema_validation import MAX_ERRORS

if TYPE_CHECKING:
    from collections.abc import Sequence
    from pathlib import Path

__all__ = [
    "MAX_FILE_CHARS",
    "CheckedFile",
    "Finding",
    "full_report",
    "reminder",
    "shorten",
]

# A longer report on a file is cut at its end, and the first error has to be in it
MAX_FILE_CHARS = 3000
MAX_ABOUT_CHARS = 1700
MAX_REMINDER_CHARS = 300
MAX_REMINDER_PATH_CHARS = 120
CUT_CHARS = len(" [...] ")


@dataclass(frozen=True, slots=True)
class Finding:
    """Something wrong with a file: it is broken, breaks its schema, or was not checked.

    Attributes:
        path: The file.
        state: What is wrong, as words that follow the path.
        detail: More about it, for the full report only.
        problems: What is wrong in each place. Empty if it is the file as a whole.
        note: A sentence at the end, for the full report only.
        about_schema: Lines before the path, for the full report only: what links the file
            to an implied schema. They are no fault, so a change in them is no news.
        implied_schema: Where that schema is. Another schema is news, even if the file
            breaks it in the same way.
        about_search: Sentences after these lines, for the full report only: what
            ``search_note`` says.
        is_repeated: Whether an edit that leaves it as it is brings a reminder.
    """

    path: Path
    state: str
    detail: str = ""
    problems: tuple[str, ...] = ()
    note: str = ""
    about_schema: str = field(default="", compare=False)
    implied_schema: str = ""
    about_search: str = ""
    is_repeated: bool = True


@dataclass(frozen=True, slots=True)
class CheckedFile:
    """What a check of a file found.

    Attributes:
        edited: When the file was last written, in nanoseconds.
        findings: What is wrong with it. Broken lines and wrong values can stand
            together in a JSON Lines file.
        note: What to say once about new comments or trailing commas. They are no fault.
        settled: The comments and trailing commas that the next check need not name.
    """

    edited: int
    findings: tuple[Finding, ...]
    note: str = ""
    settled: OutsideJson = field(default_factory=OutsideJson)


def full_report(findings: Sequence[Finding]) -> str:
    """Describe what is wrong with a file."""
    lines = []
    for finding in findings:
        problems = list(finding.problems[:MAX_ERRORS])
        if len(finding.problems) > MAX_ERRORS:
            problems.append(f"and {len(finding.problems) - MAX_ERRORS:,} more")
        listed = f": {'; '.join(problems)}" if problems else ""
        fault = f"{finding.path} {finding.state}{finding.detail}{listed}.{finding.note}"
        about = "\n".join(filter(None, (finding.about_schema, finding.about_search)))
        lines += filter(None, (shorten(about, MAX_ABOUT_CHARS), fault))
    return "\n".join(lines)


def shorten(text: str, limit: int) -> str:
    """Cut the end of a text that is too long."""
    return text if len(text) <= limit else f"{text[:limit]}... (cut)"


def reminder(findings: Sequence[Finding]) -> str:
    """Name the first problem that an edit left as it was, and count the others."""
    left = [finding for finding in findings if finding.is_repeated]
    if not left:
        return ""
    first = left[0]
    problems = sum(len(finding.problems) for finding in left)
    others = problems - len(first.problems[:1])
    more = f" (and {others:,} more)" if others > 0 else ""
    start = (
        f"{cut_middle(str(first.path), MAX_REMINDER_PATH_CHARS)} still {first.state}"
    )
    end = f"{more}."
    if not first.problems:
        return start + end
    room = MAX_REMINDER_CHARS - len(start) - len(": ") - len(end) - CUT_CHARS
    return f"{start}: {cut_middle(first.problems[0], room)}{end}"
