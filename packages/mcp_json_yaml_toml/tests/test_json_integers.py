"""Tests that integers above 2^53 in JSON and JSON Lines stay exact, through the tools."""

from __future__ import annotations

import json
from typing import TYPE_CHECKING, Any

import pytest

from mcp_json_yaml_toml.backends.base import FormatType, YQExecutionError
from mcp_json_yaml_toml.backends.yq import execute_yq
from mcp_json_yaml_toml.server import data_schema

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


def test_execute_yq_when_long_digits_are_no_integer_then_they_do_not_change(
    query: Any,
) -> None:
    content = (
        f'{{"id": {ID}, "{ID}": "{ID}", "text": "a \\"{ID}\\": {ID}, // {ID}",'
        ' "time": 1767000000000001, "part": 0.12345678901234567, "big": 1.5e300}'
    )

    assert query(content, ".").data == json.loads(content)


@pytest.mark.parametrize("expression", ["max + 1", f"min == {ID}", ".[0]) | (."])
def test_execute_yq_when_yq_refuses_the_expression_then_long_integers_do_not_hide_it(
    query: Any, expression: str
) -> None:
    with pytest.raises(YQExecutionError, match="yq"):
        query(f"[{ID}, {OTHER_ID}]", expression)


def test_execute_yq_when_number_is_a_key_then_file_is_still_refused(query: Any) -> None:
    with pytest.raises(YQExecutionError, match="looking for beginning of object key"):
        query(f"{{{ID} /* a key */ : 1}}", ".")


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
