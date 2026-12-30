"""Integration tests for FastMCP client with MCP JSON/YAML/TOML server.

These tests verify the server's behavior through the FastMCP client interface.
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import TYPE_CHECKING, Any, Literal

import pytest
import pytest_asyncio
from fastmcp import Client
from mcp.types import TextContent

from mcp_json_yaml_toml.server import mcp
from mcp_json_yaml_toml.version import __version__

if TYPE_CHECKING:
    from collections.abc import AsyncGenerator

    from fastmcp.client.client import CallToolResult


def extract_text_response(result: CallToolResult) -> dict[str, Any]:
    """Extract and parse JSON response from CallToolResult.

    Args:
        result: The result from client.call_tool()

    Returns:
        Parsed JSON response as dictionary

    Raises:
        AssertionError: If content is not TextContent
    """
    content = result.content[0]
    assert isinstance(content, TextContent), (
        f"Expected TextContent, got {type(content)}"
    )
    parsed: dict[str, Any] = json.loads(content.text)
    return parsed


@pytest_asyncio.fixture
async def client() -> AsyncGenerator[Client[Any], None]:
    """Create a FastMCP client connected to the server using async context manager.

    Yields:
        Client: FastMCP client instance connected to the MCP server.
    """
    async with Client(mcp) as client:
        yield client


@pytest.mark.asyncio
async def test_data_query_when_json_via_mcp_protocol_then_returns_result(
    client: Client[Any], tmp_path: Path
) -> None:
    """Test data_query tool with a JSON file."""
    test_file = tmp_path / "test.json"
    data = {"users": [{"id": 1, "name": "Alice"}, {"id": 2, "name": "Bob"}]}
    test_file.write_text(json.dumps(data))

    result = await client.call_tool(
        "data_query",
        arguments={"file_path": str(test_file), "expression": ".users[0].name"},
    )

    response = extract_text_response(result)

    assert response["success"] is True
    assert response["result"] == "Alice"
    assert response["format"] == "json"


@pytest.mark.asyncio
async def test_data_query_when_missing_file_via_mcp_protocol_then_returns_error(
    client: Client[Any],
) -> None:
    """Test error handling for missing file."""
    with pytest.raises(Exception) as excinfo:
        await client.call_tool(
            "data_query",
            arguments={"file_path": "/nonexistent/file.json", "expression": "."},
        )

    # FastMCP client might raise the tool error directly or wrap it
    assert "File not found" in str(excinfo.value)


@pytest.mark.asyncio
async def test_data_schema_get_via_mcp_protocol_then_uses_schema_key(
    client: Client[Any], tmp_path: Path
) -> None:
    """The wire response names the field ``schema``, not the Python name ``schema_``."""
    test_file = tmp_path / "unmatched.json"
    test_file.write_text("{}")

    result = await client.call_tool(
        "data", arguments={"file_path": str(test_file), "data_type": "schema"}
    )

    assert "schema" in extract_text_response(result)
    assert result.structured_content is not None
    structured = result.structured_content["result"]
    assert "schema" in structured
    assert "schema_" not in structured


@pytest.mark.asyncio
async def test_tools_when_listed_then_manifest_and_reference_have_the_same_ones(
    client: Client[Any],
) -> None:
    repository = Path(__file__).parents[3]
    manifest = json.loads((repository / "manifest.json").read_text(encoding="utf-8"))
    reference = (repository / "docs" / "tools.md").read_text(encoding="utf-8")

    offered = sorted(tool.name for tool in await client.list_tools())

    assert sorted(tool["name"] for tool in manifest["tools"]) == offered
    assert sorted(re.findall(r"^## `(\w+)`$", reference, re.MULTILINE)) == offered


@pytest.mark.asyncio
@pytest.mark.parametrize("mode", ["auto", "legacy"])
async def test_server_info_when_connected_then_reports_package_version(
    mode: Literal["auto", "legacy"],
) -> None:
    """Both protocol eras advertise this package's version, not FastMCP's."""
    async with Client(mcp, mode=mode) as client:
        info = client.server_info

    assert info is not None
    assert info.name == "mcp-json-yaml-toml"
    assert info.version == __version__
