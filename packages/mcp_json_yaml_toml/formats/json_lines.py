"""Reading JSON Lines, which has one JSON value on each line."""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from mcp_json_yaml_toml.json_utils import load_json

if TYPE_CHECKING:
    from pathlib import Path

__all__ = ["JsonLines", "Record", "parse_json_lines", "read_json_lines"]

MAX_BAD_LINES = 10


@dataclass(frozen=True, slots=True)
class Record:
    """A value of a JSON Lines file.

    Attributes:
        line: Number of its line in the file, from 1. Blank lines count.
    """

    line: int
    value: Any


@dataclass(frozen=True, slots=True)
class JsonLines:
    """The content of a JSON Lines file.

    Attributes:
        records: The values, without blank lines.
        bad_lines: Why a line is not JSON, by its number.
    """

    records: list[Record]
    bad_lines: dict[int, str]

    @property
    def problem(self) -> str:
        """The first lines that are not JSON, or empty text if there are none."""
        if not self.bad_lines:
            return ""
        total = len(self.records) + len(self.bad_lines)
        shown = [
            f"Line {line}: {why}"
            for line, why in list(self.bad_lines.items())[:MAX_BAD_LINES]
        ]
        if len(self.bad_lines) > MAX_BAD_LINES:
            shown.append(f"and {len(self.bad_lines) - MAX_BAD_LINES:,} more")
        return f"{len(self.bad_lines):,} of {total:,} lines are not JSON. {'; '.join(shown)}"

    @property
    def left_out(self) -> str:
        """Say that a result is without the lines that are not JSON, if there are any."""
        return (
            f"The result leaves out some lines. {self.problem}." if self.problem else ""
        )


def parse_json_lines(content: bytes) -> JsonLines:
    """Parse each line on its own, so that a bad one does not affect the others."""
    found = JsonLines([], {})
    for number, line in enumerate(content.split(b"\n"), 1):
        if not line.strip():
            continue
        try:
            found.records.append(Record(number, load_json(line)))
        except json.JSONDecodeError as e:
            # Its own text says "line 1", because it only sees one line
            why = e.msg.removesuffix(" at")
            found.bad_lines[number] = f"{why} at column {e.colno}"
        except ValueError as e:
            found.bad_lines[number] = str(e)
    return found


def read_json_lines(path: Path) -> JsonLines:
    """Read a JSON Lines file."""
    return parse_json_lines(path.read_bytes())
