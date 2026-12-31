"""Tests that integers above 2^53 in JSON and JSON Lines stay exact, through the tools."""

from __future__ import annotations

import json
from typing import TYPE_CHECKING, Any

import pytest
from fastmcp.exceptions import ToolError

from mcp_json_yaml_toml.backends.base import FormatType, YQExecutionError
from mcp_json_yaml_toml.backends.yq import execute_yq
from mcp_json_yaml_toml.server import data, data_diff, data_schema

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


@pytest.mark.parametrize("ignore_order", [False, True])
def test_diff_when_only_a_long_id_differs_then_files_are_different(
    tmp_path: Path, ignore_order: bool
) -> None:
    first = write(tmp_path / "a.json", f"[{ID}, {ABOVE_64_BIT}]")
    second = write(tmp_path / "b.json", f"[{OTHER_ID}, {ABOVE_64_BIT}]")

    response = data_diff(first, second, ignore_order=ignore_order)

    assert response["differences"] == {
        "values_changed": {
            "root[0]": {
                "old_value": f"{ID} (integer)",
                "new_value": f"{OTHER_ID} (integer)",
            }
        }
    }
    assert f"such as {OTHER_ID}, as text" in response["advisory"]


@pytest.mark.parametrize("ignore_order", [False, True])
def test_diff_when_long_ids_become_text_then_old_and_new_look_different(
    tmp_path: Path, ignore_order: bool
) -> None:
    first = write(tmp_path / "a.json", f"[{ID}, {OTHER_ID}]")
    second = write(tmp_path / "b.json", f'["{ID}", "{OTHER_ID}"]')

    differences = data_diff(first, second, ignore_order=ignore_order)["differences"]

    [changes] = differences.values()
    values = [(c["old_value"], c["new_value"]) for c in changes.values()]
    assert sorted(values) == [
        (f"{ID} (integer)", str(ID)),
        (f"{OTHER_ID} (integer)", str(OTHER_ID)),
    ]


def test_diff_when_an_integer_is_larger_than_any_float_then_it_is_still_compared(
    tmp_path: Path,
) -> None:
    first = write(tmp_path / "a.json", f'{{"n": {10**400}}}')
    second = write(tmp_path / "b.json", '{"n": 1.5}')

    changes = data_diff(first, second)["differences"]["type_changes"]

    assert changes["root['n']"]["old_value"] == f"{10**400} (integer)"


def test_diff_when_ignore_order_cannot_compare_an_integer_then_error_says_so(
    tmp_path: Path,
) -> None:
    first = write(tmp_path / "a.json", f"[{10**400}, 1]")
    second = write(tmp_path / "b.json", "[5, 1]")

    with pytest.raises(ToolError, match=r"more than 308 digits.*without ignore_order"):
        data_diff(first, second, ignore_order=True)


@pytest.mark.parametrize("ignore_order", [False, True])
def test_diff_when_yq_rounds_the_yaml_side_then_response_names_its_integer(
    tmp_path: Path, ignore_order: bool
) -> None:
    first = write(tmp_path / "a.json", f"[{ABOVE_64_BIT}, 1]")
    second = write(tmp_path / "b.yaml", f"[{ABOVE_64_BIT}, 1]\n")

    advisory = data_diff(first, second, ignore_order=ignore_order)["advisory"]

    assert f"may have rounded the integer {ABOVE_64_BIT} of {second}" in advisory


@pytest.mark.parametrize(
    "digits",
    [
        f"+{ABOVE_64_BIT}",
        f"-0_0{ABOVE_64_BIT}",
        "1_000_000_000_000_000_000_001",
        "-9300000000000000001",
        "-0_9300000000000000001",
    ],
)
@pytest.mark.parametrize("encoding", ["utf-8", "utf-16"])
def test_diff_when_yaml_writes_a_rounded_integer_differently_then_names_it(
    tmp_path: Path, digits: str, encoding: str
) -> None:
    first, second = tmp_path / "a.json", tmp_path / "b.yaml"
    first.write_text(f'{{"n": {int(digits)}}}', encoding="utf-8")
    second.write_text(f"n: {digits}\n", encoding=encoding)

    advisory = data_diff(str(first), str(second))["advisory"]

    assert f"may have rounded the integer {digits} of {second}" in advisory


