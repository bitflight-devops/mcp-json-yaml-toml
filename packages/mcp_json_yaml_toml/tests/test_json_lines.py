"""Tests for JSON Lines files, such as logs, through the tools."""

from __future__ import annotations

import json
from typing import TYPE_CHECKING, Any

import pytest
from fastmcp.exceptions import ToolError

from mcp_json_yaml_toml.backends.base import FormatType
from mcp_json_yaml_toml.server import data, data_diff, data_query, data_schema
from mcp_json_yaml_toml.services import schema_validation
from mcp_json_yaml_toml.tools.hook import check_changed_files

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path

    from mcp_json_yaml_toml.tests.mcp_protocol_client import MCPClient

PAGE_CHARS = 10_000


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
    (folder / "log.schema.json").write_text(json.dumps(SCHEMA), "utf-8")
    entry = {"name": "Log", "url": "log.schema.json", "fileMatch": ["logs/*.jsonl"]}
    (folder / "catalog.json").write_text(json.dumps({"schemas": [entry]}), "utf-8")
    return tmp_path / "logs" / "app.jsonl"


def write(path: Path, *lines: str) -> str:
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return str(path)


def validate(path: Path, *lines: str) -> dict[str, Any]:
    result: dict[str, Any] = data_schema("validate", write(path, *lines))
    return result


def test_outline_when_records_have_several_shapes_then_describes_them_together(
    log: Path,
) -> None:
    result = data(write(log, USER, "", TOOL, TOOL), return_type="keys")["result"]

    assert '.type  string, 3x, 18 chars, values: "tool" (2x), "user" (1x)' in result
    assert ".ms  number, 2x" in result


def test_outline_when_a_key_path_is_given_then_describes_it_in_each_record(
    log: Path,
) -> None:
    lines = ['{"a": {"b": 1}}', '{"a": {"b": 2}}']

    result = data(write(log, *lines), "a", return_type="keys")["result"]

    assert ".a.b  number, 2x" in result


@pytest.mark.parametrize("name", ["app.jsonl", "app.ndjson", "APP.JSONL"])
def test_query_when_records_match_then_returns_one_on_each_line(
    tmp_path: Path, name: str
) -> None:
    path = write(tmp_path / name, USER, TOOL, USER)

    result = data_query(path, 'select(.type == "user")')

    assert [json.loads(line) for line in result["result"].splitlines()] == [
        json.loads(USER)
    ] * 2


def test_query_when_json_is_asked_for_then_returns_a_list(log: Path) -> None:
    result = data_query(write(log, USER, TOOL), ".type", FormatType.JSON)

    assert result["result"] == ["user", "tool"]


def test_query_when_the_result_is_long_then_says_how_many_results_there_are(
    log: Path,
) -> None:
    result = data_query(write(log, *[USER] * 2000), ".")

    assert "2,000 results" in result["advisory"]


@pytest.mark.parametrize("key_path", [None, "type"])
def test_outline_when_a_line_is_cut_off_then_uses_the_others_and_names_it(
    log: Path, key_path: str | None
) -> None:
    path = write(log, USER, "", TOOL, '{"type": "us')

    result = data(path, key_path, return_type="keys")

    assert ".type  string, 2x" in result["result"]
    assert (
        "1 of 3 lines are not JSON. "
        "Line 4: Unterminated string starting at column 10" in result["advisory"]
    )


def test_query_when_a_line_is_cut_off_then_uses_the_others_and_names_it(
    log: Path,
) -> None:
    result = data_query(write(log, USER, "", '{"type": "us', TOOL), ".type")

    assert result["result"] == '"user"\n"tool"\n'
    assert "Line 3: " in result["advisory"]


@pytest.mark.parametrize("key_path", [None, "type"])
def test_outline_when_no_line_is_json_then_says_why_it_is_empty(
    log: Path, key_path: str | None
) -> None:
    result = data(write(log, "x", "y"), key_path, return_type="keys")

    assert result["result"] is None
    assert "2 of 2 lines are not JSON" in result["advisory"]


@pytest.mark.parametrize(
    ("lines", "bad"),
    [
        ([f"{USER} {USER}", TOOL], "Line 1: "),
        (['{"type":', '"user"}', TOOL], "Line 2: "),
    ],
    ids=["two values on a line", "a value on two lines"],
)
def test_query_when_yq_would_accept_the_lines_then_still_leaves_them_out(
    log: Path, lines: list[str], bad: str
) -> None:
    result = data_query(write(log, *lines), ".type")

    assert result["result"] == '"tool"\n'
    assert bad in result["advisory"]


def test_query_when_the_expression_is_wrong_then_blames_no_line(log: Path) -> None:
    with pytest.raises(ToolError, match="Query failed") as error:
        data_query(write(log, USER, "{"), ".type |")

    assert "Line" not in str(error.value)


