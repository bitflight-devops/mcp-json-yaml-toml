from __future__ import annotations

import datetime
import json
import math
import tomllib
from typing import TYPE_CHECKING, Any

import pytest
from fastmcp.exceptions import ToolError

from mcp_json_yaml_toml.backends.base import FormatType, YQExecutionError
from mcp_json_yaml_toml.backends.yq import execute_yq
from mcp_json_yaml_toml.server import data, data_convert, data_query
from mcp_json_yaml_toml.yaml_optimizer import optimize_yaml, optimize_yaml_file
from mcp_json_yaml_toml.yaml_utils import (
    check_and_count_documents,
    count_yaml_documents,
    dump_yaml,
    load_yaml_documents,
)

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path

pytestmark = pytest.mark.integration

DATE = datetime.date(2024, 1, 2)
LOCAL_DATETIME = datetime.datetime(2024, 1, 2, 3, 4, 5)


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("1\t", 1),
        ("=", "="),
        ("2024-02-30", "2024-02-30"),
        ("2024-01-02", DATE),
        ('"2024-01-02"', "2024-01-02"),
        ("2024-01-02T03:04:05", LOCAL_DATETIME),
        ('"2024-01-02T03:04:05"', "2024-01-02T03:04:05"),
        ("2024-01-02T03:04:05Z", LOCAL_DATETIME.replace(tzinfo=datetime.UTC)),
        ("1.0", 1.0),
        ("1e3", 1000.0),
        ("-.inf", -math.inf),
        ("123456789012345678901234567890", 123456789012345678901234567890),
        ("9223372036854775808", 9223372036854775808),
        ("-100_000_000_000_000_000_001", -100000000000000000001),
        ("1__0", 10),
        ("1_", 1),
        ("1_000.5", 1000.5),
        ("0b11", 3),
        ("0x1F", 31),
        ("0123", 123),
        ("yes", "yes"),
        ("!Ref name", "name"),
        ("!Num 1.0", 1.0),
        ("!Flag true", True),
        ('!Text "1.0"', "1.0"),
        ("!!binary 1234", "1234"),
        ('"&x *y"', "&x *y"),
        ("", None),
    ],
)
def test_load_when_value_is_unusual_then_keeps_its_type(
    text: str, expected: object
) -> None:
    [document] = load_yaml_documents(f"a: {text}\n")

    assert document == {"a": expected}
    assert type(document["a"]) is type(expected)


def test_load_when_keys_look_like_other_types_then_keeps_their_text() -> None:
    text = "01234: a\nyes: b\n1: c\ntrue: d\n1.0: e\n"

    assert load_yaml_documents(text) == [
        {"01234": "a", "yes": "b", "1": "c", "true": "d", "1.0": "e"}
    ]


def test_load_when_merge_key_comes_last_then_own_values_win() -> None:
    text = "b: &b {x: 1, y: 2}\nm: {x: 9, <<: *b}\n"

    assert load_yaml_documents(text)[0]["m"] == {"x": 9, "y": 2}


def test_tools_when_merge_key_comes_last_then_agree_on_the_value(
    tmp_path: Path,
) -> None:
    source = tmp_path / "source.yaml"
    source.write_text("b: &b {x: 1, y: 2}\nc:\n  y: 3\n  <<: *b\n", encoding="utf-8")

    as_json = data_convert(str(source), "json").result
    as_toml = data_convert(str(source), "toml").result
    queried = data_query(str(source), ".c.y", output_format=FormatType.JSON).result

    assert json.loads(str(as_json))["c"] == {"x": 1, "y": 3}
    assert tomllib.loads(str(as_toml))["c"] == {"x": 1, "y": 3}
    assert queried == 3


@pytest.mark.parametrize(
    ("text", "count"),
    [
        ("", 0),
        ("# note\n", 0),
        ("null\n", 1),
        ("a: 1\n---\n", 2),
        ("--- a\n--- b\n", 2),
        ("a: |\n  ---\n", 1),
    ],
)
def test_count_and_load_when_documents_vary_then_agree(text: str, count: int) -> None:
    assert count_yaml_documents(text) == count
    assert len(load_yaml_documents(text)) == count


def test_load_when_expression_repeats_a_value_then_returns_each_result() -> None:
    text = "a: 2024-01-02\nb: 1.0\n"

    assert load_yaml_documents(text, ".a, .a, .b") == [DATE, DATE, 1.0]


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("!!float 1234567890123456789", 1234567890123456789.0),
        ("!!float 123_456_789_012_345_678_901", 123456789012345678901.0),
        ("!!float 08", 8.0),
        ("&a !!float 1234567890123456789", 1234567890123456789.0),
    ],
)
def test_load_when_integer_has_float_tag_then_returns_float(
    text: str, expected: float
) -> None:
    loaded = load_yaml_documents(f"- {text}\n" + ("- *a\n" if "&a" in text else ""))[0]

    assert loaded == [expected] * len(loaded)
    assert {type(value) for value in loaded} == {float}


def test_convert_when_integer_has_float_tag_then_toml_has_float(tmp_path: Path) -> None:
    path = tmp_path / "in.yaml"
    path.write_text("n: !!float 1234567890123456789\n", encoding="utf-8")

    result = data_convert(str(path), "toml")

    assert type(tomllib.loads(result["result"])["n"]) is float


def _doubling_aliases(anchored: str, times: int) -> str:
    lines = [f"a0: &a0 {anchored}"]
    lines += [f"a{i}: &a{i} [*a{i - 1}, *a{i - 1}]" for i in range(1, times + 1)]
    return "\n".join(lines) + "\n"


