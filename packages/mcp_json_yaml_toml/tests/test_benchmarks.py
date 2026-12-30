"""Benchmarks of the work that the server does in Python, which CodSpeed tracks.

What yq does is left out, because it runs in a process of its own that CodSpeed's
simulation does not measure. Without ``--codspeed``, each benchmark runs once as a test.
"""

from __future__ import annotations

import copy
import json
from pathlib import Path
from typing import TYPE_CHECKING, Any

import pytest

from mcp_json_yaml_toml.formats.json_lines import parse_json_lines
from mcp_json_yaml_toml.schemas.loading import best_matches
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
    from pytest_codspeed import BenchmarkFixture

SCHEMA_PATH = Path("services.schema.json")
SCHEMA = {
    "$schema": "http://json-schema.org/draft-07/schema#",
    "type": "object",
    "properties": {
        "version": {"type": "string"},
        "services": {
            "type": "object",
            "additionalProperties": {"$ref": "#/definitions/service"},
        },
    },
    "required": ["services"],
    "additionalProperties": False,
    "definitions": {
        "service": {
            "type": "object",
            "properties": {
                "image": {"type": "string", "pattern": "^[a-z0-9./-]+:[a-z0-9.-]+$"},
                "replicas": {"type": "integer", "minimum": 1},
                "restart": {"enum": ["always", "on-failure", "no"]},
                "ports": {"type": "array", "items": {"$ref": "#/definitions/port"}},
                "environment": {
                    "type": "object",
                    "additionalProperties": {"type": ["string", "number", "boolean"]},
                },
            },
            "required": ["image"],
            "additionalProperties": False,
        },
        "port": {
            "oneOf": [
                {"type": "integer", "minimum": 1, "maximum": 65535},
                {
                    "type": "object",
                    "properties": {
                        "target": {"type": "integer"},
                        "protocol": {"enum": ["tcp", "udp"]},
                    },
                    "required": ["target"],
                    "additionalProperties": False,
                },
            ]
        },
    },
}


def service(number: int) -> dict[str, Any]:
    return {
        "image": f"registry.example.com/team/service-{number}:1.{number}.0",
        "replicas": number % 4 + 1,
        "restart": ("always", "on-failure", "no")[number % 3],
        "ports": [8000 + number, {"target": 9000 + number, "protocol": "tcp"}],
        "environment": {"LOG_LEVEL": "info", "WORKERS": number % 8, "DEBUG": False},
    }


@pytest.fixture
def config() -> dict[str, Any]:
    """A file of 200 services, which is about 50 kB of JSON."""
    return {
        "version": "3",
        "services": {f"service-{number}": service(number) for number in range(200)},
    }


@pytest.fixture
def catalog() -> SchemaCatalog:
    """A catalog as large as Schema Store's in December 2026: 1,700 schemas."""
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
    return SchemaCatalog(schemas=[*entries, workflow])


def test_outline_config(benchmark: BenchmarkFixture, config: dict[str, Any]) -> None:
    text, deeper = benchmark(outline, [config])

    assert ".services[].image" in text
    assert deeper is None


def test_build_validator(benchmark: BenchmarkFixture) -> None:
    validator = benchmark(build_validator, SCHEMA)

    assert validator.schema == SCHEMA


def test_check_valid_config(
    benchmark: BenchmarkFixture, config: dict[str, Any]
) -> None:
    validator = build_validator(SCHEMA)

    assert benchmark(find_errors_with, validator, config, SCHEMA_PATH) == []


def test_describe_schema_errors(
    benchmark: BenchmarkFixture, config: dict[str, Any]
) -> None:
    for number in range(0, 200, 10):
        config["services"][f"service-{number}"]["ports"][1]["protocol"] = "http"
    validator = build_validator(SCHEMA)

    def check() -> str:
        errors = find_errors_with(validator, config, SCHEMA_PATH)
        return format_errors(errors, SCHEMA)

    assert "'http' is not one of" in benchmark(check)


def test_match_file_in_catalog(
    benchmark: BenchmarkFixture, catalog: SchemaCatalog
) -> None:
    path = Path("/home/user/project/.github/workflows/test.yml")

    def match() -> list[str]:
        schemas = catalog_schemas(catalog, guessed=True)
        return [schema.name for schema in best_matches(path, schemas)]

    # The server compiles each glob once and then keeps it
    match()

    assert benchmark(match) == ["GitHub Workflow"]


def test_parse_json_lines(benchmark: BenchmarkFixture) -> None:
    lines = [json.dumps({"line": number, **service(number)}) for number in range(1000)]
    content = "\n".join(lines).encode()

    parsed = benchmark(parse_json_lines, content)

    assert len(parsed.records) == 1000


def test_diff_configs(benchmark: BenchmarkFixture, config: dict[str, Any]) -> None:
    changed = copy.deepcopy(config)
    for number in range(0, 200, 10):
        changed["services"][f"service-{number}"]["replicas"] += 1
    del changed["services"]["service-5"]

    diff = benchmark(compute_diff, config, changed)

    assert len(diff["values_changed"]) == 20
    assert len(diff["dictionary_item_removed"]) == 1
