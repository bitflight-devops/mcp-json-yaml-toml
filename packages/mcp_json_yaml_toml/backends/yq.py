"""Query execution backend for yq.

``execute_yq`` runs yq against JSON, YAML, TOML, or XML and covers for what yq
gets wrong with TOML: it cannot read local dates and times, and its TOML writer
loses or corrupts some values.
"""

from __future__ import annotations

import contextlib
import datetime
import json
import subprocess
import tempfile
import tomllib
from io import StringIO
from pathlib import Path
from typing import TYPE_CHECKING, Any

from ruamel.yaml import YAML
from ruamel.yaml.error import YAMLError
from ruamel.yaml.representer import SafeRepresenter

from mcp_json_yaml_toml.backends.base import (
    FormatType,
    TOMLOutputError,
    YQExecutionError,
    YQResult,
)
from mcp_json_yaml_toml.backends.binary_manager import get_yq_binary_path
from mcp_json_yaml_toml.telemetry import get_tracer
from mcp_json_yaml_toml.toml_utils import dump_toml

if TYPE_CHECKING:
    from collections.abc import Generator

# Windows limits a whole command line to 32,767 characters, and Linux limits one
# argument to 128 KiB. Longer expressions go through a file.
_MAX_ARGUMENT_CHARS = 16_000


def parse_yq_error(stderr: str) -> str:
    """Parse yq error message into AI-friendly format.

    Args:
        stderr: Raw stderr output from yq

    Returns:
        Cleaned, human-readable error message
    """
    if not stderr:
        return "Unknown error (no stderr output)"

    # yq error messages typically start with "Error: "
    lines = stderr.strip().split("\n")

    # Extract the main error message
    error_lines = [line for line in lines if line.strip()]

    if not error_lines:
        return "Unknown error (empty stderr)"

    # Clean up common yq error patterns
    main_error = error_lines[0]

    # Remove "Error: " prefix if present
    main_error = main_error.removeprefix("Error: ")

    # Add context from additional lines if helpful
    if len(error_lines) > 1:
        context = " | ".join(error_lines[1:3])  # Include up to 2 context lines
        return f"{main_error} ({context})"

    return main_error


def _validate_execute_args(
    input_data: str | None,
    input_file: Path | str | None,
    in_place: bool,
    null_input: bool,
) -> None:
    """Validate arguments for execute_yq.

    Args:
        input_data: Input data as string
        input_file: Path to input file
        in_place: Whether to modify file in place
        null_input: Whether to use null input

    Raises:
        ValueError: If arguments are invalid
    """
    if input_data is not None and input_file is not None:
        raise ValueError("Cannot specify both input_data and input_file")

    if in_place and input_file is None:
        raise ValueError("in_place requires input_file to be specified")

    if null_input and (input_data is not None or input_file is not None):
        raise ValueError("null_input cannot be used with input_data or input_file")


def _run_yq_subprocess(
    cmd: list[str], input_data: str | None
) -> subprocess.CompletedProcess[bytes]:
    """Run yq subprocess with error handling.

    Args:
        cmd: Command arguments
        input_data: Input data as string (if any)

    Returns:
        Completed subprocess result

    Raises:
        YQExecutionError: If execution fails
    """
    try:
        return subprocess.run(
            cmd,
            input=input_data.encode("utf-8") if input_data else None,
            capture_output=True,
            check=False,  # We'll handle errors ourselves
            timeout=30,  # 30 second timeout
        )
    except subprocess.TimeoutExpired as e:
        raise YQExecutionError(
            "yq command timed out after 30 seconds", stderr=str(e), returncode=-1
        ) from e
    except OSError as e:
        raise YQExecutionError(
            f"Failed to execute yq binary: {e}", stderr=str(e), returncode=-1
        ) from e


def _decode_json_values(text: str) -> list[Any]:
    """Decode consecutive JSON values, which is how yq prints several results.

    Raises:
        json.JSONDecodeError: If the text is not JSON.
    """
    decoder = json.JSONDecoder()
    values: list[Any] = []
    remaining = text.strip()
    while remaining:
        value, end = decoder.raw_decode(remaining)
        values.append(value)
        remaining = remaining[end:].lstrip()
    return values


def _parse_json_output(stdout: str) -> Any:
    """Parse yq's JSON output. Several results become a list.

    Returns:
        The parsed value, or None when there is no output.

    Raises:
        YQExecutionError: If the output is not JSON.
    """
    try:
        values = _decode_json_values(stdout)
    except json.JSONDecodeError as e:
        raise YQExecutionError(
            f"yq returned output that is not valid JSON: {e}",
            stderr=str(e),
            returncode=0,
        ) from e
    if not values:
        return None
    return values[0] if len(values) == 1 else values


