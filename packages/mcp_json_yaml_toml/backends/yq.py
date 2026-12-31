"""Query execution backend for yq.

``execute_yq`` runs yq against JSON, YAML, TOML, or XML and covers for what yq
gets wrong with TOML: its reader refuses some valid files and loses values of others,
and its writer loses or corrupts some values.
"""

from __future__ import annotations

import contextlib
import tomllib
from datetime import datetime, time
from pathlib import Path
from typing import TYPE_CHECKING, Any

from mcp_json_yaml_toml.backends.base import (
    FormatType,
    TOMLOutputError,
    YQExecutionError,
    YQResult,
)
from mcp_json_yaml_toml.backends.yq_process import (
    parse_json_output,
    parse_yq_error,
    run_yq,
)
from mcp_json_yaml_toml.json_text import decode_json_values, without_comments
from mcp_json_yaml_toml.toml_utils import dump_toml, load_toml, to_toml_value
from mcp_json_yaml_toml.yaml_utils import (
    PLAIN_STYLE,
    Tags,
    check_aliases,
    closes_a_bracket_too_early,
    dump_yaml,
    load_yaml_documents,
    rewrite_not_finite,
    write_flow,
)

if TYPE_CHECKING:
    from collections.abc import Callable

# The check is a second yq pass over the whole file, and its cost grows faster than that of a query.
# Measured for a query of one key, without and with the check: 0.1 s and 1.8 s for
# 0.7 MB, 0.75 s and 11.8 s for 8.4 MB, 1.75 s and over 30 s for 28.6 MB. Aliases that
# multiply need only a few hundred bytes. A larger file is not checked.
MAX_ALIAS_CHECK_BYTES = 1_000_000


def validate_execute_args(
    input_data: str | None, input_file: Path | str | None, null_input: bool
) -> None:
    """Validate arguments for execute_yq.

    Raises:
        ValueError: If arguments are invalid
    """
    if input_data is not None and input_file is not None:
        raise ValueError("Cannot specify both input_data and input_file")

    if null_input and (input_data is not None or input_file is not None):
        raise ValueError("null_input cannot be used with input_data or input_file")


def read_input(
    input_data: str | None, input_file: Path | str | None, input_format: FormatType
) -> str:
    """Return the input text from whichever source was given.

    TOML keeps its line breaks, because a lone carriage return is a fault there.

    Raises:
        YQExecutionError: If the file cannot be read or is not UTF-8 text.
    """
    if input_file is None:
        return input_data or ""
    try:
        line_breaks = "" if input_format == FormatType.TOML else None
        with Path(input_file).open(encoding="utf-8", newline=line_breaks) as file:
            return file.read()
    except OSError as e:
        raise YQExecutionError(str(e), stderr=str(e), returncode=1) from e
    except UnicodeDecodeError as e:
        raise YQExecutionError(
            f"The file is not UTF-8 text (byte {e.start})", stderr=str(e), returncode=1
        ) from e


def parse_whole_input(text: str, input_format: FormatType) -> list[Any]:
    """Parse JSON, YAML, or TOML text directly, which keeps every type exact.

    Raises:
        YQExecutionError: If the text cannot be parsed.
    """
    try:
        if input_format == FormatType.TOML:
            return [load_toml(text)]
        if input_format == FormatType.YAML:
            return load_yaml_documents(text)
        try:
            return decode_json_values(text)
        except ValueError:
            return decode_json_values(without_comments(text))
    except RecursionError as e:
        raise nested_too_deeply(input_format) from e
    except ValueError as e:
        raise YQExecutionError(
            f"Invalid {input_format.upper()}: {e}", stderr=str(e), returncode=1
        ) from e


def nested_too_deeply(input_format: FormatType) -> YQExecutionError:
    message = f"The {input_format.upper()} is nested too deeply to read"
    return YQExecutionError(message, stderr=message, returncode=1)


def toml_as_yaml(text: str, write: Callable[[Any, Tags], str], tags: Tags) -> str:
    """Rewrite TOML as YAML, because yq loses values when it reads TOML.

    A key with ``*`` or ``?`` replaces the values of the keys that it matches, and of the
    keys ``a.b`` and ``a.c`` in an inline table only the last one stays.

    Raises:
        YQExecutionError: If the text is not TOML, or has an integer above 64 bits.
    """
    [data] = parse_whole_input(text, FormatType.TOML)
    try:
        return write(to_toml_value(data), tags)
    except RecursionError as e:
        raise nested_too_deeply(FormatType.TOML) from e
    except ValueError as e:
        raise YQExecutionError(str(e), stderr=str(e), returncode=1) from e


