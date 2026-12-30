"""Call every tool on a real server process, as an MCP client does."""

from __future__ import annotations

import json
import tomllib
from pathlib import Path
from typing import TYPE_CHECKING, Any

import pytest

if TYPE_CHECKING:
    from collections.abc import Callable

    from mcp_json_yaml_toml.tests.mcp_protocol_client import MCPClient

pytestmark = pytest.mark.e2e


@pytest.fixture
def app_yaml(tmp_path: Path) -> Path:
    path = tmp_path / "app.yaml"
    path.write_text("# server\nserver:\n  port: 80\n  host: a\n", encoding="utf-8")
    return path


@pytest.fixture
def app_toml(tmp_path: Path) -> Path:
    path = tmp_path / "app.toml"
    path.write_text("[server]\nport = 81\n", encoding="utf-8")
    return path


def test_query_when_expression_filters_then_returns_value(
    mcp_client_module: MCPClient, app_yaml: Path
) -> None:
    """The server runs yq and returns its result."""
    result = mcp_client_module.call_tool(
        "data_query", {"file_path": str(app_yaml), "expression": ".server.port"}
    )

    assert result["result"].strip() == "80"


def test_convert_when_yaml_to_toml_then_writes_file(
    mcp_client_module: MCPClient, app_yaml: Path, tmp_path: Path
) -> None:
    """The converted file holds the same data."""
    target = tmp_path / "converted.toml"

    mcp_client_module.call_tool(
        "data_convert",
        {
            "file_path": str(app_yaml),
            "output_format": "toml",
            "output_file": str(target),
        },
    )

    assert tomllib.loads(target.read_text(encoding="utf-8")) == {
        "server": {"port": 80, "host": "a"}
    }


def test_merge_when_formats_differ_then_overlay_wins(
    mcp_client_module: MCPClient, app_yaml: Path, app_toml: Path
) -> None:
    """A TOML file can override values of a YAML file."""
    result = mcp_client_module.call_tool(
        "data_merge",
        {
            "file_path1": str(app_yaml),
            "file_path2": str(app_toml),
            "output_format": "json",
        },
    )

    assert json.loads(result["result"]) == {"server": {"port": 81, "host": "a"}}


def test_diff_when_values_differ_then_reports_them(
    mcp_client_module: MCPClient, app_yaml: Path, app_toml: Path
) -> None:
    """Both a changed and a removed value are reported."""
    result = mcp_client_module.call_tool(
        "data_diff", {"file_path1": str(app_yaml), "file_path2": str(app_toml)}
    )

    assert result["has_differences"] is True
    assert "port" in json.dumps(result["differences"])
    assert "host" in json.dumps(result["differences"])


def test_schema_when_value_is_invalid_then_names_its_path(
    mcp_client_module: MCPClient, app_yaml: Path, tmp_path: Path
) -> None:
    """Validation follows a reference and reports where the error is."""
    schema = tmp_path / "rules.json"
    schema.write_text(
        json.dumps({
            "properties": {"server": {"$ref": "#/$defs/server"}},
            "$defs": {"server": {"properties": {"port": {"type": "string"}}}},
        }),
        encoding="utf-8",
    )

    result = mcp_client_module.call_tool(
        "data_schema",
        {"action": "validate", "file_path": str(app_yaml), "schema_path": str(schema)},
    )

    assert result["schema_check"] == "invalid"
    assert "$.server.port" in result["schema_message"]


def test_validate_when_a_json_file_has_comments_then_notes_the_choice(
    mcp_client_module: MCPClient, tmp_path: Path
) -> None:
    """A ``.json`` file that holds a comment is read, and the note says so.

    Whether a ``.gitattributes`` line is one of the choices depends on Git and on
    where the file stands, so the note is checked on a real server process.
    """
    path = tmp_path / "app.json"
    path.write_text('{\n  // why\n  "port": 80\n}\n', encoding="utf-8")

    result = mcp_client_module.call_tool(
        "data_schema", {"action": "validate", "file_path": str(path)}
    )

    assert result["parses"] is True
    assert "has comments (first on line 2)." in result["note"]


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        (".users[0]", {"valid": True}),
        (".users[", {"valid": False, "is_partial": True}),
        (".a..b", {"valid": False, "is_partial": False}),
    ],
)
def test_constraint_when_validated_then_tells_partial_from_invalid(
    mcp_client_module: MCPClient, value: str, expected: dict[str, Any]
) -> None:
    """Unfinished input is told apart from input that can never be valid."""
    result = mcp_client_module.call_tool(
        "constraint_validate", {"constraint_name": "YQ_PATH", "value": value}
    )

    assert {key: result.get(key) or False for key in ("valid", *expected)} == expected