@contextlib.contextmanager
def _expression_arguments(expression: str) -> Generator[list[str]]:
    """Yield the arguments that pass the expression to yq.

    A long expression, such as one that sets a large value, is passed in a
    temporary file.
    """
    if len(expression) <= _MAX_ARGUMENT_CHARS:
        yield [expression]
        return
    with tempfile.TemporaryDirectory(prefix="mcp-yq-") as directory:
        expression_file = Path(directory) / "expression.yq"
        expression_file.write_text(expression, encoding="utf-8")
        yield ["--from-file", str(expression_file)]


def _run_yq(
    expression: str,
    *,
    input_data: str | None,
    input_file: Path | str | None,
    input_format: FormatType,
    output_format: FormatType,
    options: tuple[str, ...] = (),
) -> YQResult:
    """Run yq once and return its raw output.

    Raises:
        YQBinaryNotFoundError: If yq binary cannot be found
        YQExecutionError: If yq execution fails
    """
    binary_path = get_yq_binary_path()
    with (
        _expression_arguments(expression) as expression_arguments,
        get_tracer().start_as_current_span("yq.execute") as span,
    ):
        span.set_attribute("yq.expression", expression)
        span.set_attribute("yq.input_format", str(input_format))
        span.set_attribute("yq.output_format", str(output_format))

        command = [str(binary_path), *options]
        if "-n" not in options:
            command.extend(["-p", input_format])
        command.extend(["-o", output_format, *expression_arguments])
        if input_file is not None:
            command.append(str(input_file))
        result = _run_yq_subprocess(command, input_data)

        stdout = result.stdout.decode("utf-8")
        stderr = result.stderr.decode("utf-8")
        span.set_attribute("yq.returncode", result.returncode)
        if result.returncode != 0:
            raise YQExecutionError(
                f"yq command failed: {parse_yq_error(stderr)}",
                stderr=stderr,
                returncode=result.returncode,
            )
    return YQResult(stdout=stdout, stderr=stderr, returncode=result.returncode)


class _TypedRepresenter(SafeRepresenter):
    """YAML representer that also accepts TOML's local times, as strings."""


_TypedRepresenter.add_representer(
    datetime.time,
    lambda representer, value: representer.represent_str(value.isoformat()),
)


def dump_yaml(data: Any) -> str:
    """Serialize data to YAML, keeping dates and floats typed."""
    yaml = YAML(typ="safe", pure=True)
    yaml.Representer = _TypedRepresenter
    yaml.default_flow_style = False
    yaml.sort_base_mapping_type_on_output = False
    stream = StringIO()
    yaml.dump(data, stream)
    return stream.getvalue()


def _read_input(input_data: str | None, input_file: Path | str | None) -> str:
    """Return the input text from whichever source was given."""
    if input_file is not None:
        return Path(input_file).read_text(encoding="utf-8")
    return input_data or ""


def _parse_whole_input(text: str, input_format: FormatType) -> list[Any]:
    """Parse JSON, YAML, or TOML text directly, which keeps every type exact.

    Raises:
        YQExecutionError: If the text cannot be parsed.
    """
    try:
        if input_format == FormatType.TOML:
            return [tomllib.loads(text)]
        if input_format == FormatType.YAML:
            return list(YAML(typ="safe", pure=True).load_all(text))
        return _decode_json_values(text)
    except (ValueError, YAMLError) as e:
        raise YQExecutionError(
            f"Invalid {input_format.upper()}: {e}", stderr=str(e), returncode=1
        ) from e


def _evaluate(
    expression: str,
    *,
    input_data: str | None,
    input_file: Path | str | None,
    input_format: FormatType,
) -> list[Any]:
    """Evaluate an expression and return each result as typed Python data.

    Raises:
        YQExecutionError: If yq fails or its output cannot be parsed.
    """
    if expression == "." and input_format in {
        FormatType.JSON,
        FormatType.TOML,
        FormatType.YAML,
    }:
        return _parse_whole_input(_read_input(input_data, input_file), input_format)

    # YAML keeps dates and floats that JSON output would lose. JSON input has
    # neither problem, and its strings must not be reinterpreted as YAML.
    through_yaml = input_format in {FormatType.YAML, FormatType.TOML}
    result = _run_yq(
        f"({expression}) | explode(.)" if through_yaml else expression,
        input_data=input_data,
        input_file=input_file,
        input_format=input_format,
        output_format=FormatType.YAML if through_yaml else FormatType.JSON,
        options=("-0",),
    )
    documents = result.stdout.split("\0")[:-1]
    if not through_yaml:
        return [_parse_json_output(document) for document in documents]
    yaml = YAML(typ="safe", pure=True)
    try:
        return [yaml.load(document) for document in documents]
    except YAMLError as e:
        raise YQExecutionError(
            f"Cannot parse query result: {e}", stderr=str(e), returncode=0
        ) from e


