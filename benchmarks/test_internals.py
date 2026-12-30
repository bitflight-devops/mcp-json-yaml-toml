"""Benchmarks of the pure Python steps behind the tools.

These steps run without yq, so CPU simulation measures all of their work. yq runs
very slowly under CPU simulation, so the benchmarks of the tools in ``test_tools.py``
run in walltime only.
"""

from __future__ import annotations

import json
from typing import TYPE_CHECKING

from mcp_json_yaml_toml.formats.json_lines import parse_json_lines
from mcp_json_yaml_toml.lmql_constraints import validate_tool_input
from mcp_json_yaml_toml.services.diff_operations import compute_diff
from mcp_json_yaml_toml.services.outline import outline
from mcp_json_yaml_toml.services.schema_validation import (
    build_validator,
    find_errors_with,
    format_errors,
)

if TYPE_CHECKING:
    from benchmarks.conftest import Workspace
    from jsonschema import ValidationError
    from pytest_codspeed import BenchmarkFixture


def test_outline_config(benchmark: BenchmarkFixture, workspace: Workspace) -> None:
    """Describe the parsed configuration with one line for each path."""
    text, _ = benchmark(outline, [workspace.config])
    assert "services" in text


def test_outline_log(benchmark: BenchmarkFixture, workspace: Workspace) -> None:
    """Describe the records of a JSON Lines log, one document for each line."""
    text, _ = benchmark(outline, workspace.log_records)
    assert "level" in text


def test_schema_check(benchmark: BenchmarkFixture, workspace: Workspace) -> None:
    """Check the parsed configuration against its parsed schema."""

    def check() -> list[ValidationError]:
        validator = build_validator(workspace.schema)
        return find_errors_with(validator, workspace.config, workspace.schema_file)

    assert benchmark(check) == []


def test_schema_check_with_errors(
    benchmark: BenchmarkFixture, workspace: Workspace
) -> None:
    """Check a configuration with errors, and explain each error to the agent."""
    broken = json.loads(json.dumps(workspace.config))
    for service in broken["services"][::20]:
        service["replicas"] = 0
        service["unknown"] = True

    def check() -> str:
        validator = build_validator(workspace.schema)
        errors = find_errors_with(validator, broken, workspace.schema_file)
        return format_errors(errors, validator.schema)

    assert "replicas" in benchmark(check)


def test_parse_json_lines(benchmark: BenchmarkFixture, workspace: Workspace) -> None:
    """Parse a JSON Lines log line by line."""
    content = workspace.log_file.read_bytes()
    lines = benchmark(parse_json_lines, content)
    assert len(lines.records) == len(workspace.log_records)


def test_compute_diff(benchmark: BenchmarkFixture, workspace: Workspace) -> None:
    """Compute the structured difference of two configurations."""
    diff = benchmark(compute_diff, workspace.config, workspace.changed_config)
    assert diff


def test_validate_tool_input(benchmark: BenchmarkFixture) -> None:
    """Check unfinished key paths and yq expressions, as argument completion does."""

    def validate_all() -> None:
        for value in (
            "services[0].na",
            "database.credentials.user",
            ".items[] | select(.a",
        ):
            validate_tool_input("KEY_PATH", value)
            validate_tool_input("YQ_EXPRESSION", value)

    benchmark(validate_all)
