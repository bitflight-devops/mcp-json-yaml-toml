"""Put a change into YAML text and keep the layout of all other lines.

yq writes a whole file anew. That drops blank lines, moves comments, and changes the
indentation of lists. The lines that differ between what yq writes with and without the
change are the change itself. Only those go into the text of the file.
"""

from __future__ import annotations

from difflib import SequenceMatcher
from itertools import chain
from typing import TYPE_CHECKING

from mcp_json_yaml_toml.backends.base import FormatType, YQExecutionError
from mcp_json_yaml_toml.backends.yq_process import run_yq

if TYPE_CHECKING:
    from collections.abc import Iterator

__all__ = ["keep_layout"]

# Comparing twice as many lines at once takes four times as long
CHUNK_LINES = 1000


def squeezed(line: str) -> str:
    """Get a line without the spaces that yq can change."""
    return "".join(line.split())


def changed_ranges(
    old: list[str], new: list[str]
) -> Iterator[tuple[int, int, int, int]]:
    """Find the ranges of lines that differ between two texts.

    Yields:
        The start and end of each range in the old and in the new lines.
    """
    first = 0
    while first < min(len(old), len(new)) and old[first] == new[first]:
        first += 1
    end = 0
    while end < min(len(old), len(new)) - first and old[-1 - end] == new[-1 - end]:
        end += 1
    a = b = first
    old_end, new_end = len(old) - end, len(new) - end
    size = CHUNK_LINES
    while a < old_end or b < new_end:
        old_stop, new_stop = min(a + size, old_end), min(b + size, new_end)
        is_last = (old_stop, new_stop) == (old_end, new_end)
        matcher = SequenceMatcher(
            None, old[a:old_stop], new[b:new_stop], autojunk=False
        )
        codes = matcher.get_opcodes()
        if not is_last and codes[-1][0] != "equal":
            # The rest of this change can be in the next chunk
            codes.pop()
        if not codes:
            size *= 2
            continue
        for tag, i, i_end, j, j_end in codes:
            if tag != "equal":
                yield a + i, a + i_end, b + j, b + j_end
        a, b = a + codes[-1][2], b + codes[-1][4]
        size = CHUNK_LINES


def find_lines(written: list[str], original: list[str]) -> dict[int, int]:
    """Find the original line of each line that yq wrote without a change.

    Lines that yq wrote in another way, such as wrapped text, have none.
    """
    kept = [i for i, line in enumerate(original) if line.strip()]
    wrote = [i for i, line in enumerate(written) if line.strip()]
    places: dict[int, int] = {}
    done = shift = 0
    ranges = changed_ranges(
        [squeezed(original[i]) for i in kept], [squeezed(written[i]) for i in wrote]
    )
    for _, old_end, start, end in (*ranges, (0, 0, len(wrote), 0)):
        places |= {wrote[i]: kept[i + shift] for i in range(done, start)}
        done = end
        shift = old_end - end
    return places


def indentation(line: str) -> int:
    """Count the spaces at the start of a line."""
    return len(line) - len(line.lstrip(" "))


def find_shift(
    line: str,
    position: int,
    written: list[str],
    original: list[str],
    places: dict[int, int],
) -> int:
    """Get how much deeper the original has what yq wrote at the depth of a new line."""
    depth = indentation(line)
    before = range(position - 1, -1, -1)
    for near in chain(before, range(position, len(written))):
        if near in places and indentation(written[near]) == depth:
            return indentation(original[places[near]]) - depth
    return 0


def indented(line: str, shift: int) -> str:
    """Move a line to the right, or to the left if the shift is negative."""
    if not line.strip():
        return line
    return " " * shift + line if shift >= 0 else line[min(-shift, indentation(line)) :]


def written_by_yq(text: str) -> str:
    """Get YAML text the way that yq writes it.

    Raises:
        YQExecutionError: If it is not valid YAML.
    """
    return run_yq(
        ".",
        input_data=text,
        input_file=None,
        input_format=FormatType.YAML,
        output_format=FormatType.YAML,
        has_file_content=True,
    ).stdout


def keep_layout(original: str, edited: str) -> str:
    """Get an edited text with the layout that the original has.

    Args:
        original: The YAML text before the change.
        edited: What yq wrote for the changed data.

    Returns:
        The original with the changed lines in it. If yq does not write that in
        the same way as the edited text, the edited text.
    """
    if not original.strip():
        return edited
    try:
        written = written_by_yq(original).splitlines(keepends=True)
    except YQExecutionError:
        return edited
    lines = original.splitlines(keepends=True)
    if not lines[-1].endswith("\n"):
        lines[-1] += "\n"
    places = find_lines(written, lines)
    new = edited.splitlines(keepends=True)
    result: list[str] = []
    done = 0
    for old_start, old_end, new_start, new_end in changed_ranges(written, new):
        old = [i for i in range(old_start, old_end) if written[i].strip()]
        # New lines come right after the line before them
        above = next((i for i in range(old_start)[::-1] if written[i].strip()), None)
        needed = old if old or above is None else [above]
        if not all(i in places for i in needed):
            return edited
        start = 0
        if needed:
            start = places[needed[0]] + (not old)
        result += lines[done:start]
        added = new[new_start:new_end]
        first = next((line for line in added if line.strip()), "")
        shift = find_shift(first, old_start, written, lines, places)
        result += [indented(line, shift) for line in added]
        done = places[old[-1]] + 1 if old else start
    result += lines[done:]
    merged = "".join(result)
    if not original.endswith("\n"):
        merged = merged.removesuffix("\n")
    try:
        is_same = written_by_yq(merged) == written_by_yq(edited)
    except YQExecutionError:
        return edited
    return merged if is_same else edited
