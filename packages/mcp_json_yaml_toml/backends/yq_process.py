"""Running the yq binary and reading its output."""

from __future__ import annotations

import contextlib
import json
import subprocess
import tempfile
from pathlib import Path
from typing import TYPE_CHECKING, Any

from mcp_json_yaml_toml.backends.base import FormatType, YQExecutionError, YQResult
from mcp_json_yaml_toml.backends.binary_manager import get_yq_binary_path
from mcp_json_yaml_toml.json_integers import first_long_integer
from mcp_json_yaml_toml.json_lookup import look_up_path
from mcp_json_yaml_toml.json_text import decode_json_values, without_comments
from mcp_json_yaml_toml.telemetry import get_tracer

if TYPE_CHECKING:
    from collections.abc import Generator

# Windows limits a whole command line to 32,767 characters, and Linux limits one
# argument to 128 KiB.
MAX_ARGUMENT_CHARS = 16_000

# yq's default lets a merge key replace a value the mapping sets itself.
SPEC_MERGE = "--yaml-fix-merge-anchor-to-spec"

# yq reads one JSON value after the other, and writes each on one line without indent
OUTPUT_ARGUMENTS = {FormatType.JSONL: ("-o", FormatType.JSON, "--indent", "0")}


def parse_yq_error(stderr: str) -> str:
    """Parse yq error message into AI-friendly format.

    Args:
        stderr: Raw stderr output from yq

    Returns:
        Cleaned, human-readable error message
    """
    if not stderr:
        return "Unknown error (no stderr output)"

    lines = stderr.strip().split("\n")

    error_lines = [line for line in lines if line.strip()]

    if not error_lines:
        return "Unknown error (empty stderr)"

    main_error = error_lines[0]

    main_error = main_error.removeprefix("Error: ")

    if len(error_lines) > 1:
        context = " | ".join(error_lines[1:3])
        return f"{main_error} ({context})"

    return main_error


def run_yq_subprocess(
    cmd: list[str], input_data: str | None
) -> subprocess.CompletedProcess[bytes]:
    """Run yq subprocess with error handling.

    Raises:
        YQExecutionError: If execution fails
    """
    try:
        return subprocess.run(
            cmd,
            input=input_data.encode("utf-8") if input_data is not None else None,
            capture_output=True,
            check=False,
            timeout=30,
        )
    except subprocess.TimeoutExpired as e:
        raise YQExecutionError(
            "yq command timed out after 30 seconds", stderr=str(e), returncode=-1
        ) from e
    except OSError as e:
        raise YQExecutionError(
            f"Failed to execute yq binary: {e}", stderr=str(e), returncode=-1
        ) from e


def parse_json_output(stdout: str) -> Any:
    """Parse yq's JSON output. Several results become a list.

    Returns:
        The parsed value, or None when there is no output.

    Raises:
        YQExecutionError: If the output is not JSON.
    """
    try:
        values = decode_json_values(stdout)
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
def expression_arguments(expression: str) -> Generator[list[str]]:
    """Yield the arguments that pass the expression to yq.

    Without a flag, yq opens a file that has the same name as the expression, and
    reads an expression that starts with ``-`` as an option.

    A long expression is passed in a temporary file. So is one with a NUL character, which no argument can hold.
    """
    if len(expression) <= MAX_ARGUMENT_CHARS and "\0" not in expression:
        yield ["--expression", expression]
        return
    with tempfile.TemporaryDirectory(prefix="mcp-yq-") as directory:
        expression_file = Path(directory) / "expression.yq"
        expression_file.write_text(expression, encoding="utf-8")
        yield ["--from-file", str(expression_file)]


def run_yq(
    expression: str,
    *,
    input_data: str | None,
    input_file: Path | str | None,
    input_format: FormatType,
    output_format: FormatType,
    options: tuple[str, ...] = (),
) -> YQResult:
    """Run an expression on input and return the raw output.

    A plain path on JSON is answered without yq, which keeps every integer of the file
    exact. Any other expression goes to yq, and the result then names the first integer
    above 2^53 that the file holds, because yq rounds it.

    Raises:
        YQBinaryNotFoundError: If yq binary cannot be found
        YQExecutionError: If yq execution fails
    """
    rounded = None
    if not options and input_format in {FormatType.JSON, FormatType.JSONL}:
        text = input_data
        # A pipe can be read only once, and only yq has a time limit
        if input_file is not None and Path(input_file).is_file():
            # A file yq cannot read either is left to yq, so that it names the file
            with contextlib.suppress(OSError):
                text = Path(input_file).read_text("utf-8", errors="replace")
        if text is not None:
            found = look_up_path(expression, text, output_format)
            if found is not None:
                return YQResult(stdout=found)
            rounded = first_long_integer(text)
    result = run_yq_once(
        expression,
        input_data=input_data,
        input_file=input_file,
        input_format=input_format,
        output_format=output_format,
        options=options,
    )
    result.rounded = rounded
    return result


def run_yq_once(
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
        expression_arguments(expression) as expression_args,
        get_tracer().start_as_current_span("yq.execute") as span,
    ):
        span.set_attribute("yq.expression", expression)
        span.set_attribute("yq.input_format", str(input_format))
        span.set_attribute("yq.output_format", str(output_format))

        command = [str(binary_path), SPEC_MERGE, *options]
        if "-n" not in options:
            is_lines = input_format == FormatType.JSONL
            command.extend(["-p", FormatType.JSON if is_lines else input_format])
        command.extend(OUTPUT_ARGUMENTS.get(output_format, ("-o", output_format)))
        command.extend(expression_args)
        if input_file is not None:
            command.append(str(input_file))
        result = run_yq_subprocess(command, input_data)
        if result.returncode != 0 and input_format == FormatType.JSON and not options:
            # Only now, because looking for comments in a large file takes long
            text = input_data or ""
            if input_file is not None:
                with contextlib.suppress(OSError):
                    text = Path(input_file).read_text("utf-8", errors="replace")
            plain = without_comments(text)
            if plain != text:
                command = command[:-1] if input_file is not None else command
                result = run_yq_subprocess(command, plain)

        stdout = result.stdout.decode("utf-8")
        # An error names the file, and a name on Linux can be any bytes
        stderr = result.stderr.decode("utf-8", errors="replace")
        span.set_attribute("yq.returncode", result.returncode)
        if result.returncode != 0:
            raise YQExecutionError(
                f"yq command failed: {parse_yq_error(stderr)}",
                stderr=stderr,
                returncode=result.returncode,
            )
    return YQResult(stdout=stdout, stderr=stderr, returncode=result.returncode)


__all__ = ["parse_json_output", "parse_yq_error", "run_yq"]
