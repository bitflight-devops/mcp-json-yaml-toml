"""Tests that integers above 2^53 in JSON and JSON Lines stay exact, through the tools."""

from __future__ import annotations

import json
import subprocess
import tomllib
from typing import TYPE_CHECKING, Any

import pytest
from fastmcp.exceptions import ToolError

from mcp_json_yaml_toml.backends import yq_process
from mcp_json_yaml_toml.backends.base import FormatType
from mcp_json_yaml_toml.server import data, data_diff, data_query, data_schema

if TYPE_CHECKING:
    from pathlib import Path

    from mcp_json_yaml_toml.tests.mcp_protocol_client import MCPClient

# yq alone reads both as 1100000000000000000
ID = 1100000000000000001
OTHER_ID = 1100000000000000003
MAX_64_BIT = 2**63 - 1
ABOVE_64_BIT = 123456789012345678901234567890
RECORDS = f'{{"items": [{{"id": {ID}, "n": "a"}}, {{"id": {OTHER_ID}, "n": "b"}}]}}'


def write(path: Path, content: str) -> str:
    path.write_text(content, encoding="utf-8")
    return str(path)


@pytest.fixture
def query(tmp_path: Path) -> Any:
    """Run ``data_query`` on JSON text."""

    def run(content: str, expression: str, **options: Any) -> Any:
        return data_query(write(tmp_path / "a.json", content), expression, **options)

    return run


@pytest.mark.parametrize(
    ("content", "expression", "expected"),
    [
        (RECORDS, ".items[].id", [ID, OTHER_ID]),
        (RECORDS, '.["items"][-1].id', OTHER_ID),
        (RECORDS, f".items[] | select(.id == {OTHER_ID}) | .n", "b"),
        (RECORDS, f".items[] | select(.id > {ID}) | .n", "b"),
        (RECORDS, ".items | sort_by(.id) | reverse | .[0].id", OTHER_ID),
        (RECORDS, "[.items[].id] | max", OTHER_ID),
        (RECORDS, ".items | group_by(.id) | length", 2),
        (RECORDS, ".items[0].id + 1", ID + 1),
        (RECORDS, ".items[0].id % 10", 1),
        (RECORDS, ".items[0].id | tag", "!!int"),
        (RECORDS, ".items[0].id | length", 19),
        (RECORDS, ".items[0].id | to_string", str(ID)),
        (RECORDS, '"id-\\(.items[0].id)"', f"id-{ID}"),
        (RECORDS, ".items[0].id # the first", ID),
        (f"[{ID}, {OTHER_ID}]", "first", ID),
        (f"[{ID}, {OTHER_ID}]", f"first == {ID}", True),
        (f"[{ID}, {OTHER_ID}]", "# all of them", [ID, OTHER_ID]),
        (f"[{10**16 + 1}, {10**17 + 1}]", ".[]", [10**16 + 1, 10**17 + 1]),
        (str(ID), ".", ID),
        (str(ID), ". - 1", ID - 1),
        (f"[-{ID}, {MAX_64_BIT}, {-(2**63)}]", ".[]", [-ID, MAX_64_BIT, -(2**63)]),
        (f"[-{ID}, {MAX_64_BIT}, {-(2**63)}]", "sort | .[1]", -ID),
        (f"[{2**53 + 1}, {10**16 - 1}]", ".[] | . + 0", [2**53 + 1, 10**16 - 1]),
        (f'// {ID}\n{{"id": {ID}, /* {ID}: */}}', ".id", ID),
        (f'{{"id": {ID}, /* {ID}: */}}', ".id + 1", ID + 1),
        (str(ID), 'select(strenv(PATH) != "") | . + 1', ID + 1),
        (f'{{"id": {ID} // the id: it is long\n}}', ".id", ID),
    ],
)
def test_query_when_json_has_long_integers_then_result_is_exact(
    query: Any, content: str, expression: str, expected: Any
) -> None:
    response = query(content, expression)

    assert response["result"] == expected
    assert response["advisory"] is None


@pytest.mark.parametrize("expression", [".", "select(true)"])
def test_query_when_long_digits_are_no_integer_then_they_do_not_change(
    query: Any, expression: str
) -> None:
    content = (
        f'{{"id": {ID}, "{ID}": "{ID}", "text": "a \\"{ID}\\": {ID}, // {ID}",'
        ' "time": 1767000000000001, "part": 0.12345678901234567, "big": 1.5e300}'
    )

    result = query(content, expression, output_format=FormatType.JSON)["result"]

    assert result == json.loads(content)


