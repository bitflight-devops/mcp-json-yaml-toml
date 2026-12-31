"""Call every tool on a real server process, as an MCP client does."""

from __future__ import annotations

import itertools
import json
import os
import socket
import subprocess
from pathlib import Path
from typing import TYPE_CHECKING

import pytest

from mcp_json_yaml_toml.tests.mcp_protocol_client import server_command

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


def test_server_when_it_starts_then_sends_no_request(tmp_path: Path) -> None:
    """FastMCP asks PyPI for its newest version when it shows its banner."""
    with socket.create_server(("127.0.0.1", 0)) as proxy:
        address = f"http://127.0.0.1:{proxy.getsockname()[1]}"
        env = os.environ | {
            "FASTMCP_HOME": str(tmp_path),
            "https_proxy": address,
            "no_proxy": "",
        }
        # Without input, the server starts and ends
        subprocess.run(
            server_command(), env=env, input=b"", capture_output=True, check=True
        )

        proxy.setblocking(False)
        with pytest.raises(BlockingIOError):
            proxy.accept()


def test_query_when_expression_filters_then_returns_value(
    mcp_client_module: MCPClient, app_yaml: Path
) -> None:
    """The server runs yq and returns its result."""
    result = mcp_client_module.call_tool(
        "data_query", {"file_path": str(app_yaml), "expression": ".server.port"}
    )

    assert result["result"].strip() == "80"


SAME_DATA = {
    "json": '{"server": {"port": 80, "host": "a"}}',
    "jsonl": '{"server":{"port":80,"host":"a"}}\n',
    "toml": '[server]\nport = 80\nhost = "a"\n',
    "yaml": "server:\n  port: 80\n  host: a\n",
}


@pytest.mark.parametrize(
    ("source", "target"), list(itertools.permutations(SAME_DATA, 2))
)
def test_query_when_output_format_differs_then_converts_the_file(
    mcp_client_module: MCPClient, tmp_path: Path, source: str, target: str
) -> None:
    path = tmp_path / f"app.{source}"
    path.write_text(SAME_DATA[source], encoding="utf-8")

    result = mcp_client_module.call_tool(
        "data_query",
        {"file_path": str(path), "expression": ".", "output_format": target},
    )

    expected = SAME_DATA[target]
    assert result["result"] == (json.loads(expected) if target == "json" else expected)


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
    """A ``.json`` file that holds a comment is read, and the note says so."""
    path = tmp_path / "app.json"
    path.write_text('{\n  // why\n  "port": 80\n}\n', encoding="utf-8")

    result = mcp_client_module.call_tool(
        "data_schema", {"action": "validate", "file_path": str(path)}
    )

    assert result["parses"] is True
    assert "has comments (first on line 2)." in result["note"]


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


@pytest.mark.parametrize(
    ("name", "skills"),
    [
        ("setup_jyt", ["setup-jyt", "setup-schemas"]),
        ("setup_schemas", ["setup-schemas"]),
    ],
)
def test_setup_prompt_when_requested_then_gives_the_steps_of_its_skills(
    mcp_client_module: MCPClient, name: str, skills: list[str]
) -> None:
    """The skills must reach users in the installed package."""
    response = mcp_client_module.send_request("prompts/get", {"name": name})

    text = response["result"]["messages"][0]["content"]["text"]
    for skill in skills:
        content = read_skill_file(mcp_client_module, f"skill://{skill}/SKILL.md")
        # Git can check the file out with Windows line endings
        steps = content.replace("\r\n", "\n").split("---\n", 2)[2].strip()
        assert steps in text