def evaluate_to_python(
    expression: str,
    *,
    input_data: str | None,
    input_file: Path | str | None,
    input_format: FormatType,
) -> tuple[list[Any], str | None]:
    """Evaluate an expression and return each result as typed Python data.

    The second item is an integer that yq rounded, if it did.

    Raises:
        YQExecutionError: If yq fails or its output cannot be parsed.
    """
    if expression == "." and input_format in {FormatType.JSON, FormatType.YAML}:
        text = read_input(input_data, input_file, input_format)
        return parse_whole_input(text, input_format), None

    if input_format == FormatType.YAML:
        text = read_input(input_data, input_file, input_format)
        return load_yaml_documents(text, expression), None
    result = run_yq(
        expression,
        input_data=input_data,
        input_file=input_file,
        input_format=input_format,
        output_format=FormatType.JSON,
    )
    return decode_json_values(result.stdout), result.rounded


def single_table(values: list[Any]) -> dict[Any, Any] | None:
    """Return the table a query produced, or None if it produced only scalars.

    Raises:
        TOMLOutputError: If the results are not one table.
    """
    if not any(isinstance(value, dict | list) for value in values):
        return None
    if len(values) > 1:
        raise TOMLOutputError(
            f"TOML output needs a single table, but there are {len(values)} results"
        )
    if not isinstance(values[0], dict):
        raise TOMLOutputError("TOML output needs a table at the top level")
    return values[0]


def is_same_toml(one: Any, other: Any) -> bool:
    """Compare TOML data by type and value, because Python takes 1 as equal to true.

    It also takes two dates with other offsets as equal if they are the same moment.
    """
    if type(one) is not type(other):
        return False
    match one:
        case dict():
            return one.keys() == other.keys() and all(
                is_same_toml(value, other[key]) for key, value in one.items()
            )
        case list():
            return len(one) == len(other) and all(map(is_same_toml, one, other))
        case datetime() | time():
            return one.isoformat() == other.isoformat()
        case _:
            return one == other


def yq_reading(expression: str, toml_text: str) -> str:
    """Return the TOML that yq gives if it reads the file itself, or an empty text.

    It has the comments and the notation of the file, but some values can be wrong.

    Raises:
        YQExecutionError: If yq cannot run, or takes too long. The result would have no
            comments then, on a slow computer only.
    """
    try:
        return run_yq(
            expression,
            input_data=toml_text,
            input_file=None,
            input_format=FormatType.TOML,
            output_format=FormatType.TOML,
        ).stdout
    except YQExecutionError as e:
        if e.returncode < 0:
            raise
        return ""


def with_toml_notation(
    lines: list[str], values: list[Any], expression: str, toml_text: str
) -> list[str]:
    """Write each number in the results as the TOML file does, such as ``0o755``.

    A number stays as it is if yq reads another value from the file.
    """
    native = yq_reading(expression, toml_text).split("\n")
    numbers: list[float | None] = []
    for value in values:
        if isinstance(value, int | float):
            numbers.append(value)
        else:
            numbers += [None] * len(str(value).split("\n"))
    numbers.append(None)  # after the last line break
    if len(lines) == len(numbers) == len(native):
        return [
            written
            if number is not None
            # Each run of an expression such as shuffle has another order
            and is_toml_number(line, number)
            and is_toml_number(written, number)
            else line
            for line, number, written in zip(lines, numbers, native, strict=True)
        ]
    return lines


def is_toml_number(text: str, number: float) -> bool:
    """Tell whether text is this number and nothing else, such as a comment."""
    if "#" in text:
        return False
    try:
        return is_same_toml(tomllib.loads(f"number = {text}")["number"], number)
    except tomllib.TOMLDecodeError:
        return False