@pytest.mark.parametrize("path", [".big", ".", ".list[0].big"])
def test_query_when_plain_path_leads_to_more_than_64_bits_then_result_is_exact(
    query: Any, path: str
) -> None:
    content = f'{{"big": {ABOVE_64_BIT}, "list": [{{"big": {-ABOVE_64_BIT}}}]}}'
    expected = json.loads(content)

    response = query(content, path)

    values = {
        ".": expected,
        ".big": expected["big"],
        ".list[0].big": expected["list"][0]["big"],
    }
    assert response["result"] == values[path]
    assert response["advisory"] is None


@pytest.mark.parametrize(
    ("content", "expression", "rounded", "result"),
    [
        # yq has no integers above 64 bits
        (f'{{"a": {ABOVE_64_BIT}}}', ".a | . + 0", ABOVE_64_BIT, float(ABOVE_64_BIT)),
        (f'{{"a": {MAX_64_BIT}}}', ".a + 1", MAX_64_BIT, float(2**63)),
        (f'{{"a": {2**63}}}', ".a | . + 0", 2**63, float(2**63)),
        # yq cannot reach the first of two values that have the same key
        (f'{{"a": {ID}, "a": 5}}', "to_entries | .[0].value + 1", ID, ID),
        (f'{{"a": {ID}, "a": 5}}', "to_entries | .[0].value | tag", ID, "!!int"),
        (f'{{"a": {ID}, /* 1 */ "a": 5}}', "to_entries | length", ID, 2),
        (f'[{{"a": {{"b": {ID}, "b": 5}}}}, {{}}]', ".[0].a.b | . + 0", ID, 5),
        # yq reads both keys as U+FFFD
        (
            rf'{{"\ud83d": {ID}, "\ude00": 5}}',
            "to_entries | .[0].value | tag",
            ID,
            "!!int",
        ),
        (f"[{ID}]", f".[0] | . + 0 #{'x' * 40_000}", ID, ID - 1),
    ],
)
def test_query_when_yq_has_to_round_then_response_names_the_integer(
    query: Any, content: str, expression: str, rounded: int, result: float
) -> None:
    response = query(content, expression)

    assert response["result"] == result
    assert f"rounded the integer {rounded} here" in response["advisory"]


@pytest.mark.parametrize("expression", ["max + 1", f"min == {ID}", ".[0]) | (."])
def test_query_when_yq_refuses_the_expression_then_long_integers_do_not_hide_it(
    query: Any, expression: str
) -> None:
    with pytest.raises(ToolError, match="yq"):
        query(f"[{ID}, {OTHER_ID}]", expression)


@pytest.mark.parametrize("expression", [".", "select(true)"])
def test_query_when_output_is_xml_then_long_attribute_keeps_its_quotes(
    query: Any, expression: str
) -> None:
    content = f'{{"a": {{"+@id": {ID}, "b": {ID}}}}}'

    result = query(content, expression, output_format=FormatType.XML)["result"]

    assert result == f'<a id="{ID}">\n  <b>{ID}</b>\n</a>\n'


@pytest.mark.parametrize(
    "expression", ["[filename]", "{filename: 1}", "[eval(.query)]"]
)
def test_query_when_expression_reads_the_filename_then_result_has_it(
    query: Any, tmp_path: Path, expression: str
) -> None:
    response = query(f'{{"id": {ID}, "query": "filename"}}', expression)

    assert str(tmp_path / "a.json") in response["result"]
    assert f"rounded the integer {ID} here" in response["advisory"]


