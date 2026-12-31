"""Benchmarks of the MCP tools, called the way the server calls them for an agent.

Most tools run yq in a subprocess, so walltime shows their real latency.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

import pytest

from mcp_json_yaml_toml import server
from mcp_json_yaml_toml.models.responses import DataResponse

if TYPE_CHECKING:
    from pathlib import Path

    from benchmarks.conftest import Workspace
    from pytest_codspeed import BenchmarkFixture

FORMATS = ["json", "yaml", "toml"]


def file_for(workspace: Workspace, file_format: str) -> Path:
    """Return the service configuration in one format."""
    files = {
        "json": workspace.json_file,
        "yaml": workspace.yaml_file,
        "toml": workspace.toml_file,
    }
    return files[file_format]


@pytest.mark.parametrize("file_format", FORMATS)
def test_data_outline_of_key_path(
    benchmark: BenchmarkFixture, workspace: Workspace, file_format: str
) -> None:
    """Get the outline of one entry, and find the schema that the file names."""
    path = str(file_for(workspace, file_format))
    result = benchmark(server.data, path, key_path="services[150]")
    assert isinstance(result, DataResponse)
    assert result.schema_info is not None


@pytest.mark.parametrize("file_name", ["services.json", "requests.jsonl"])
def test_data_outline(
    benchmark: BenchmarkFixture, workspace: Workspace, file_name: str
) -> None:
    """Get the outline of a whole file, which agents ask for first on a large file."""
    path = str(workspace.json_file.with_name(file_name))
    result = benchmark(server.data, path)
    assert result.success


@pytest.mark.parametrize(
    "file_name", ["services.yaml", "services.toml", "requests.jsonl"]
)
def test_data_schema_validate(
    benchmark: BenchmarkFixture, workspace: Workspace, file_name: str
) -> None:
    """Check a file against the schema that it names or that was saved for it."""
    path = str(workspace.json_file.with_name(file_name))
    result: dict[str, Any] = benchmark(server.data_schema, "validate", file_path=path)
    assert result["schema_check"] == "valid", result


def test_data_diff(benchmark: BenchmarkFixture, workspace: Workspace) -> None:
    """Compare the JSON configuration with an edited YAML copy."""
    result = benchmark(
        server.data_diff, str(workspace.json_file), str(workspace.changed_yaml_file)
    )
    assert result.has_differences