def test_validate_when_a_json_file_has_several_values_then_does_not_parse(
    tmp_path: Path,
) -> None:
    assert validate(tmp_path / "app.json", USER, TOOL)["parses"] is False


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
        "2 of 4 lines do not fit the schema. "
        "Line 3: $.ms: closest match of 2 allowed forms: 'x' is not of type 'integer'; "
        "Line 4: $: closest match of 2 allowed forms: 'text' is a required property"
    )


def test_validate_when_a_line_is_not_json_then_still_checks_the_others(
    log: Path,
) -> None:
    result = validate(log, "{", USER, '{"type": "tool", "ms": "x"}', '{"a": NaN}')

    assert result["parses"] is False
    assert "2 of 4 lines are not JSON. Line 1: " in result["parse_error"]
    assert "Line 4: NaN" in result["parse_error"]
    assert result["schema_check"] == "invalid"
    assert "Line 3: $.ms" in result["schema_message"]


@pytest.mark.parametrize("value", ["1e400", r'"\ud800"'])
def test_validate_when_no_program_can_store_a_value_then_the_line_is_not_json(
    log: Path, value: str
) -> None:
    result = validate(log, USER, f'{{"a": {value}}}')

    assert "1 of 2 lines are not JSON. Line 2: " in result["parse_error"]


def test_validate_when_only_lines_that_are_not_json_are_wrong_then_is_not_valid(
    log: Path,
) -> None:
    result = validate(log, USER, "{")

    assert result["schema_check"] == "not checked"
    assert "Only 1 lines that are JSON were checked" in result["schema_message"]


def test_validate_when_no_line_is_json_then_blames_the_file_and_not_the_schema(
    log: Path,
) -> None:
    result = validate(log, "a", "b")

    assert "2 of 2 lines are not JSON" in result["parse_error"]
    assert result["schema_check"] == "not checked"
    assert "schema_message" not in result


def test_validate_when_one_error_is_in_most_lines_then_still_shows_a_rare_one(
    log: Path,
) -> None:
    frequent = [f'{{"type": "tool", "ms": "{n}"}}' for n in range(500)]

    message = validate(log, *frequent, '{"type": "user", "text": 1}')["schema_message"]

    assert (
        "Line 1 and 499 more like it: "
        "$.ms: closest match of 2 allowed forms: '0' is not of type 'integer'"
    ) in message
    assert (
        "Line 501: $.text: closest match of 2 allowed forms: 1 is not of type 'string'"
        in message
    )


def test_validate_when_every_line_is_wrong_in_its_own_way_then_fits_on_a_page(
    log: Path,
) -> None:
    schema = log.parents[1] / ".schemas" / "log.schema.json"
    schema.write_text('{"additionalProperties": {"type": "integer"}}', "utf-8")
    lines = [
        json.dumps({f"{n}-{key}" * 20: "x" * 500 for key in range(30)})
        for n in range(300)
    ]

    result = validate(log, *lines, *["{" * 1000] * 300)

    assert "300 of 300 lines that are JSON do not fit" in result["schema_message"]
    assert "and 292 other kinds of errors" in result["schema_message"]
    assert "300 of 600 lines are not JSON" in result["parse_error"]
    assert len(str(result)) < PAGE_CHARS


def test_validate_when_a_line_has_a_schema_key_then_uses_the_schema_of_the_file(
    log: Path,
) -> None:
    accepts_all = log.parent / "any.json"
    accepts_all.write_text('{"type": "object"}', "utf-8")
    line = json.dumps({"$schema": accepts_all.as_uri(), "type": "tool", "ms": 5})

    result = validate(log, line)

    assert result["schema_info"].name == "Log"
    assert "'$schema' was unexpected" in result["schema_message"]


def test_validate_when_the_schema_cannot_check_some_lines_then_says_which_it_checked(
    log: Path,
) -> None:
    schema = log.parents[1] / ".schemas" / "log.schema.json"
    schema.write_text(
        '{"properties": {"a": {"type": "string"}, "b": {"$ref": "#/nowhere"}}}', "utf-8"
    )

    result = validate(log, '{"a": 1}', '{"b": 1}', '{"a": "x"}')

    assert result["schema_check"] == "invalid"
    assert "1 of the first 1 lines, out of 3, do not fit" in result["schema_message"]
    assert "Cannot resolve schema reference" in result["schema_message"]