def test_diff_when_a_yaml_comment_has_thousands_of_zeros_then_still_compares(
    tmp_path: Path,
) -> None:
    first = write(tmp_path / "a.json", '{"n": 1e21}')
    second = write(tmp_path / "b.yaml", f"# {'0' * 5000}{10**21}\nn: 1e21\n")

    assert data_diff(first, second)["has_differences"] is False


@pytest.mark.parametrize("ignore_order", [False, True])
def test_diff_when_yaml_records_hold_equal_long_integers_then_files_are_identical(
    tmp_path: Path, ignore_order: bool
) -> None:
    records = json.dumps([{"id": i, "wei": i * 10**21} for i in range(1, 4)])
    first = write(tmp_path / "a.json", records)
    second = write(tmp_path / "b.yaml", records)

    response = data_diff(first, second, ignore_order=ignore_order)

    assert response["has_differences"] is False
    assert response["advisory"] is None


def test_diff_when_large_numbers_are_no_integers_then_they_do_not_change(
    tmp_path: Path,
) -> None:
    first = write(tmp_path / "a.json", '{"n": 6.02e23}')
    second = write(tmp_path / "b.yaml", "n: 6.03e23\n")

    response = data_diff(first, second)

    assert response["differences"]["values_changed"] == {
        "root['n']": {"old_value": 6.02e23, "new_value": 6.03e23}
    }
    assert response["advisory"] is None


@pytest.mark.parametrize("ignore_order", [False, True])
@pytest.mark.parametrize(
    ("integer", "number"), [(10**21, "1e21"), (10**19, "10000000000000000000.0")]
)
def test_diff_when_equal_long_numbers_are_written_differently_then_files_are_identical(
    tmp_path: Path, integer: int, number: str, ignore_order: bool
) -> None:
    first = write(tmp_path / "a.json", f'{{"wei": [{integer}, 1]}}')
    second = write(tmp_path / "b.json", f'{{"wei": [{number}, 1]}}')

    response = data_diff(first, second, ignore_order=ignore_order)

    assert response["has_differences"] is False


@pytest.mark.parametrize("ignore_order", [False, True])
@pytest.mark.parametrize(
    ("name", "before", "after"),
    [
        ("a.json", '{"x": 1e21}', '{"x": 1e21, "z": 1000000000000000000000}'),
        ("a.toml", "x = 1e18\n", "x = 1e18\nz = 1000000000000000000\n"),
    ],
)
def test_diff_when_an_added_integer_equals_a_float_then_only_the_integer_is_new(
    tmp_path: Path, name: str, before: str, after: str, ignore_order: bool
) -> None:
    first, second = tmp_path / name, tmp_path / f"new-{name}"
    first.write_text(before, encoding="utf-8")
    second.write_text(after, encoding="utf-8")

    result = data_diff(str(first), str(second), ignore_order)

    assert result["statistics"] == {"dictionary_item_added": 1}


@pytest.mark.parametrize(("other_id", "different"), [(ID, True), (OTHER_ID, False)])
def test_diff_when_yq_had_to_round_then_response_names_the_file_and_integer(
    tmp_path: Path, other_id: int, different: bool
) -> None:
    rounded = write(tmp_path / "a.json", f'{{"k": 1, "k": 1, "id": {ID}}}')
    start = '"k": 1, ' if different else '"k": 1, "k": 1, '
    second = write(tmp_path / "b.json", f'{{{start}"id": {other_id}}}')

    response = data_diff(rounded, second)

    assert response["has_differences"] is different
    assert f"{ID} of {rounded}" in response["advisory"]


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