def test_constraint_list_when_called_then_includes_patterns(
    mcp_client_module: MCPClient,
) -> None:
    """Clients can read the patterns to steer generation."""
    result = mcp_client_module.call_tool("constraint_list", {})

    patterns = {c["name"]: c.get("pattern") for c in result["constraints"]}
    assert patterns["YQ_PATH"]


def test_diff_when_value_changes_type_then_names_both_types(
    mcp_client_module: MCPClient, tmp_path: Path
) -> None:
    """The type names reach the client as text."""
    first = tmp_path / "a.json"
    first.write_text('{"port": 80}', encoding="utf-8")
    second = tmp_path / "b.json"
    second.write_text('{"port": "80"}', encoding="utf-8")

    result = mcp_client_module.call_tool(
        "data_diff", {"file_path1": str(first), "file_path2": str(second)}
    )

    change = result["differences"]["type_changes"]["root['port']"]
    assert (change["old_type"], change["new_type"]) == ("int", "str")


def test_session_when_agent_edits_a_file_then_its_schema_finds_the_mistake(
    home: Path, start_server: Callable[..., MCPClient]
) -> None:
    (home / "services.schema.json").write_text(
        json.dumps({
            "properties": {
                "services": {"items": {"properties": {"port": {"type": "integer"}}}}
            }
        }),
        encoding="utf-8",
    )
    original = (
        "# yaml-language-server: $schema=services.schema.json\n"
        "services:\n"
        + "".join(f"  - name: api-{n}\n    port: {8000 + n}\n" for n in range(800))
    )
    services = home / "services.yaml"
    services.write_text(original, encoding="utf-8", newline="\n")
    file = {"file_path": str(services)}
    server = start_server(MCP_SCHEMA_CACHE_DIRS=str(home))

    assert {"data_query", "data", "data_schema"} <= server.list_tools().keys()

    read = {**file, "expression": "."}
    pages = [server.call_tool("data_query", read)]
    while (cursor := pages[-1].get("nextCursor")) and len(pages) < 10:
        pages.append(server.call_tool("data_query", {**read, "cursor": cursor}))
    assert len(pages) > 1
    assert "".join(page["result"] for page in pages) == original

    validate = {**file, "action": "validate"}
    services.write_text(original.replace("8003", '"9003"'), encoding="utf-8")
    wrong = server.call_tool("data_schema", validate)
    assert (
        "$.services[3].port: '9003' is not of type 'integer'"
        in (wrong["schema_message"])
    )

    services.write_text(original.replace("8003", "9003"), encoding="utf-8")
    assert server.call_tool("data_schema", validate)["schema_check"] == "valid"
    port = server.call_tool("data", {**file, "key_path": "services[3].port"})
    assert port["result"].strip() == "9003"


def read_skill_file(client: MCPClient, uri: str) -> str:
    response = client.send_request("resources/read", {"uri": uri})
    assert "result" in response, f"{uri}: {response}"
    return response["result"]["contents"][0]["text"]


def test_set_up_prompt_when_requested_then_gives_the_steps_of_the_skill(
    mcp_client_module: MCPClient,
) -> None:
    """The skill's file must reach users in the installed package."""
    skill = read_skill_file(mcp_client_module, "skill://set-up-schemas/SKILL.md")

    response = mcp_client_module.send_request("prompts/get", {"name": "set_up_schemas"})

    text = response["result"]["messages"][0]["content"]["text"]
    assert text.startswith("# Set up schemas")
    # Git can check the file out with Windows line endings
    assert text in skill.replace("\r\n", "\n")
