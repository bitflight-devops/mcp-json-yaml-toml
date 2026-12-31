"""Benchmarks of the pure Python steps behind the tools.

These steps run without yq, so CPU simulation measures all of their work. yq runs
very slowly under CPU simulation, so CI does not measure the benchmarks of the tools
in ``test_tools.py``.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import TYPE_CHECKING

from mcp_json_yaml_toml.formats.json_lines import parse_json_lines
from mcp_json_yaml_toml.schemas.lookup import Step, decide
from mcp_json_yaml_toml.schemas.manager import catalog_schemas
from mcp_json_yaml_toml.schemas.models import SchemaCatalog, SchemaEntry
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


def test_explain_many_errors_under_any_of(benchmark: BenchmarkFixture) -> None:
    """Choose the closest of two forms for a list with a mistake in each item."""
    schema = {
        "anyOf": [
            {"properties": {"ports": {"items": {"type": "integer"}}}},
            {"properties": {"ports": {"maxItems": 1}}, "required": ["host", "user"]},
        ]
    }
    ports = {"ports": [f"port {number}" for number in range(2000)]}
    errors = find_errors_with(build_validator(schema), ports, Path("schema.json"))

    assert "closest match of 2" in benchmark(format_errors, errors, schema)


def test_parse_json_lines(benchmark: BenchmarkFixture, workspace: Workspace) -> None:
    """Parse a JSON Lines log line by line."""
    content = workspace.log_file.read_bytes()
    lines = benchmark(parse_json_lines, content)
    assert len(lines.records) == len(workspace.log_records)


def test_compute_diff(benchmark: BenchmarkFixture, workspace: Workspace) -> None:
    """Compute the structured difference of two configurations."""
    diff = benchmark(compute_diff, workspace.config, workspace.changed_config)
    assert diff


def test_match_file_in_catalog(benchmark: BenchmarkFixture) -> None:
    """Find a file's schema in a catalog as large as Schema Store's in December 2026."""
    entries = [
        SchemaEntry(
            name=f"Tool {number}",
            url=f"https://json.schemastore.org/tool-{number}.json",
            fileMatch=[f"tool-{number}.json", f"**/.tool-{number}/*.yaml"],
        )
        for number in range(1700)
    ]
    workflow = SchemaEntry(
        name="GitHub Workflow",
        url="https://json.schemastore.org/github-workflow.json",
        fileMatch=["**/.github/workflows/*.yml", "**/.github/workflows/*.yaml"],
    )
    catalog = SchemaCatalog(schemas=[*entries, workflow])
    path = Path("/home/user/project/.github/workflows/test.yml")

    def match() -> list[str]:
        step = Step(catalog_schemas(path, catalog, "schemastore", named_by=""))
        return [schema.name for schema in decide([step])]

    # The server compiles each glob once and then keeps it
    match()

    assert benchmark(match) == ["GitHub Workflow"]
