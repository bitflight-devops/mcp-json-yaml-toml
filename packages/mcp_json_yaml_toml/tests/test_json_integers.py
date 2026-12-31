"""Tests that integers above 2^53 in JSON and JSON Lines stay exact, through the tools."""

from __future__ import annotations

import json
from typing import TYPE_CHECKING, Any

import pytest

from mcp_json_yaml_toml.backends.base import FormatType, YQExecutionError
from mcp_json_yaml_toml.backends.yq import execute_yq
from mcp_json_yaml_toml.server import data, data_schema

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path

    from mcp_json_yaml_toml.backends.base import YQResult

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
def query(tmp_path: Path) -> Callable[[str, str], YQResult]:
    """Evaluate an expression on a JSON file."""

    def run(content: str, expression: str) -> YQResult:
        path = write(tmp_path / "a.json", content)
        return execute_yq(expression, input_file=path, input_format=FormatType.JSON)

    return run


@pytest.mark.parametrize(
    ("content", "expression", "expected"),
    [
        (RECORDS, ".", json.loads(RECORDS)),
        (RECORDS, '.["items"][-1].id', OTHER_ID),
        (RECORDS, ".items[0]", {"id": ID, "n": "a"}),
        (f"[{ID}, {OTHER_ID}]", ".", [ID, OTHER_ID]),
        (f"[{ID}, {OTHER_ID}]", ".[1]", OTHER_ID),
        (f"[{10**16 + 1}, {10**17 + 1}]", ".", [10**16 + 1, 10**17 + 1]),
        (str(ID), ".", ID),
        (f"[-{ID}, {MAX_64_BIT}, {-(2**63)}]", ".", [-ID, MAX_64_BIT, -(2**63)]),
        (f'// {ID}\n{{"id": {ID}, /* {ID}: */}}', ".id", ID),
        (f'{{"id": {ID} // the id: it is long\n}}', ".id", ID),
        (f'{{"big": {ABOVE_64_BIT}}}', ".big", ABOVE_64_BIT),
        (f'{{"a": {{"big": {-ABOVE_64_BIT}}}}}', ".a.big", -ABOVE_64_BIT),
        # The longest integer that Python reads
        (f'{{"big": {10**4299}}}', ".big", 10**4299),
    ],
)
def test_execute_yq_when_a_path_leads_to_long_integers_then_result_is_exact(
    query: Any, content: str, expression: str, expected: Any
) -> None:
    response = query(content, expression)

    assert response.data == expected
    assert response.rounded is None


def test_execute_yq_when_long_digits_are_no_integer_then_they_do_not_change(
    query: Any,
) -> None:
    content = (
        f'{{"id": {ID}, "{ID}": "{ID}", "text": "a \\"{ID}\\": {ID}, // {ID}",'
        ' "time": 1767000000000001, "part": 0.12345678901234567, "big": 1.5e300}'
    )

    assert query(content, ".").data == json.loads(content)


@pytest.mark.parametrize(
    ("content", "expression", "rounded", "result"),
    [
        # Any expression but a path runs on the file as yq reads it
        (f'{{"a": {ID}}}', ".a + 0", ID, float(ID)),
        (f'{{"a": {ID}}}', ".a | tostring | [.]", ID, [str(ID - 1)]),
        (f'{{"a": {ID}}}', "[.a] | max", ID, float(ID)),
        (f'{{"a": {ID}}}', ".a # the one", ID, float(ID)),
        (f'{{"a": {ID}}}', ".a | select(. > 0)", ID, float(ID)),
        (f'{{"a": {ID}}}', "to_entries | .[0].value", ID, float(ID)),
        (f'{{"a": {ID}, "b": 5}}', ".a, .b", ID, [float(ID), 5]),
        (f'{{"a": {MAX_64_BIT}}}', ".a + 1", MAX_64_BIT, float(2**63)),
        (f'{{"a": {ABOVE_64_BIT}}}', ".a + 0", ABOVE_64_BIT, float(ABOVE_64_BIT)),
        # A path on a file that no mapping can hold also goes to yq
        (f'{{"a": {ID}, "a": 5}}', ".a", ID, 5),
        (f'{{\n  // {OTHER_ID}\n  "a": {ID}, "a": 5,\n}}', ".a", ID, 5),
        (rf'{{"\ud83d": {ID}, "b": 5}}', ".b", ID, 5),
    ],
)
def test_execute_yq_when_yq_has_to_round_then_result_names_the_integer(
    query: Any, content: str, expression: str, rounded: int, result: float
) -> None:
    response = query(content, expression)

    assert response.data == result
    assert response.rounded == str(rounded)


@pytest.mark.parametrize("expression", ["max + 1", f"min == {ID}", ".[0]) | (."])
def test_execute_yq_when_yq_refuses_the_expression_then_long_integers_do_not_hide_it(
    query: Any, expression: str
) -> None:
    with pytest.raises(YQExecutionError, match="yq"):
        query(f"[{ID}, {OTHER_ID}]", expression)


def test_outline_when_rounded_integer_is_very_long_then_advisory_shows_its_start(
    tmp_path: Path,
) -> None:
    path = write(tmp_path / "a.json", f'{{"a": {"7" * 200}, "a": 1}}')

    assert f"{'7' * 40}... here" in data(path)["advisory"]


def test_execute_yq_when_number_is_a_key_then_file_is_still_refused(query: Any) -> None:
    with pytest.raises(YQExecutionError, match="looking for beginning of object key"):
        query(f"{{{ID} /* a key */ : 1}}", ".")


def test_outline_when_file_is_not_utf8_then_long_integer_is_exact(
    tmp_path: Path,
) -> None:
    path = tmp_path / "a.json"
    path.write_bytes(b'{"id": %d, "name": "caf\xe9"}' % ID)

    assert data(str(path), "id")["result"].endswith(f"values: {ID}")


@pytest.mark.parametrize("bad_line", ["", '{"id": 11'])
def test_outline_when_json_lines_have_long_integers_then_values_are_exact(
    tmp_path: Path, bad_line: str
) -> None:
    records = "".join(f'{{"id": {n}}}\n' for n in (ID, ID, OTHER_ID))
    path = write(tmp_path / "log.jsonl", records + bad_line)

    outline = data(path, "id")["result"]

    assert outline == (f".id  number, 3x, 57 chars, values: {ID} (2x), {OTHER_ID} (1x)")


@pytest.mark.parametrize("key", ['a"b', "a\\b"])
def test_data_when_key_is_escaped_then_more_than_64_bits_are_exact(
    tmp_path: Path, key: str
) -> None:
    path = write(tmp_path / "a.json", json.dumps({key: ABOVE_64_BIT}))

    response = data(path, key_path=json.dumps(key))

    assert response["result"].endswith(f"values: {ABOVE_64_BIT}")
    assert response["advisory"] is None


def test_data_when_key_has_a_wildcard_then_response_names_the_integer(
    tmp_path: Path,
) -> None:
    content = f'{{"a*": {{"id": {ID}}}}}'
    path = write(tmp_path / "a.json", content)

    response = data(path, key_path='"a*".id')

    assert response["result"].endswith(f"values: {ID - 1}")
    assert f"rounded the integer {ID} here" in response["advisory"]


def test_outline_when_json_has_long_integers_then_values_are_exact(
    tmp_path: Path,
) -> None:
    path = write(tmp_path / "a.json", f'{{"id": {ID}, "big": {ABOVE_64_BIT}}}')

    outline = data(path)["result"]

    assert f".id  number, 1x, 19 chars, values: {ID}" in outline
    assert f".big  number, 1x, 30 chars, values: {ABOVE_64_BIT}" in outline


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
