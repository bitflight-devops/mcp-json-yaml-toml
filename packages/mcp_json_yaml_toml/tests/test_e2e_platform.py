from __future__ import annotations

import json
import os
import platform
import re
import shutil
from concurrent.futures import ThreadPoolExecutor
from typing import TYPE_CHECKING

import pytest

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path

    from mcp_json_yaml_toml.tests.mcp_protocol_client import MCPClient

pytestmark = pytest.mark.e2e

PORT_MUST_BE_TEXT = json.dumps({"properties": {"port": {"type": "string"}}})


def test_first_query_when_two_servers_have_no_yq_then_home_holds_one(
    home: Path, start_server: Callable[..., MCPClient]
) -> None:
    (home / "app.yaml").write_text("port: 80\n", encoding="utf-8")
    path_without_yq = os.pathsep.join(
        directory
        for directory in os.environ["PATH"].split(os.pathsep)
        if not shutil.which("yq", path=directory)
    )
    servers = [
        start_server(
            PATH=path_without_yq,
            YQ_BINARY_PATH="",
            YQ_VERSION="",
            # A checkout asks git for its version, but git may share a directory with yq
            SETUPTOOLS_SCM_PRETEND_VERSION="0",
        )
        for _ in range(2)
    ]

    def query(server: MCPClient) -> str:
        result = server.call_tool(
            "data_query", {"file_path": str(home / "app.yaml"), "expression": ".port"}
        )
        return result["result"].strip()

    with ThreadPoolExecutor() as pool:
        assert list(pool.map(query, servers)) == ["80", "80"]

    # Windows cannot delete the lock file while the other server has it open
    ignored = ".lock" if os.name == "nt" else None
    installed = [
        file.name
        for file in (home / ".local" / "bin").iterdir()
        if file.suffix != ignored
    ]
    extension = r"\.exe" if os.name == "nt" else ""
    assert len(installed) == 1
    assert re.fullmatch(
        rf"yq-{platform.system().lower()}-\w+-v[\d.]+{extension}", installed[0]
    )


def test_validate_when_editor_extension_has_schema_then_applies_it(
    home: Path, start_server: Callable[..., MCPClient]
) -> None:
    extension = home / ".vscode" / "extensions" / "acme.widget-1.0.0"
    extension.mkdir(parents=True)
    (extension / "package.json").write_text(
        json.dumps({
            "contributes": {
                "jsonValidation": [
                    {"fileMatch": "widget.json", "url": "./widget.schema.json"}
                ]
            }
        }),
        encoding="utf-8",
    )
    (extension / "widget.schema.json").write_text(PORT_MUST_BE_TEXT, encoding="utf-8")
    widget = home / "widget.json"
    widget.write_text('{"port": 80}', encoding="utf-8")

    result = start_server().call_tool(
        "data_schema", {"action": "validate", "file_path": str(widget)}
    )

    assert result["overall_valid"] is False
    assert "$.port" in result["schema_message"]


def test_validate_when_schema_is_in_second_cache_dir_then_applies_it(
    home: Path, start_server: Callable[..., MCPClient]
) -> None:
    cache_dirs = [home / "first", home / "second"]
    for directory in cache_dirs:
        directory.mkdir()
    (cache_dirs[1] / "widget.schema.json").write_text(
        PORT_MUST_BE_TEXT, encoding="utf-8"
    )
    widget = home / "widget.json"
    widget.write_text(
        '{"$schema": "https://schemas.invalid/widget.schema.json", "port": 80}',
        encoding="utf-8",
    )

    result = start_server(
        MCP_SCHEMA_CACHE_DIRS=os.pathsep.join(map(str, cache_dirs))
    ).call_tool("data_schema", {"action": "validate", "file_path": str(widget)})

    assert result["overall_valid"] is False
    assert "$.port" in result["schema_message"]


@pytest.mark.parametrize("newline", [b"\n", b"\r\n"], ids=["lf", "crlf"])
def test_set_when_file_has_line_endings_then_keeps_them(
    mcp_client_module: MCPClient, tmp_path: Path, newline: bytes
) -> None:
    config = tmp_path / "app.yaml"
    config.write_bytes(b"# server\nport: 80\nhost: a\n".replace(b"\n", newline))

    mcp_client_module.call_tool(
        "data",
        {
            "file_path": str(config),
            "operation": "set",
            "key_path": "port",
            "value": "90",
        },
    )

    assert config.read_bytes() == b"# server\nport: 90\nhost: a\n".replace(
        b"\n", newline
    )


@pytest.mark.parametrize(
    ("existing", "newline"),
    [(None, b"\n"), (b"old: 1\n", b"\n"), (b"old: 1\r\n", b"\r\n")],
    ids=["new-file", "lf", "crlf"],
)
@pytest.mark.parametrize("tool", ["data_convert", "data_merge"])
def test_output_file_when_written_then_keeps_its_line_endings(
    mcp_client_module: MCPClient,
    tmp_path: Path,
    tool: str,
    existing: bytes | None,
    newline: bytes,
) -> None:
    source = tmp_path / "source.json"
    source.write_text('{"port": 80, "host": "a"}', encoding="utf-8")
    output = tmp_path / "output.yaml"
    if existing is not None:
        output.write_bytes(existing)
    inputs = (
        {"file_path": str(source)}
        if tool == "data_convert"
        else {"file_path1": str(source), "file_path2": str(source)}
    )

    mcp_client_module.call_tool(
        tool, {**inputs, "output_format": "yaml", "output_file": str(output)}
    )

    assert output.read_bytes() == b"port: 80\nhost: a\n".replace(b"\n", newline)


@pytest.mark.parametrize(
    "value", ["Zürich ✓", pytest.param("ü" * 100_000, id="longer-than-a-command-line")]
)
def test_set_when_value_is_hard_to_pass_to_yq_then_writes_it(
    mcp_client_module: MCPClient, tmp_path: Path, value: str
) -> None:
    config = tmp_path / "app.json"
    config.write_text('{"city": ""}', encoding="utf-8")

    mcp_client_module.call_tool(
        "data",
        {
            "file_path": str(config),
            "operation": "set",
            "key_path": "city",
            "value": json.dumps(value),
        },
    )

    assert json.loads(config.read_bytes()) == {"city": value}


def test_query_when_path_starts_with_tilde_then_reads_from_home(
    home: Path, start_server: Callable[..., MCPClient]
) -> None:
    (home / "app.yaml").write_text("port: 80\n", encoding="utf-8")

    result = start_server().call_tool(
        "data_query", {"file_path": "~/app.yaml", "expression": ".port"}
    )

    assert result["result"].strip() == "80"
