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
from fastmcp.exceptions import ToolError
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
async def test_data_when_json_via_mcp_protocol_then_returns_outline(
    client: Client[Any], tmp_path: Path
) -> None:
    """The outline of a JSON file reaches the client."""
    test_file = tmp_path / "test.json"
    data = {"users": [{"id": 1, "name": "Alice"}, {"id": 2, "name": "Bob"}]}
    test_file.write_text(json.dumps(data))

    result = await client.call_tool(
        "data", arguments={"file_path": str(test_file), "key_path": "users[0]"}
    )

    response = extract_text_response(result)

    assert response["success"] is True
    assert '.users[0].name  string, 1x: "Alice"' in response["result"]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("tool", "arguments"), [("data", {}), ("data_schema", {"action": "validate"})]
)
async def test_tool_when_the_file_is_missing_then_the_agent_gets_only_the_reason(
    client: Client[Any], tool: str, arguments: dict[str, str]
) -> None:
    with pytest.raises(ToolError) as failed:
        await client.call_tool(tool, arguments | {"file_path": "/missing.json"})

    assert str(failed.value) == "File not found: /missing.json"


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
    manifest = json.loads(
        (repository / "bundle" / "manifest.json").read_text(encoding="utf-8")
    )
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
