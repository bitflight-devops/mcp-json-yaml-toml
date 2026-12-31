"""The read path behind the outline of ``data``."""

from __future__ import annotations

from typing import TYPE_CHECKING

from mcp_json_yaml_toml.backends.base import FormatType
from mcp_json_yaml_toml.backends.yq import execute_yq
from mcp_json_yaml_toml.formats.json_lines import read_json_lines
from mcp_json_yaml_toml.json_integers import shorten_digits
from mcp_json_yaml_toml.json_utils import dump_json

if TYPE_CHECKING:
    from pathlib import Path

    from mcp_json_yaml_toml.backends.base import YQResult

__all__ = ["execute_on_file"]


def execute_on_file(
    path: Path, expression: str, input_format: FormatType
) -> tuple[YQResult, str]:
    """Evaluate a yq expression on a file, without any JSON Lines that are not JSON.

    Returns:
        The result, and a note on lines that were left out and on a rounded integer.

    Raises:
        YQExecutionError: If the expression fails.
    """
    note = ""
    records = None
    if input_format == FormatType.JSONL:
        # yq also accepts two values on one line, or a value on two lines
        content = read_json_lines(path)
        if content.bad_lines:
            note = content.left_out
            records = "\n".join(dump_json(r.value) for r in content.records)
    result = execute_yq(
        expression,
        input_data=records,
        input_file=path if records is None else None,
        input_format=input_format,
    )
    if result.rounded:
        digits = shorten_digits(result.rounded)
        note += (
            f" yq may have rounded the integer {digits} here. Only yq can read this path"
            " in this file, for example because an object has the same key twice."
        )
    return result, note.strip()
