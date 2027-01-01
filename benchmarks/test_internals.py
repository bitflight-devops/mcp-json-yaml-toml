"""Benchmarks of the pure Python steps behind the tools.

These steps run without yq, so CPU simulation measures all of their work. yq runs
very slowly under CPU simulation, so CI does not measure the benchmarks of the tools
in ``test_tools.py``.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import TYPE_CHECKING, Any

from benchmarks.conftest import build_catalog

from mcp_json_yaml_toml.formats.json_lines import parse_json_lines
from mcp_json_yaml_toml.schemas.lookup import Step, decide
from mcp_json_yaml_toml.schemas.manager import catalog_schemas
from mcp_json_yaml_toml.services.schema_validation import (
    build_validator,
    describe_error,
    find_problems_and_gap,
)
from mcp_json_yaml_toml.services.union_errors import UnionErrors

if TYPE_CHECKING:
    from benchmarks.conftest import Workspace
    from jsonschema import ValidationError
    from pytest_codspeed import BenchmarkFixture


def find_errors(schema: Any, data: Any) -> list[ValidationError]:
    """Check data as the check after an edit does."""
    errors, _, _ = find_problems_and_gap(
        build_validator(schema), data, Path("schema.json")
    )
    return errors


def explain(errors: list[ValidationError], schema: Any) -> str:
    """Say what is wrong, with the closest form of each value that fits none."""
    return "; ".join(map(describe_error, UnionErrors(schema).explain_all(errors)))


def test_schema_check(benchmark: BenchmarkFixture, workspace: Workspace) -> None:
    """Check the parsed configuration against its parsed schema."""
    assert benchmark(find_errors, workspace.schema, workspace.config) == []


def test_schema_check_with_errors(
    benchmark: BenchmarkFixture, workspace: Workspace
) -> None:
    """Check a configuration with errors, and explain each error to the agent."""
    broken = json.loads(json.dumps(workspace.config))
    for service in broken["services"][::20]:
        service["replicas"] = 0
        service["unknown"] = True

    def check() -> str:
        return explain(find_errors(workspace.schema, broken), workspace.schema)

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
    errors = find_errors(schema, ports)

    assert "closest match of 2" in benchmark(explain, errors, schema)


def test_parse_json_lines(benchmark: BenchmarkFixture, workspace: Workspace) -> None:
    """Parse a JSON Lines log line by line."""
    content = workspace.log_file.read_bytes()
    lines = benchmark(parse_json_lines, content)
    assert len(lines.records) == len(workspace.log_records)


def test_match_file_in_catalog(benchmark: BenchmarkFixture) -> None:
    """Find a file's schema in a catalog as large as Schema Store's in December 2026."""
    catalog = build_catalog()
    path = Path("/home/user/project/.github/workflows/test.yml")

    def match() -> list[str]:
        step = Step(catalog_schemas(path, catalog, "schemastore", named_by=""))
        return [schema.name for schema in decide([step]).chosen()]

    # The server compiles each glob once and then keeps it
    match()

    assert benchmark(match) == ["GitHub Workflow"]
