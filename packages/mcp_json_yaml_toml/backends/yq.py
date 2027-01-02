"""Query execution backend for yq.

``execute_yq`` runs yq against JSON, YAML, TOML, or XML and covers for what yq
gets wrong with TOML: its reader refuses some valid files and loses values of others.
"""

from __future__ import annotations

from pathlib import Path

from mcp_json_yaml_toml.backends.base import FormatType, YQExecutionError, YQResult
from mcp_json_yaml_toml.backends.yq_process import (
    parse_json_output,
    parse_yq_error,
    run_yq,
)
from mcp_json_yaml_toml.toml_utils import check_integers, load_toml
from mcp_json_yaml_toml.yaml_utils import check_aliases, write_flow

# The check is a second yq pass over the whole file, and its cost grows faster than that of a query.
# Measured for a query of one key, without and with the check: 0.1 s and 1.8 s for
# 0.7 MB, 0.75 s and 11.8 s for 8.4 MB, 1.75 s and over 30 s for 28.6 MB. Aliases that
# multiply need only a few hundred bytes. A larger file is not checked.
MAX_ALIAS_CHECK_BYTES = 1_000_000


def validate_execute_args(
    input_data: str | None, input_file: Path | str | None
) -> None:
    """Validate arguments for execute_yq.

    Raises:
        ValueError: If arguments are invalid
    """
    if input_data is not None and input_file is not None:
        raise ValueError("Cannot specify both input_data and input_file")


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


def nested_too_deeply(input_format: FormatType) -> YQExecutionError:
    message = f"The {input_format.upper()} is nested too deeply to read"
    return YQExecutionError(message, stderr=message, returncode=1)


def toml_as_yaml(text: str) -> str:
    """Rewrite TOML as YAML, because yq loses values when it reads TOML.

    A key with ``*`` or ``?`` replaces the values of the keys that it matches, and of the
    keys ``a.b`` and ``a.c`` in an inline table only the last one stays.

    Raises:
        YQExecutionError: If the text is not TOML, or has an integer above 64 bits.
    """
    try:
        data = load_toml(text)
        check_integers(data)
        return write_flow(data)
    except RecursionError as e:
        raise nested_too_deeply(FormatType.TOML) from e
    except ValueError as e:
        raise YQExecutionError(f"Invalid TOML: {e}", stderr=str(e), returncode=1) from e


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
) -> YQResult:
    """Evaluate a yq expression, and return the result as JSON and as data.

    Args:
        expression: yq expression to evaluate (e.g., '.name', '.items[]')
        input_data: Input data as string (mutually exclusive with input_file)
        input_file: Path to input file (mutually exclusive with input_data)
        input_format: Format of input data (default: yaml)

    Returns:
        YQResult object with stdout, stderr, returncode, and parsed data

    Raises:
        YQBinaryNotFoundError: If yq binary cannot be found
        YQExecutionError: If yq execution fails
        ValueError: If arguments are invalid (e.g., both input_data and input_file)
    """
    validate_execute_args(input_data, input_file)

    if input_format == FormatType.TOML:
        text = read_input(input_data, input_file, input_format)
        input_data, input_file = toml_as_yaml(text), None
        input_format = FormatType.YAML
    elif input_format == FormatType.YAML:
        check_small_input_aliases(input_data, input_file)
    result = run_yq(
        expression,
        input_data=input_data,
        input_file=input_file,
        input_format=input_format,
    )
    result.data = parse_json_output(result.stdout)
    return result


__all__ = ["execute_yq", "parse_yq_error"]
