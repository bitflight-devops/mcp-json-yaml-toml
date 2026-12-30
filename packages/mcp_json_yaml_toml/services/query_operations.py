"""The read path behind ``data_query`` and ``data``."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from fastmcp.exceptions import ToolError

from mcp_json_yaml_toml.backends.base import FormatType, YQExecutionError
from mcp_json_yaml_toml.backends.yq import execute_yq
from mcp_json_yaml_toml.config import validate_format
from mcp_json_yaml_toml.formats.base import (
    check_input_file,
    should_fallback_toml_to_json,
    wrap_expression_for_document,
)
from mcp_json_yaml_toml.formats.json_lines import read_json_lines
from mcp_json_yaml_toml.json_utils import dump_json
from mcp_json_yaml_toml.models.responses import DataResponse
from mcp_json_yaml_toml.services.pagination import (
    PAGE_SIZE_CHARS,
    get_pagination_hint,
    paginate_result,
)
from mcp_json_yaml_toml.yaml_utils import describe_key_faults

if TYPE_CHECKING:
    from pathlib import Path

    from mcp_json_yaml_toml.backends.base import YQResult

__all__ = ["build_data_response", "execute_on_file", "query_file"]


def build_data_response(
    result: Any,
    output_format: FormatType | None,
    path: Path,
    cursor: str | None,
    hint: str | None = None,
) -> DataResponse:
    """Return a result whole, or one page of its text if it is long.

    Args:
        result: Text in the output format, or the data itself for JSON.
        output_format: Format of the result, or None for plain text.
        path: File the result came from.
        cursor: Position of the page, from the previous response.
        hint: Advice on how to ask for less, added when there are many pages.

    Raises:
        ToolError: If the cursor is invalid.
    """
    text = dump_json(result, indent=2) if output_format == FormatType.JSON else result
    format_name = output_format or "text"
    if len(text) <= PAGE_SIZE_CHARS and cursor is None:
        return DataResponse(
            success=True, result=result, format=format_name, file=str(path)
        )

    page = paginate_result(text, cursor, advisory_hint=hint)
    return DataResponse(
        success=True,
        result=page["data"],
        format=format_name,
        file=str(path),
        paginated=True,
        nextCursor=page.get("nextCursor"),
        advisory=page.get("advisory"),
    )


def execute_on_file(
    path: Path, expression: str, input_format: FormatType, output_format: FormatType
) -> tuple[YQResult, str]:
    """Evaluate a yq expression on a file, without any JSON Lines that are not JSON.

    Returns:
        The result, and a note on the lines that were left out, if any.

    Raises:
        YQExecutionError: If the expression fails.
    """
    if input_format == FormatType.JSONL:
        # yq also accepts two values on one line, or a value on two lines
        content = read_json_lines(path)
        if content.bad_lines:
            result = execute_yq(
                expression,
                input_data="\n".join(dump_json(r.value) for r in content.records),
                input_format=input_format,
                output_format=output_format,
            )
            return result, content.left_out
    result = execute_yq(
        expression,
        input_file=path,
        input_format=input_format,
        output_format=output_format,
    )
    return result, ""


def evaluate(
    path: Path,
    expression: str,
    input_format: FormatType,
    output_format: FormatType | None,
) -> tuple[YQResult, FormatType, str]:
    """Evaluate a yq expression, and return the result with the format it is in.

    The last item is the note on lines that were left out.

    Raises:
        YQExecutionError: If the expression fails.
    """
    used_format = output_format or input_format
    try:
        result, left_out = execute_on_file(path, expression, input_format, used_format)
    except YQExecutionError as e:
        if not should_fallback_toml_to_json(
            e, output_format_explicit=output_format is not None
        ):
            raise
        return evaluate(path, expression, input_format, FormatType.JSON)
    return result, used_format, left_out


def query_file(
    path: Path,
    expression: str,
    *,
    output_format: str | None = None,
    cursor: str | None = None,
    document_index: int | None = None,
) -> DataResponse:
    """Evaluate a yq expression on a file, without changing the file.

    Without an output format, the result is in the format of the file. It is JSON
    instead if the file is TOML and TOML cannot hold the result.

    Raises:
        ToolError: If the file cannot be read or the expression fails.
    """
    input_format, document_index = check_input_file(path, document_index)
    try:
        result, used_format, left_out = evaluate(
            path,
            wrap_expression_for_document(expression, document_index),
            input_format,
            validate_format(output_format) if output_format else None,
        )
    except YQExecutionError as e:
        raise ToolError(f"Query failed: {e}") from e

    hint = get_pagination_hint(result.data)
    if used_format == FormatType.JSONL:
        count = result.stdout.count("\n")
        hint = f"There are {count:,} results, one on each line."
    elif input_format == FormatType.JSONL:
        hint = "The expression runs on each line of the file by itself."
    response = build_data_response(
        result.data if used_format == FormatType.JSON else result.stdout,
        used_format,
        path,
        cursor,
        hint,
    )
    if left_out:
        response.advisory = f"{left_out} {response.advisory or ''}".rstrip()
    faults = yaml_key_faults(path, input_format, cursor)
    if faults:
        response.advisory = f"{faults} {response.advisory or ''}".rstrip()
    return response


def yaml_key_faults(
    path: Path, input_format: FormatType, cursor: str | None
) -> str | None:
    """Say how yq read the keys of a YAML file differently from the file itself.

    The check runs yq again, which costs about as much as the query on a large
    file, so it only runs for the first page. A later page of the same result says
    nothing about the keys.
    """
    if input_format != FormatType.YAML or cursor is not None:
        return None
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
        return describe_key_faults(text)
    except (YQExecutionError, OSError) as e:
        return f"The keys of the file could not be checked: {e}"
