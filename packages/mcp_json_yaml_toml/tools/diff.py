"""The ``data_diff`` tool -- structured comparison of data files."""

from __future__ import annotations

from typing import TYPE_CHECKING, Annotated

from fastmcp.exceptions import ToolError
from fastmcp.tools import tool
from pydantic import Field

from mcp_json_yaml_toml.backends.base import FormatType, YQExecutionError
from mcp_json_yaml_toml.backends.yq import execute_yq
from mcp_json_yaml_toml.formats.base import (
    check_single_document_file,
    resolve_file_path,
)
from mcp_json_yaml_toml.json_integers import (
    first_long_integer,
    long_integers_as_text,
    rounded_integer,
    shorten_digits,
)
from mcp_json_yaml_toml.json_utils import dump_json
from mcp_json_yaml_toml.models.responses import DiffResponse
from mcp_json_yaml_toml.services.diff_operations import (
    build_diff_statistics,
    build_diff_summary,
    compute_diff,
)

if TYPE_CHECKING:
    from pathlib import Path

    from mcp_json_yaml_toml.backends.base import YQResult


def read_file(path: Path, file_format: FormatType) -> YQResult:
    """Read the data of one of the two files.

    Raises:
        ToolError: If the file cannot be read. The message names the file.
    """
    try:
        return execute_yq(
            ".",
            input_file=path,
            input_format=file_format,
            output_format=FormatType.JSON,
        )
    except YQExecutionError as e:
        raise ToolError(f"Diff failed: cannot read {path}: {e}") from e


@tool(
    timeout=60.0,
    annotations={
        "readOnlyHint": True,
        "destructiveHint": False,
        "idempotentHint": True,
        "openWorldHint": False,
    },
)
def data_diff(
    file_path1: Annotated[str, Field(description="Path to first file (base)")],
    file_path2: Annotated[str, Field(description="Path to second file (comparison)")],
    ignore_order: Annotated[
        bool, Field(description="Ignore list/array ordering in comparison")
    ] = False,
) -> DiffResponse:
    """Compare two data files and return structured differences.

    Performs a deep comparison of two data files (JSON, YAML, TOML)
    and returns a structured diff with statistics and a human-readable summary.
    Supports cross-format comparison (e.g. JSON vs YAML).

    Output contract: Returns DiffResponse with has_differences, differences dict,
    statistics, summary, and an advisory about long integers, if there are any.
    Side effects: None (read-only).
    Failure modes: ToolError if files not found or formats disabled.
    """
    path1 = resolve_file_path(file_path1)
    path2 = resolve_file_path(file_path2)

    format1 = check_single_document_file(path1)
    format2 = check_single_document_file(path2)

    result1, result2 = read_file(path1, format1), read_file(path2, format2)

    rounded = []
    for path, file_format, result in (
        (path1, format1, result1),
        (path2, format2, result2),
    ):
        digits = result.rounded
        if file_format == FormatType.YAML:
            # Without the zero bytes, the digits in UTF-16 are the same as in UTF-8
            text = path.read_bytes().replace(b"\0", b"").decode(errors="replace")
            digits = rounded_integer(text, result.data)
        if digits:
            rounded.append(f"{shorten_digits(digits)} of {path}")
    notes = []
    if rounded:
        notes.append(
            f"yq may have rounded the integer {' and '.join(rounded)}, so integers"
            " above 2^53 can look equal or different when they are not."
        )

    try:
        diff_dict = compute_diff(result1.data, result2.data, ignore_order=ignore_order)
    except OverflowError as e:
        raise ToolError(
            "Diff failed: a file has an integer of more than 308 digits, which can only"
            " be compared without ignore_order."
        ) from e
    has_differences = bool(diff_dict)
    if digits := first_long_integer(dump_json(diff_dict)):
        diff_dict = long_integers_as_text(diff_dict)
        notes.append(
            f"The differences show integers above 2^53, such as {shorten_digits(digits)}"
            ', as text with "(integer)" after it, because some clients round them.'
        )

    stats = build_diff_statistics(diff_dict) if has_differences else {}
    summary = build_diff_summary(stats, has_differences=has_differences)

    return DiffResponse(
        success=True,
        file1=str(path1),
        file2=str(path2),
        file1_format=format1.value,
        file2_format=format2.value,
        has_differences=has_differences,
        summary=summary,
        differences=diff_dict if has_differences else None,
        statistics=stats if has_differences else None,
        advisory=" ".join(notes) or None,
    )
