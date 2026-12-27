"""Integration tests for FastMCP client with MCP JSON/YAML/TOML server.

These tests verify the server's behavior through the FastMCP client interface.
"""

from __future__ import annotations

import json
from typing import TYPE_CHECKING, Any, Literal

import pytest
import pytest_asyncio
from fastmcp import Client
from fastmcp.exceptions import McpError
from mcp.types import (
    PromptReference,
    ResourceTemplateReference,
    TextContent,
    TextResourceContents,
)

from mcp_json_yaml_toml.server import mcp
from mcp_json_yaml_toml.version import __version__

if TYPE_CHECKING:
    from collections.abc import AsyncGenerator
    from pathlib import Path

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
    # Setup
    test_file = tmp_path / "test.json"
    data = {"users": [{"id": 1, "name": "Alice"}, {"id": 2, "name": "Bob"}]}
    test_file.write_text(json.dumps(data))

    # Execute
    result = await client.call_tool(
        "data_query",
        arguments={"file_path": str(test_file), "expression": ".users[0].name"},
    )

    # Parse response
    response = extract_text_response(result)

    assert response["success"] is True
    assert response["result"] == "Alice"
    assert response["format"] == "json"


@pytest.mark.asyncio
async def test_data_set_when_json_via_mcp_protocol_then_modifies_file(
    client: Client[Any], tmp_path: Path
) -> None:
    """Test data tool (set operation) with a JSON file."""
    # Setup
    test_file = tmp_path / "config.json"
    data = {"settings": {"theme": "light"}}
    test_file.write_text(json.dumps(data))

    # Execute
    result = await client.call_tool(
        "data",
        arguments={
            "file_path": str(test_file),
            "operation": "set",
            "key_path": "settings.theme",
            "value": '"dark"',
        },
    )

    # Verify response
    response = extract_text_response(result)
    assert response["success"] is True
    assert response["result"] == "File modified successfully"

    # Verify file content
    new_content = json.loads(test_file.read_text())
    assert new_content["settings"]["theme"] == "dark"


@pytest.mark.asyncio
async def test_data_delete_when_json_via_mcp_protocol_then_removes_key(
    client: Client[Any], tmp_path: Path
) -> None:
    """Test data tool (delete operation) with a JSON file."""
    # Setup
    test_file = tmp_path / "data.json"
    data = {"temp": "delete_me", "keep": "me"}
    test_file.write_text(json.dumps(data))

    # Execute
    result = await client.call_tool(
        "data",
        arguments={
            "file_path": str(test_file),
            "operation": "delete",
            "key_path": "temp",
        },
    )

    # Verify
    response = extract_text_response(result)
    assert response["success"] is True

    # Verify file content
    new_content = json.loads(test_file.read_text())
    assert "temp" not in new_content
    assert new_content["keep"] == "me"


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
    # We check if the error message contains "File not found"
    assert "File not found" in str(excinfo.value)


@pytest.mark.asyncio
async def test_data_schema_get_via_mcp_protocol_then_uses_schema_key(
    client: Client[Any], tmp_path: Path
) -> None:
    """The wire response names the field ``schema``, not the Python name ``schema_``."""
    test_file = tmp_path / "unmatched.json"
    test_file.write_text("{}")

    result = await client.call_tool(
        "data",
        arguments={
            "file_path": str(test_file),
            "operation": "get",
            "data_type": "schema",
        },
    )

    assert "schema" in extract_text_response(result)
    assert result.structured_content is not None
    structured = result.structured_content["result"]
    assert "schema" in structured
    assert "schema_" not in structured


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("uri", "expected_key"),
    [("lmql://constraints", "constraints"), ("lmql://constraints/INT", "pattern")],
)
async def test_constraint_resource_when_read_then_returns_json(
    client: Client[Any], uri: str, expected_key: str
) -> None:
    """Constraint resources are readable and declare a JSON MIME type."""
    [content] = await client.read_resource(uri)

    assert isinstance(content, TextResourceContents)
    assert content.mime_type == "application/json"
    assert expected_key in json.loads(content.text)


@pytest.mark.asyncio
async def test_constraint_resource_when_unknown_name_then_lists_available(
    client: Client[Any],
) -> None:
    """An unknown constraint name reports the valid names."""
    with pytest.raises(McpError, match=r"Unknown constraint: 'NOPE'.*YQ_PATH"):
        await client.read_resource("lmql://constraints/NOPE")


@pytest.mark.asyncio
async def test_constraint_name_when_completed_then_suggests_matching_names(
    client: Client[Any],
) -> None:
    """The constraint template completes its ``name`` parameter, ignoring case."""
    ref = ResourceTemplateReference(
        type="ref/resource", uri="lmql://constraints/{name}"
    )

    completion = await client.complete(ref, {"name": "name", "value": "yq"})

    assert completion.values == ["YQ_PATH", "YQ_EXPRESSION"]


@pytest.mark.asyncio
async def test_unknown_reference_when_completed_then_suggests_nothing(
    client: Client[Any],
) -> None:
    """Arguments without known candidates complete to an empty list."""
    ref = PromptReference(type="ref/prompt", name="explain_config")

    completion = await client.complete(ref, {"name": "file_path", "value": ""})

    assert completion.values == []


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


@pytest.mark.asyncio
@pytest.mark.parametrize("tool_name", ["data_convert", "data_merge"])
async def test_tool_with_output_file_when_listed_then_declares_writes(
    client: Client[Any], tool_name: str
) -> None:
    """Tools that can overwrite ``output_file`` are not advertised as read-only."""
    tools = {tool.name: tool for tool in await client.list_tools()}

    annotations = tools[tool_name].annotations
    assert annotations is not None
    assert annotations.read_only_hint is False
    assert annotations.destructive_hint is True
