"""Benchmarks of the MCP tools, called the way the server calls them for an agent.

Each call starts ``jyt-core``, which does most of the work.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

import pytest

from mcp_json_yaml_toml import server
from mcp_json_yaml_toml.models.responses import DataResponse

if TYPE_CHECKING:
    from pathlib import Path

    from pytest_codspeed import BenchmarkFixture


@pytest.mark.parametrize(
    "file_name", ["services.json", "services.yaml", "services.toml"]
)
def test_data_outline_of_key_path(
    benchmark: BenchmarkFixture, workspace: Path, file_name: str
) -> None:
    """Get the outline of one entry, and find the schema that the file names."""
    path = str(workspace / file_name)
    result = benchmark(server.data, path, key_path="services[150]")
    assert isinstance(result, DataResponse)
    assert result.schema_info is not None


@pytest.mark.parametrize("file_name", ["services.json", "requests.jsonl"])
def test_data_outline(
    benchmark: BenchmarkFixture, workspace: Path, file_name: str
) -> None:
    """Get the outline of a whole file, which agents ask for first on a large file."""
    result = benchmark(server.data, str(workspace / file_name))
    assert result.success


@pytest.mark.parametrize(
    ("file_name", "verdict"),
    [
        ("services.json", "valid"),
        ("services.yaml", "valid"),
        ("services.toml", "valid"),
        ("requests.jsonl", "valid"),
        # Its schema links to others, which are saved on this computer
        ("linked.toml", "valid"),
        # The mistakes have to be explained too
        ("broken.json", "invalid"),
        ("forms.json", "invalid"),
    ],
)
def test_data_schema_validate(
    benchmark: BenchmarkFixture, workspace: Path, file_name: str, verdict: str
) -> None:
    """Check a file against the schema that it names or that was saved for it."""
    path = str(workspace / file_name)
    result: dict[str, Any] = benchmark(server.data_schema, "validate", file_path=path)
    assert result["schema_check"] == verdict, result