def query_as_toml(
    expression: str,
    *,
    input_data: str | None,
    input_file: Path | str | None,
    input_format: FormatType,
) -> YQResult:
    """Evaluate an expression and return its result as TOML.

    A scalar result is returned as plain text, as yq does. A whole TOML file is
    returned unchanged.

    Raises:
        TOMLOutputError: If TOML cannot represent the result.
        YQExecutionError: If yq fails.
    """
    toml_text = None
    yaml_expression = expression
    if input_format == FormatType.TOML:
        toml_text = read_input(input_data, input_file, input_format)
        if expression == ".":
            parse_whole_input(toml_text, input_format)
            return YQResult(stdout=toml_text)
        # load_yaml_documents loses dates in the one-line text of write_flow (issue 275)
        tags = Tags(times=True, not_finite=True)
        input_data = toml_as_yaml(toml_text, dump_yaml, tags)
        yaml_expression = rewrite_not_finite(expression, FormatType.TOML)
        input_file, input_format = None, FormatType.YAML

    values, rounded = evaluate_to_python(
        yaml_expression,
        input_data=input_data,
        input_file=input_file,
        input_format=input_format,
    )
    table = single_table(values)
    if table is None:
        result = run_yq(
            yaml_expression,
            input_data=input_data,
            input_file=input_file,
            input_format=input_format,
            output_format=FormatType.TOML,
        )
        if toml_text is None or not any(isinstance(v, int | float) for v in values):
            return result
        lines = with_toml_notation(
            result.stdout.split("\n"), values, expression, toml_text
        )
        return YQResult(stdout="\n".join(lines))
    try:
        content = dump_toml(table)
    except (TypeError, ValueError) as e:
        raise TOMLOutputError(str(e)) from e
    if toml_text is not None:
        # yq keeps comments, so prefer its output when it holds the same data.
        native = yq_reading(expression, toml_text)
        with contextlib.suppress(tomllib.TOMLDecodeError, RecursionError):
            if is_same_toml(tomllib.loads(native), tomllib.loads(content)):
                return YQResult(stdout=native)
    return YQResult(stdout=content, rounded=rounded)


def check_small_input_aliases(
    input_data: str | None, input_file: Path | str | None
) -> None:
    """Refuse aliases that yq cannot expand, unless the input is too large to check.

    yq needs gigabytes of memory for aliases that multiply, and invents data for an
    alias that it cannot resolve.

    Raises:
        YQExecutionError: If the YAML has such an alias, or is not valid.
    """
    source = input_data or "" if input_file is None else Path(input_file)
    size = source.stat().st_size if isinstance(source, Path) else len(source)
    if size <= MAX_ALIAS_CHECK_BYTES:
        check_aliases(source)


def execute_yq(
    expression: str,
    input_data: str | None = None,
    input_file: Path | str | None = None,
    input_format: FormatType = FormatType.YAML,
    output_format: FormatType = FormatType.JSON,
    null_input: bool = False,
) -> YQResult:
    """Execute yq command with the given expression and input.

    Args:
        expression: yq expression to evaluate (e.g., '.name', '.items[]')
        input_data: Input data as string (mutually exclusive with input_file)
        input_file: Path to input file (mutually exclusive with input_data)
        input_format: Format of input data (default: yaml)
        output_format: Format for output (default: json)
        null_input: Don't read input, useful for creating new content

    Returns:
        YQResult object with stdout, stderr, returncode, and parsed data

    Raises:
        YQBinaryNotFoundError: If yq binary cannot be found
        YQExecutionError: If yq execution fails
        TOMLOutputError: If TOML output is requested for data TOML cannot store
        ValueError: If arguments are invalid (e.g., both input_data and input_file)
    """
    validate_execute_args(input_data, input_file, null_input)

    options = ("-n",) if null_input else ()
    if input_format == FormatType.TOML and closes_a_bracket_too_early(expression):
        # yq reports it here. Below, it would stand between brackets that make it valid.
        run_yq(
            expression,
            input_data=None,
            input_file=None,
            input_format=FormatType.YAML,
            output_format=FormatType.YAML,
            options=("-n",),
        )
    if output_format == FormatType.TOML and not options:
        return query_as_toml(
            expression,
            input_data=input_data,
            input_file=input_file,
            input_format=input_format,
        )
    if input_format == FormatType.TOML and not null_input:
        text = read_input(input_data, input_file, input_format)
        tags = Tags(not_finite=True)
        input_data, input_file = toml_as_yaml(text, write_flow, tags), None
        expression = rewrite_not_finite(expression, output_format)
        expression = f"{PLAIN_STYLE} | {expression}"
        input_format = FormatType.YAML
    elif input_format == FormatType.YAML and not null_input:
        check_small_input_aliases(input_data, input_file)
    result = run_yq(
        expression,
        input_data=input_data,
        input_file=input_file,
        input_format=input_format,
        output_format=output_format,
        options=options,
    )
    if output_format == FormatType.JSON:
        result.data = parse_json_output(result.stdout)
    return result


__all__ = ["execute_yq", "parse_yq_error"]