def load_documents(path: Path, input_format: FormatType) -> list[Any]:
    """Load each document in a file as Python data, keeping dates typed.

    Raises:
        YQExecutionError: If the file cannot be parsed.
    """
    return _evaluate(".", input_data=None, input_file=path, input_format=input_format)


def _is_unsupported_toml_date(
    error: YQExecutionError, input_format: FormatType
) -> bool:
    """Check whether yq failed because the TOML input has a local date or time."""
    return input_format == FormatType.TOML and "unsupported type Local" in error.stderr


def _single_table(values: list[Any]) -> dict[Any, Any] | None:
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


def _query_as_toml(
    expression: str,
    *,
    input_data: str | None,
    input_file: Path | str | None,
    input_format: FormatType,
) -> YQResult:
    """Evaluate an expression and return its result as TOML.

    A scalar result is returned as plain text, as yq does.

    Raises:
        TOMLOutputError: If TOML cannot represent the result.
        YQExecutionError: If yq fails.
    """
    values = _evaluate(
        expression,
        input_data=input_data,
        input_file=input_file,
        input_format=input_format,
    )
    table = _single_table(values)
    content: str | None = None
    if table is not None:
        try:
            content = dump_toml(table)
        except (TypeError, ValueError) as e:
            raise TOMLOutputError(str(e)) from e
        if input_format != FormatType.TOML:
            return YQResult(stdout=content)

    native = _run_yq(
        expression,
        input_data=input_data,
        input_file=input_file,
        input_format=input_format,
        output_format=FormatType.TOML,
    )
    if content is None:
        return native
    # yq keeps comments, so prefer its output when it holds the same data.
    with contextlib.suppress(tomllib.TOMLDecodeError):
        if tomllib.loads(native.stdout) == tomllib.loads(content):
            return native
    return YQResult(stdout=content)


def execute_yq(
    expression: str,
    input_data: str | None = None,
    input_file: Path | str | None = None,
    input_format: FormatType = FormatType.YAML,
    output_format: FormatType = FormatType.JSON,
    in_place: bool = False,
    null_input: bool = False,
) -> YQResult:
    """Execute yq command with the given expression and input.

    Args:
        expression: yq expression to evaluate (e.g., '.name', '.items[]')
        input_data: Input data as string (mutually exclusive with input_file)
        input_file: Path to input file (mutually exclusive with input_data)
        input_format: Format of input data (default: yaml)
        output_format: Format for output (default: json)
        in_place: Modify file in place (only valid with input_file)
        null_input: Don't read input, useful for creating new content

    Returns:
        YQResult object with stdout, stderr, returncode, and parsed data

    Raises:
        YQBinaryNotFoundError: If yq binary cannot be found
        YQExecutionError: If yq execution fails
        TOMLOutputError: If TOML output is requested for data TOML cannot store
        ValueError: If arguments are invalid (e.g., both input_data and input_file)
    """
    _validate_execute_args(input_data, input_file, in_place, null_input)

    options = (*(("-i",) if in_place else ()), *(("-n",) if null_input else ()))
    try:
        if output_format == FormatType.TOML and not options:
            return _query_as_toml(
                expression,
                input_data=input_data,
                input_file=input_file,
                input_format=input_format,
            )
        result = _run_yq(
            expression,
            input_data=input_data,
            input_file=input_file,
            input_format=input_format,
            output_format=output_format,
            options=options,
        )
    except YQExecutionError as e:
        if in_place or not _is_unsupported_toml_date(e, input_format):
            raise
        return execute_yq(
            expression,
            # YAML can hold the dates, and yq reads them there
            input_data=dump_yaml(tomllib.loads(_read_input(input_data, input_file))),
            input_format=FormatType.YAML,
            output_format=output_format,
        )

    if output_format == FormatType.JSON:
        result.data = _parse_json_output(result.stdout)
    return result


__all__ = ["dump_yaml", "execute_yq", "load_documents", "parse_yq_error"]
