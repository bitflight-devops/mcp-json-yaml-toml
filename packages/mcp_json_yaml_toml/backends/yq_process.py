"""Running the yq binary."""

from __future__ import annotations

import subprocess

from mcp_json_yaml_toml.backends.base import YQExecutionError
from mcp_json_yaml_toml.backends.binary_manager import get_yq_binary_path
from mcp_json_yaml_toml.telemetry import get_tracer

# yq's default lets a merge key replace a value the mapping sets itself.
SPEC_MERGE = "--yaml-fix-merge-anchor-to-spec"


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


def run_yq_subprocess(cmd: list[str], text: str) -> subprocess.CompletedProcess[bytes]:
    """Run yq subprocess with error handling.

    Raises:
        YQExecutionError: If execution fails
    """
    try:
        return subprocess.run(
            cmd,
            input=text.encode("utf-8"),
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


def run_yq(expression: str, text: str) -> str:
    """Run an expression on YAML text.

    Returns:
        What yq prints: one JSON value on each line.

    Raises:
        YQBinaryNotFoundError: If yq binary cannot be found
        YQExecutionError: If yq execution fails
    """
    command = [
        str(get_yq_binary_path()),
        SPEC_MERGE,
        "--indent=0",
        "--input-format=yaml",
        "--output-format=json",
        # Without this flag, yq opens a file that has the same name as the expression
        "--expression",
        expression,
    ]
    with get_tracer().start_as_current_span("yq.execute") as span:
        span.set_attribute("yq.expression", expression)
        result = run_yq_subprocess(command, text)
        span.set_attribute("yq.returncode", result.returncode)
    if result.returncode != 0:
        stderr = result.stderr.decode("utf-8", errors="replace")
        raise YQExecutionError(
            f"yq command failed: {parse_yq_error(stderr)}",
            stderr=stderr,
            returncode=result.returncode,
        )
    return result.stdout.decode("utf-8")


__all__ = ["parse_yq_error", "run_yq"]
