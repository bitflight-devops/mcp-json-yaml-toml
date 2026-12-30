"""Running the yq binary and reading its output."""

from __future__ import annotations

import contextlib
import functools
import json
import os
import re
import subprocess
import tempfile
from pathlib import Path
from typing import TYPE_CHECKING, Any

from mcp_json_yaml_toml.backends.base import FormatType, YQExecutionError, YQResult
from mcp_json_yaml_toml.backends.binary_manager import get_yq_binary_path
from mcp_json_yaml_toml.json_integers import (
    first_long_integer,
    is_path_expression,
    mark_integers,
)
from mcp_json_yaml_toml.json_text import without_comments
from mcp_json_yaml_toml.telemetry import get_tracer

if TYPE_CHECKING:
    from collections.abc import Generator

# Windows limits a whole command line to 32,767 characters, and Linux limits one
# argument to 128 KiB.
MAX_ARGUMENT_CHARS = 16_000

# The exact run and the run on the original file fit in the 60 seconds of a tool
RUN_SECONDS = 30
EXACT_RUN_SECONDS = 20

# Above this, the exact run of an expression that is no path passes EXACT_RUN_SECONDS,
# so its time and memory buy nothing. Measured on four cores with a 19-digit integer
# every 108 characters of JSON: 25 MB took 13 s of the limit, 32 MB took 17 s, and
# 38 MB passed the limit and gave the rounded result after 29 s. The limit keeps room
# for a slower machine.
MAX_EXACT_CHARS = 25_000_000

# yq does not know the name of a file whose text it gets. eval can run an expression
# from the file that asks for it.
NEEDS_FILE = re.compile(r"(?<![.\w\"-])(?:filename|eval)\b")

# A string of an expression can hold those words without asking yq for the file
EXPRESSION_STRING = re.compile(r'"(?:[^"\\]|\\.)*"', re.DOTALL)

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
    cmd: list[str],
    input_data: str | None,
    variables: dict[str, str],
    seconds: int = RUN_SECONDS,
) -> subprocess.CompletedProcess[bytes]:
    """Run yq subprocess with error handling.

    Args:
        cmd: The command.
        input_data: What yq reads.
        variables: Environment variables to add.
        seconds: How long yq can take.

    Raises:
        YQExecutionError: If execution fails
    """
    try:
        return subprocess.run(
            cmd,
            input=input_data.encode("utf-8") if input_data is not None else None,
            capture_output=True,
            check=False,
            timeout=seconds,
            env={**os.environ, **variables},
        )
    except subprocess.TimeoutExpired as e:
        raise YQExecutionError(
            f"yq command timed out after {seconds} seconds",
            stderr=str(e),
            returncode=-1,
        ) from e
    except OSError as e:
        raise YQExecutionError(
            f"Failed to execute yq binary: {e}", stderr=str(e), returncode=-1
        ) from e


def decode_json_values(text: str, decoder: json.JSONDecoder | None = None) -> list[Any]:
    """Decode consecutive JSON values, which is how yq prints several results.

    Args:
        text: The JSON text.
        decoder: Decoder to use in place of the standard one.

    Raises:
        json.JSONDecodeError: If the text is not JSON.
    """
    decoder = decoder or json.JSONDecoder()
    values: list[Any] = []
    text = text.rstrip()
    position = 0
    while position < len(text):
        if text[position].isspace():
            position += 1
            continue
        value, position = decoder.raw_decode(text, position)
        values.append(value)
    return values


# yq reads each of them as U+FFFD, so two different keys can become the same
LONE_SURROGATE = re.compile(r"[\ud800-\udfff]")