def test_validate_when_the_check_takes_too_long_then_says_how_far_it_came(
    log: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(schema_validation, "CHECK_SECONDS", 0)

    result = validate(log, USER, USER, USER)

    assert result["schema_check"] == "not checked"
    assert "Only the first 1 lines, out of 3, were checked" in result["schema_message"]


def test_diff_when_file_is_json_lines_then_refuses_it(log: Path) -> None:
    path = write(log, USER)

    with pytest.raises(ToolError, match="is a JSON Lines file"):
        data_diff(path, path)


@pytest.mark.parametrize(("formats", "allowed"), [("json", True), ("yaml", False)])
def test_query_when_formats_are_limited_then_json_lines_follow_json(
    log: Path, monkeypatch: pytest.MonkeyPatch, formats: str, allowed: bool
) -> None:
    monkeypatch.setenv("MCP_CONFIG_FORMATS", formats)
    path = write(log, USER)

    if allowed:
        assert data_query(path, ".type")["result"] == '"user"\n'
    else:
        with pytest.raises(ToolError, match="'jsonl' is not enabled"):
            data_query(path, ".type")


@pytest.mark.parametrize("command", ["", "echo x >> logs/app.jsonl"])
def test_hook_when_a_line_breaks_the_schema_then_names_the_line(
    log: Path, command: str
) -> None:
    write(log, USER, "", "{", '{"type": "tool", "ms": "x"}')

    result = check_changed_files(
        str(log.parents[1]), "" if command else str(log), command
    )

    assert "line 4: $.ms: " in result
    assert "'x' is not of type 'integer'" in result


@pytest.mark.e2e
def test_server_when_a_log_has_windows_line_ends_then_checks_and_queries_it(
    home: Path, start_server: Callable[..., MCPClient]
) -> None:
    log = home / "app.jsonl"
    log.write_bytes(f'{USER}\r\n\r\n{{"type": "tool", "ms": "x"}}\r\n'.encode())
    schema = home / "log.schema.json"
    schema.write_text(json.dumps(SCHEMA), encoding="utf-8")
    server = start_server()

    found = server.call_tool(
        "data_query", {"file_path": str(log), "expression": ".type"}
    )
    checked = server.call_tool(
        "data_schema",
        {"action": "validate", "file_path": str(log), "schema_path": str(schema)},
    )

    assert found["result"].splitlines() == ['"user"', '"tool"']
    assert "Line 3: $.ms: " in checked["schema_message"]
    assert "'x' is not of type 'integer'" in checked["schema_message"]


def test_validate_when_lines_could_have_several_forms_then_counts_those_alike(
    log: Path,
) -> None:
    text = {"type": "string"}
    schema = {"anyOf": [{"properties": {"a": text}}, {"properties": {"b": text}}]}
    (log.parent.parent / ".schemas" / "log.schema.json").write_text(
        json.dumps(schema), "utf-8"
    )

    message = validate(log, *(f'{{"a": {n}, "b": -{n}}}' for n in range(1, 501)))[
        "schema_message"
    ]

    assert message == (
        "500 of 500 lines do not fit the schema. Line 1 and 499 more like it: "
        "$: closest match of 2 allowed forms: a: 1 is not of type 'string', "
        "or b: -1 is not of type 'string'"
    )


@pytest.mark.parametrize(
    ("rule", "problem"),
    [
        ({"minimum": 1000}, "1 is less than the minimum of 1000"),
        (
            {"anyOf": [{"minimum": 1000}, {"type": "null"}, {"type": "string"}]},
            "closest match of 3 allowed forms: 1 is less than the minimum of 1000",
        ),
    ],
)
def test_validate_when_a_value_is_also_a_number_in_the_message_then_counts_its_line(
    log: Path, rule: dict[str, object], problem: str
) -> None:
    (log.parent.parent / ".schemas" / "log.schema.json").write_text(
        json.dumps({"properties": {"ms": rule}}), "utf-8"
    )

    message = validate(log, *(f'{{"ms": {n}}}' for n in range(1, 501)))[
        "schema_message"
    ]

    assert message == (
        "500 of 500 lines do not fit the schema. "
        f"Line 1 and 499 more like it: $.ms: {problem}"
    )


def test_validate_when_lines_have_a_mistake_in_a_union_inside_a_union_then_counts_them(
    log: Path,
) -> None:
    text = {"type": "string"}
    inner = {"anyOf": [{"properties": {"a": text}}, {"properties": {"b": text}}]}
    schema = {"anyOf": [{"properties": {"v": inner}}, {"properties": {"w": text}}]}
    (log.parent.parent / ".schemas" / "log.schema.json").write_text(
        json.dumps(schema), "utf-8"
    )

    message = validate(
        log, *(f'{{"v": {{"a": {n}, "b": -{n}}}, "w": {n}}}' for n in range(1, 501))
    )["schema_message"]

    assert message == (
        "500 of 500 lines do not fit the schema. Line 1 and 499 more like it: "
        "$: closest match of 3 allowed forms: v.a: 1 is not of type 'string', "
        "or v.b: -1 is not of type 'string', or w: 1 is not of type 'string'"
    )


def test_validate_when_the_same_error_is_at_other_places_of_a_list_then_counts_it_once(
    log: Path,
) -> None:
    (log.parent.parent / ".schemas" / "log.schema.json").write_text(
        json.dumps({"properties": {"a": {"items": SCHEMA}}}), "utf-8"
    )
    wrong = '{"type": "tool", "ms": "x"}'

    message = validate(log, f'{{"a": [{wrong}]}}', f'{{"a": [{USER}, {wrong}]}}')[
        "schema_message"
    ]

    assert message == (
        "2 of 2 lines do not fit the schema. Line 1 and 1 more like it: "
        "$.a[0].ms: closest match of 2 allowed forms: 'x' is not of type 'integer'"
    )