@pytest.mark.parametrize("read", [load_yaml_documents, check_and_count_documents])
@pytest.mark.parametrize(
    "text",
    [
        pytest.param(_doubling_aliases("[x, x]", 25), id="many-aliases"),
        pytest.param(
            _doubling_aliases(f"[{', '.join(['x'] * 5000)}]", 8), id="long-list"
        ),
        pytest.param(
            _doubling_aliases(f"{{{', '.join(f'k{i}: x' for i in range(2500))}}}", 8),
            id="large-mapping",
        ),
        pytest.param(
            "---\n".join([_doubling_aliases(f"[{', '.join(['x'] * 5000)}]", 5)] * 4),
            id="several-documents",
        ),
    ],
)
def test_read_when_aliases_multiply_then_raises(
    read: Callable[[str], object], text: str
) -> None:
    with pytest.raises(YQExecutionError, match="too many values"):
        read(text)


def test_load_when_aliases_repeat_a_long_list_then_loads() -> None:
    items = list(range(1000))
    text = f"a: &a {items}\nb: [{', '.join(['*a'] * 20)}]\n"

    assert load_yaml_documents(text) == [{"a": items, "b": [items] * 20}]


@pytest.mark.parametrize(
    ("text", "message"),
    [
        ("a: &x {b: *x}\n", r"'a\.b' refers to a value that contains it"),
        ("a: 1\na: 2\n", "duplicate key 'a'"),
        ("a: {? [1, 2] : x}\n", r"as a key \(at 'a'\)"),
        ("a: [\n", "yq command failed"),
    ],
)
def test_load_when_python_cannot_hold_the_data_then_raises(
    tmp_path: Path, text: str, message: str
) -> None:
    source = tmp_path / "source.yaml"
    source.write_text(text, encoding="utf-8")

    with pytest.raises(YQExecutionError, match=message):
        load_yaml_documents(text)
    with pytest.raises(ToolError, match=message):
        data_convert(str(source), "json")


@pytest.mark.parametrize(
    "value",
    [
        "2024-01-02T03:04:05",
        "2024-01-02",
        LOCAL_DATETIME,
        DATE,
        datetime.time(7, 32),
        1.0,
        1e22,
        -math.inf,
        2**64,
        "null",
        "<<",
        "a\x85\u2028\ufeffb\x7f",
        "a\n\nb\n",
        {"k" * 2000: "", "": [], "a.b*": {}},
    ],
)
def test_dump_when_loaded_again_then_gives_the_same_value(value: Any) -> None:
    text = dump_yaml({"a": value}, tag_times=True)

    [document] = load_yaml_documents(text)

    assert document == {"a": value}
    assert type(document["a"]) is type(value)


def test_dump_when_type_has_no_yaml_form_then_raises() -> None:
    with pytest.raises(TypeError, match="object"):
        dump_yaml({"a": object()})


def test_query_toml_when_text_looks_like_a_date_then_it_stays_text(
    tmp_path: Path,
) -> None:
    source = tmp_path / "source.toml"
    source.write_text(
        '[a]\ntext = "2024-01-02T03:04:05"\nday = 2024-01-02\n', encoding="utf-8"
    )

    result = data_query(str(source), ".a", output_format=FormatType.TOML).result

    assert result == 'text = "2024-01-02T03:04:05"\nday = 2024-01-02\n'


def test_convert_when_yaml_is_broken_then_reports_it(tmp_path: Path) -> None:
    source = tmp_path / "source.yaml"
    source.write_text("a: [\n", encoding="utf-8")

    with pytest.raises(ToolError, match="Conversion failed"):
        data_convert(str(source), "json")
    with pytest.raises(ToolError, match="Cannot count the documents"):
        data_query(str(source), ".a", document_index=0)


def test_data_set_when_value_repeats_then_only_that_value_changes(
    tmp_path: Path,
) -> None:
    source = tmp_path / "source.yaml"
    text = "base: &base {x: 1, y: 'two', z: 3}\nweb: *base\n01: [a,   b]\n"
    source.write_text(text, encoding="utf-8")

    result = data(
        str(source), "set", key_path="api", value='{"x": 1, "y": "two", "z": 3}'
    )

    assert result["optimized"] is True
    assert source.read_text(encoding="utf-8") == (
        "base: &base {x: 1, y: 'two', z: 3}\nweb: *base\n01: [a, b]\napi: *base\n"
    )


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        (
            "a: &a [1, 2, 3]\nb: &b [1, 2, 3]\nc: *b\n",
            "a: &a [1, 2, 3]\nb: *a\nc: *a\n",
        ),
        ("a: {p: 1, q: 2, r: 3}\nb: {p: &p 1, q: 2, r: 3}\nc: *p\n", None),
        ("a: &a [1, 2, 3]\nb: &a [1, 2, 3]\nc: *a\n", None),
        ("a: &a [1, 2, 3]\nb: !T [1, 2, 3]\n", None),
        ("a: &a [1, 2, 3]\nb: [1, 2, 3] # why\n", None),
        ("a: &a [1, 2, 3]\n---\nb: [1, 2, 3]\n", None),
    ],
    ids=["own-anchor", "inner-anchor", "reused-name", "tag", "comment", "documents"],
)
def test_optimize_file_when_anchors_exist_then_no_alias_is_broken(
    text: str, expected: str | None
) -> None:
    assert optimize_yaml_file(text) == expected


def test_optimize_when_key_is_not_ascii_then_anchor_name_is_valid() -> None:
    """yq rejects non-ASCII letters in anchor names."""
    value = {"é": [1, 2, 3], "x": [1, 2, 3]}

    result = optimize_yaml(value)

    assert result is not None
    assert "*" in result
    assert (
        execute_yq(".", input_data=result, input_format=FormatType.YAML).data == value
    )