def test_query_when_exact_run_takes_too_long_then_only_a_path_waits_for_it(
    query: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(yq_process, "EXACT_RUN_SECONDS", 0)

    response = query(f'{{"id": {ID}}}', ".id | . + 0")

    assert response["result"] == ID - 1
    assert f"rounded the integer {ID} here" in response["advisory"]
    assert query(f'{{"id": {ID}}}', ".id")["result"] == ID


@pytest.fixture
def yq_runs(monkeypatch: pytest.MonkeyPatch) -> list[list[str]]:
    """Collect the command of every run of yq, to see what a query costs."""
    commands: list[list[str]] = []
    run = yq_process.run_yq_subprocess

    def collect(command: list[str], *arguments: Any, **options: Any) -> Any:
        commands.append(command)
        return run(command, *arguments, **options)

    monkeypatch.setattr(yq_process, "run_yq_subprocess", collect)
    return commands


def test_query_when_file_is_over_the_size_limit_then_no_exact_run_is_tried(
    query: Any, yq_runs: list[list[str]], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(yq_process, "MAX_EXACT_CHARS", 10)

    response = query(RECORDS, ".items[0].id | . + 0")

    assert response["result"] == ID - 1
    assert f"rounded the integer {ID} here" in response["advisory"]
    assert len(yq_runs) == 1


def test_query_when_file_is_over_the_size_limit_then_a_path_is_still_exact(
    query: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(yq_process, "MAX_EXACT_CHARS", 10)

    response = query(RECORDS, ".items[].id")

    assert response["result"] == [ID, OTHER_ID]
    assert response["advisory"] is None


@pytest.mark.parametrize("word", ["filename", "eval"])
def test_query_when_a_string_holds_filename_or_eval_then_result_is_exact(
    query: Any, word: str
) -> None:
    content = f'{{"items": [{{"id": {ID}, "n": "a {word} b"}}]}}'

    response = query(content, f'.items[] | select(.n == "a {word} b") | .id')

    assert response["result"] == ID
    assert response["advisory"] is None


def test_query_when_a_path_takes_too_long_then_fails_at_the_first_limit(
    query: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    limits = []

    def time_out(command: list[str], *_: object, timeout: int, **__: object) -> None:
        limits.append(timeout)
        raise subprocess.TimeoutExpired(command, timeout)

    monkeypatch.setattr(yq_process.subprocess, "run", time_out)
    # Finding yq can run it too, to get its version
    monkeypatch.setattr(yq_process, "get_yq_binary_path", lambda: "yq")

    with pytest.raises(ToolError, match="timed out after 30 seconds"):
        query(f'{{"id": {ID}}}', ".id")

    assert limits == [30]


def test_query_when_toml_output_is_rounded_then_response_names_the_integer(
    query: Any,
) -> None:
    content = f'{{"a": {{"id": {ID}, "big": {ABOVE_64_BIT}}}}}'

    response = query(content, ".a | select(true)", output_format=FormatType.TOML)

    assert tomllib.loads(response["result"]) == {"id": ID, "big": float(ABOVE_64_BIT)}
    assert f"rounded the integer {ABOVE_64_BIT} here" in response["advisory"]


def test_query_when_rounded_integer_is_very_long_then_response_shows_its_start(
    query: Any,
) -> None:
    response = query("[" + "7" * 200 + "]", "length")

    assert f"{'7' * 40}... here" in response["advisory"]


@pytest.mark.parametrize("expression", [".items[0]", '.items[] | select(.n == "a")'])
def test_query_when_output_is_yaml_or_toml_then_long_integer_is_a_number(
    query: Any, expression: str
) -> None:
    as_yaml = query(RECORDS, expression, output_format=FormatType.YAML)["result"]
    as_toml = query(RECORDS, expression, output_format=FormatType.TOML)["result"]

    assert as_yaml == f"id: {ID}\nn: a\n"
    assert tomllib.loads(as_toml) == {"id": ID, "n": "a"}


@pytest.mark.parametrize("expression", [".", ".[] | select(.id > 0)"])
def test_query_when_result_has_pages_then_every_long_integer_is_exact(
    query: Any, expression: str
) -> None:
    records = [{"id": ID + i} for i in range(1000)]
    text, cursor = "", None
    while True:
        response = query(json.dumps(records), expression, cursor=cursor)
        text += response["result"]
        cursor = response["nextCursor"]
        if cursor is None:
            break

    assert json.loads(text) == records


def test_query_when_number_is_a_key_then_file_is_still_refused(query: Any) -> None:
    with pytest.raises(ToolError, match="looking for beginning of object key"):
        query(f"{{{ID} /* a key */ : 1}}", ".")


def test_query_when_file_is_not_utf8_then_long_integer_is_exact(tmp_path: Path) -> None:
    path = tmp_path / "a.json"
    path.write_bytes(b'{"id": %d, "name": "caf\xe9"}' % ID)

    assert data_query(str(path), ".id")["result"] == ID


@pytest.mark.parametrize("bad_line", ["", '{"id": 11'])
def test_query_when_json_lines_have_long_integers_then_each_line_is_exact(
    tmp_path: Path, bad_line: str
) -> None:
    lines = f'{{"id": {ID}, "n": "a"}}\n{{"id": {OTHER_ID}, "n": "b"}}\n{bad_line}'
    path = write(tmp_path / "log.jsonl", lines)

    assert data_query(path, ".id")["result"] == f"{ID}\n{OTHER_ID}\n"
    found = data_query(path, f"select(.id == {OTHER_ID}) | .n")["result"]
    assert found.strip() == '"b"'


@pytest.mark.parametrize("key", ['a"b', "a\\b"])
def test_data_when_key_is_escaped_then_more_than_64_bits_are_exact(
    tmp_path: Path, key: str
) -> None:
    path = write(tmp_path / "a.json", json.dumps({key: ABOVE_64_BIT}))

    response = data(path, key_path=json.dumps(key))

    assert response["result"] == ABOVE_64_BIT
    assert response["advisory"] is None


def test_data_when_key_has_a_wildcard_then_long_integer_is_exact(
    tmp_path: Path,
) -> None:
    content = f'{{"a*": {{"id": {ID}, "big": {ABOVE_64_BIT}}}}}'
    path = write(tmp_path / "a.json", content)

    assert data(path, key_path='"a*".id')["result"] == ID
    outline = data(path, key_path='"a*"', return_type="keys")
    assert f".id  number, 1x, 19 chars, values: {ID}" in outline["result"]
    assert f"rounded the integer {ABOVE_64_BIT} here" in outline["advisory"]


def test_outline_when_json_has_long_integers_then_values_are_exact(
    tmp_path: Path,
) -> None:
    path = write(tmp_path / "a.json", f'{{"id": {ID}, "big": {ABOVE_64_BIT}}}')

    outline = data(path, return_type="keys")["result"]

    assert f".id  number, 1x, 19 chars, values: {ID}" in outline
    assert f".big  number, 1x, 30 chars, values: {ABOVE_64_BIT}" in outline


@pytest.mark.parametrize("ignore_order", [False, True])
def test_diff_when_only_a_long_id_differs_then_files_are_different(
    tmp_path: Path, ignore_order: bool
) -> None:
    first = write(tmp_path / "a.json", f"[{ID}, {ABOVE_64_BIT}]")
    second = write(tmp_path / "b.json", f"[{OTHER_ID}, {ABOVE_64_BIT}]")

    response = data_diff(first, second, ignore_order=ignore_order)

    assert response["differences"] == {
        "values_changed": {"root[0]": {"old_value": ID, "new_value": OTHER_ID}}
    }


def test_diff_when_system_stops_yq_then_files_are_not_called_identical(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    first = write(tmp_path / "a.json", f"[{ID}]")
    second = write(tmp_path / "b.json", f"[{OTHER_ID}]")
    run = yq_process.run_yq_subprocess

    def stop_first_run(
        command: list[str], input_data: str | None, *options: Any
    ) -> subprocess.CompletedProcess[bytes]:
        if input_data is not None:
            return subprocess.CompletedProcess(command, -9, b"", b"")
        return run(command, input_data, *options)

    monkeypatch.setattr(yq_process, "run_yq_subprocess", stop_first_run)

    with pytest.raises(ToolError, match="Diff failed"):
        data_diff(first, second)


@pytest.mark.parametrize(
    ("rule", "right", "wrong"),
    [
        ({"enum": [ID, OTHER_ID]}, ID, ID + 1),
        ({"const": ID}, ID, ID - 1),
        ({"minimum": ID}, ID, ID - 1),
        ({"const": ABOVE_64_BIT}, ABOVE_64_BIT, ABOVE_64_BIT + 1),
    ],
)
def test_validate_when_schema_names_a_long_id_then_only_that_id_is_valid(
    tmp_path: Path, rule: dict[str, Any], right: int, wrong: int
) -> None:
    schema = write(tmp_path / "s.json", json.dumps({"properties": {"id": rule}}))

    def check(value: int) -> Any:
        path = write(tmp_path / "a.json", f'{{"id": {value}}}')
        return data_schema("validate", path, schema_path=schema)

    assert check(right)["schema_check"] == "valid"
    response = check(wrong)
    assert response["schema_check"] == "invalid"
    assert str(right) in response["schema_message"]


@pytest.mark.protocol
def test_query_when_client_uses_the_protocol_then_long_integer_is_exact(
    mcp_client_module: MCPClient, tmp_path: Path
) -> None:
    path = write(tmp_path / "a.json", RECORDS)

    result = mcp_client_module.call_tool(
        "data_query", {"file_path": path, "expression": ".items[].id"}
    )

    assert result["result"] == [ID, OTHER_ID]
