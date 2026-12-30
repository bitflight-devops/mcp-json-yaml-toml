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
from mcp_json_yaml_toml.json_integers import first_long_integer, shorten_digits
from mcp_json_yaml_toml.json_lookup import LOOKUP_FORMATS, plain_path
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

    JSON with an integer above 2^53 is also returned as text, because a client can round
    that integer in data.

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
        digits = first_long_integer(text) if output_format == FormatType.JSON else None
        advisory = None
        if digits:
            advisory = (
                "The result is JSON text, because some clients round an integer above"
                f" 2^53, such as {shorten_digits(digits)}."
            )
        return DataResponse(
            success=True,
            result=text if digits else result,
            format=format_name,
            file=str(path),
            advisory=advisory,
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
        output_format=output_format,
    )
    if result.rounded:
        digits = shorten_digits(result.rounded)
        note += f" yq may have rounded the integer {digits} here. "
        if output_format in LOOKUP_FORMATS and plain_path(expression):
            note += (
                "Only yq can answer this path on this file, for example because an"
                " object has the same key twice."
            )
        else:
            note += (
                "A plain path, such as .items[].id, returns it exactly in JSON and"
                " JSON Lines output."
            )
    return result, note.strip()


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
    faults = yaml_key_faults(path, input_format, used_format, cursor, document_index)
    if faults:
        response.advisory = f"{faults} {response.advisory or ''}".rstrip()
    return response


# The check is a second yq pass over the whole file, so it always costs more than a
# query of one key. Measured: 13 ms for 6 KB, 65 ms for 64 KB, 96 ms for 100 KB,
# 213 ms for 256 KB, 1.0 s for 1 MB, 13 s for 16 MB, against 6 ms for 6 KB and 1.7 s
# for 16 MB for the query. This limit keeps the check under about a tenth of a
# second. A larger file is not checked.
MAX_KEY_CHECK_BYTES = 100_000


def yaml_key_faults(
    path: Path,
    input_format: FormatType,
    used_format: FormatType,
    cursor: str | None,
    document_index: int | None,
) -> str | None:
    """Say how the JSON of a YAML file holds its keys differently from the file.

    Only a JSON result drops such a key, so only a JSON result is checked, and only
    on its first page. A later page of the same result says nothing about the keys.
    """
    if (
        input_format != FormatType.YAML
        or used_format != FormatType.JSON
        or cursor is not None
    ):
        return None
    try:
        if path.stat().st_size > MAX_KEY_CHECK_BYTES:
            return None
        return describe_key_faults(path, document_index)
    except (YQExecutionError, OSError) as e:
        return f"The keys of the file could not be checked: {e}"