def can_repeat_a_key(text: str) -> bool:
    """Tell whether an object in JSON text has a key twice, or if that is unknown."""
    is_repeated = False

    def look(pairs: list[tuple[str, Any]]) -> None:
        nonlocal is_repeated
        keys = {
            LONE_SURROGATE.sub("\N{REPLACEMENT CHARACTER}", key) for key, _ in pairs
        }
        is_repeated = is_repeated or len(keys) < len(pairs)

    decoder = json.JSONDecoder(object_pairs_hook=look, parse_int=str)
    try:
        decode_json_values(text, decoder)
    except (ValueError, RecursionError):
        plain = without_comments(text)
        return plain == text or can_repeat_a_key(plain)
    return is_repeated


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


def is_argument(expression: str) -> bool:
    """Tell whether an expression can be an argument or a variable of a process."""
    return len(expression) <= MAX_ARGUMENT_CHARS and "\0" not in expression


@contextlib.contextmanager
def expression_arguments(expression: str) -> Generator[list[str]]:
    """Yield the arguments that pass the expression to yq.

    Without a flag, yq opens a file that has the same name as the expression, and
    reads an expression that starts with ``-`` as an option.

    A long expression is passed in a temporary file. So is one with a NUL character, which no argument can hold.
    """
    if is_argument(expression):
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
    """Run yq and return its raw output, with exact integers from JSON.

    If an expression cannot use them, the result names one that yq rounded. A path
    never gives a rounded one.

    Raises:
        YQBinaryNotFoundError: If yq binary cannot be found
        YQExecutionError: If yq execution fails
    """
    run = functools.partial(
        run_yq_once,
        input_format=input_format,
        output_format=output_format,
        options=options,
    )
    marked = None
    rounded = None
    if input_format in {FormatType.JSON, FormatType.JSONL}:
        text = input_data or ""
        if input_file is not None:
            with contextlib.suppress(OSError):
                text = Path(input_file).read_text("utf-8", errors="replace")
        if len(text) > MAX_EXACT_CHARS and not is_path_expression(expression):
            rounded = first_long_integer(text)
        else:
            marked = mark_integers(text, expression)
    if marked is None:
        result = run(expression, input_data=input_data, input_file=input_file)
        result.rounded = rounded
        return result
    failure = None
    # An expression can reach the first of two values with the same key, but yq cannot
    # turn it back into a number
    if marked.is_path or (
        is_argument(expression)
        and not NEEDS_FILE.search(EXPRESSION_STRING.sub('""', expression))
        and not can_repeat_a_key(text)
    ):
        try:
            result = run(
                marked.expression,
                input_data=marked.text,
                input_file=None,
                variables=marked.variables,
                seconds=RUN_SECONDS if marked.is_path else EXACT_RUN_SECONDS,
            )
        except YQExecutionError as e:
            # Another run would only take as long again
            if marked.is_path and e.returncode < 0:
                raise
            failure = e
        else:
            result.stdout = marked.restore(result.stdout, output_format)
            result.rounded = marked.rounded
            return result
    # If the file or the expression is wrong, this raises the error that names it
    result = run(expression, input_data=input_data, input_file=input_file)
    if failure is not None and marked.is_path:
        # A path rounds nothing, so yq was stopped. data_diff has no place for a note.
        raise failure
    # An expression can fail only because its integers are exact, such as max + 1
    result.rounded = marked.first
    return result


def run_yq_once(
    expression: str,
    *,
    input_data: str | None,
    input_file: Path | str | None,
    input_format: FormatType,
    output_format: FormatType,
    options: tuple[str, ...] = (),
    variables: dict[str, str] | None = None,
    seconds: int = RUN_SECONDS,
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
        result = run_yq_subprocess(command, input_data, variables or {}, seconds)
        if result.returncode != 0 and input_format == FormatType.JSON and not options:
            # Only now, because looking for comments in a large file takes long
            text = input_data or ""
            if input_file is not None:
                with contextlib.suppress(OSError):
                    text = Path(input_file).read_text("utf-8", errors="replace")
            plain = without_comments(text)
            if plain != text:
                command = command[:-1] if input_file is not None else command
                result = run_yq_subprocess(command, plain, variables or {}, seconds)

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


__all__ = ["decode_json_values", "parse_json_output", "parse_yq_error", "run_yq"]
