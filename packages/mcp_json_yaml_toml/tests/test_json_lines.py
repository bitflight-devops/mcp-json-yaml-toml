"""Tests for JSON Lines files, such as logs, through the tools."""

from __future__ import annotations

import json
from typing import TYPE_CHECKING, Any

import pytest
from fastmcp.exceptions import ToolError

from mcp_json_yaml_toml.server import data, data_schema
from mcp_json_yaml_toml.tools.hook import check_changed_files

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path

    from mcp_json_yaml_toml.tests.mcp_protocol_client import MCPClient


def shape(kind: str, **properties: Any) -> dict[str, Any]:
    return {
        "type": "object",
        "properties": {"type": {"const": kind}, **properties},
        "required": ["type", *properties],
        "additionalProperties": False,
    }


SCHEMA = {
    "oneOf": [
        shape("user", text={"type": "string"}),
        shape("tool", ms={"type": "integer"}),
    ]
}
USER = '{"type": "user", "text": "hi"}'
TOOL = '{"type": "tool", "ms": 5}'


@pytest.fixture
def log(tmp_path: Path) -> Path:
    """Path of a log that a project schema association gives a schema."""
    (tmp_path / "logs").mkdir()
    folder = tmp_path / ".schemas"
    folder.mkdir()
    entry = {"name": "Log", "url": "log.schema.json", "fileMatch": ["logs/*.jsonl"]}
    (folder / "catalog.json").write_text(json.dumps({"schemas": [entry]}), "utf-8")
    log = tmp_path / "logs" / "app.jsonl"
    use_schema(log, SCHEMA)
    return log


def use_schema(log: Path, schema: dict[str, Any]) -> None:
    file = log.parent.parent / ".schemas" / "log.schema.json"
    file.write_text(json.dumps(schema), encoding="utf-8")


def write(path: Path, *lines: str) -> str:
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return str(path)


def validate(path: Path, *lines: str) -> dict[str, Any]:
    result: dict[str, Any] = data_schema("validate", write(path, *lines))
    return result


def test_validate_when_a_json_file_has_several_values_then_does_not_parse(
    tmp_path: Path,
) -> None:
    assert validate(tmp_path / "app.json", USER, TOOL)["parses"] is False


def test_find_when_a_log_takes_long_to_read_then_still_names_its_schema(
    log: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("mcp_json_yaml_toml.tools.schema.NAME_SECONDS", 0)
    path = write(log, USER)

    [found] = data_schema("find", path)["schemas"]
    saved = data_schema("associate", path, schema_url="https://a.example/log.json")

    assert (found["name"], found["used"]) == ("Log", True)
    assert saved["message"].startswith("User schema association saved, but it has no")


def test_validate_when_every_line_fits_then_is_valid(log: Path) -> None:
    result = validate(log, USER, "", TOOL)

    assert result["parses"] is True
    assert result["schema_check"] == "valid"


def test_validate_when_lines_are_wrong_then_names_their_line_and_value(
    log: Path,
) -> None:
    result = validate(
        log, USER, "", '{"type": "tool", "ms": "x"}', '{"type": "user"}', TOOL
    )

    assert result["schema_check"] == "invalid"
    assert result["schema_message"] == (
        "Of 4 lines, 2 do not fit the schema.\n"
        'Line 3: .ms is "x", and the closest of 2 forms in the schema takes a whole number.\n'
        'Line 4 does not have "text", which the closest of 2 forms in the schema requires.'
    )


def test_validate_when_a_line_is_not_json_then_still_checks_the_others(
    log: Path,
) -> None:
    result = validate(log, "{", USER, '{"type": "tool", "ms": "x"}', '{"a": NaN}')

    assert result["parses"] is False
    assert "Line 1 cannot be read: " in result["parse_error"]
    assert "Line 4 cannot be read: " in result["parse_error"]
    assert result["schema_check"] == "invalid"
    assert "Line 3: .ms is" in result["schema_message"]


def test_validate_when_no_line_is_json_then_blames_the_file_and_not_the_schema(
    log: Path,
) -> None:
    result = validate(log, "a", "b")

    assert "Line 2 cannot be read: " in result["parse_error"]
    assert result["schema_check"] == "not checked"
    assert "schema_message" not in result


def test_validate_when_a_line_has_a_schema_key_then_uses_the_schema_of_the_file(
    log: Path,
) -> None:
    accepts_all = log.parent / "any.json"
    accepts_all.write_text('{"type": "object"}', "utf-8")
    line = json.dumps({"$schema": accepts_all.as_uri(), "type": "tool", "ms": 5})

    result = validate(log, line)

    assert result["schema_info"]["name"] == "Log"
    assert '.["$schema"] is not allowed' in result["schema_message"]


@pytest.mark.parametrize(("formats", "allowed"), [("json", True), ("yaml", False)])
def test_outline_when_formats_are_limited_then_json_lines_follow_json(
    log: Path, monkeypatch: pytest.MonkeyPatch, formats: str, allowed: bool
) -> None:
    monkeypatch.setenv("MCP_CONFIG_FORMATS", formats)
    path = write(log, USER)

    if allowed:
        assert data(path)["success"]
    else:
        with pytest.raises(ToolError, match="'jsonl' is not enabled"):
            data(path)


@pytest.mark.e2e
def test_validate_when_a_log_has_windows_line_ends_then_names_the_line(
    home: Path, start_server: Callable[..., MCPClient]
) -> None:
    log = home / "app.jsonl"
    log.write_bytes(f'{USER}\r\n\r\n{{"type": "tool", "ms": "x"}}\r\n'.encode())
    schema = home / "log.schema.json"
    schema.write_text(json.dumps(SCHEMA), encoding="utf-8")

    checked = start_server().call_tool(
        "data_schema",
        {"action": "validate", "file_path": str(log), "schema_path": str(schema)},
    )

    assert 'Line 3: .ms is "x"' in checked["schema_message"]


def test_hook_when_a_line_breaks_the_schema_then_names_the_line(log: Path) -> None:
    write(log, USER, "", "{", '{"type": "tool", "ms": "x"}')

    result = check_changed_files(str(log.parents[1]), str(log))

    found = json.loads(result)["hookSpecificOutput"]["additionalContext"]
    assert 'Line 4: .ms is "x", and the closest of 2 forms in the schema takes' in found
