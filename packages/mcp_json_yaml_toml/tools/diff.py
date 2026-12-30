"""The ``data_diff`` tool -- structured comparison of data files."""

from __future__ import annotations

from typing import Annotated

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
    shorten_digits,
)
from mcp_json_yaml_toml.json_utils import dump_json
from mcp_json_yaml_toml.models.responses import DiffResponse
from mcp_json_yaml_toml.services.diff_operations import (
    build_diff_statistics,
    build_diff_summary,
    compute_diff,
    find_rounded_pair,
)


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

    try:
        result1 = execute_yq(
            ".", input_file=path1, input_format=format1, output_format=FormatType.JSON
        )
        result2 = execute_yq(
            ".", input_file=path2, input_format=format2, output_format=FormatType.JSON
        )
    except YQExecutionError as e:
        raise ToolError(f"Diff failed: {e}") from e

    rounded = [
        f"{shorten_digits(result.rounded)} of {path}"
        for path, result in ((path1, result1), (path2, result2))
        if result.rounded
    ]
    notes = []
    if rounded:
        notes.append(
            f"yq may have rounded the integer {' and '.join(rounded)}, so integers"
            " above 2^53 can look equal or different when they are not."
        )

    diff_dict = compute_diff(result1.data, result2.data, ignore_order=ignore_order)
    has_differences = bool(diff_dict)
    if pair := find_rounded_pair(diff_dict):
        changed, integer = pair
        notes.append(
            f"yq may have rounded the integer {shorten_digits(str(integer))} to a float"
            f" in the other file at {changed}, because 64 bits cannot hold it."
        )
    if digits := first_long_integer(dump_json(diff_dict)):
        diff_dict = long_integers_as_text(diff_dict)
        notes.append(
            f"The differences show integers above 2^53, such as {shorten_digits(digits)}"
            ", as text, because some clients round them."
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
