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
from mcp_json_yaml_toml.server import data, data_convert, data_merge, data_query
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
        ("!T 2024-01-02T03:04:05", LOCAL_DATETIME),
        ('!T "2024-01-02T03:04:05"', "2024-01-02T03:04:05"),
        ("-0", 0),
        ("-0.0", -0.0),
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
        ("!!str 0xFFFFFFFFFFFFFFFFFF", "0xFFFFFFFFFFFFFFFFFF"),
        ('"0xFFFFFFFFFFFFFFFFFF"', "0xFFFFFFFFFFFFFFFFFF"),
        ('!Text "0xFFFFFFFFFFFFFFFFFF"', "0xFFFFFFFFFFFFFFFFFF"),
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


@pytest.mark.parametrize(
    ("text", "expression", "expected"),
    [
        ("a: []\n", ".a[]", []),
        ("a: 1\n", "select(false)", []),
        ("a: null\n", ".a", [None]),
        ("# note\n", '{"x": null}', [{"x": None}]),
        ("# note\n", ".", []),
    ],
)
def test_load_when_expression_finds_nothing_then_no_null_is_invented(
    text: str, expression: str, expected: list[Any]
) -> None:
    assert load_yaml_documents(text, expression) == expected


def test_load_when_expression_repeats_a_value_then_returns_each_result() -> None:
    text = "a: 2024-01-02\nb: 1.0\n"

    assert load_yaml_documents(text, ".a, .a, .b") == [DATE, DATE, 1.0]


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("!!float 1234567890123456789", 1234567890123456789.0),
        ("!!float 123_456_789_012_345_678_901", 123456789012345678901.0),
        ("!!float 08", 8.0),
    ],
)
def test_load_when_integer_has_float_tag_then_returns_float(
    text: str, expected: float
) -> None:
    [loaded] = load_yaml_documents(f"a: &a {text}\nb: *a\n")

    assert loaded == {"a": expected, "b": expected}
    assert type(loaded["a"]) is type(loaded["b"]) is float


def test_convert_when_integer_has_float_tag_then_toml_has_float(tmp_path: Path) -> None:
    path = tmp_path / "in.yaml"
    path.write_text("n: !!float 1234567890123456789\n", encoding="utf-8")

    result = data_convert(str(path), "toml")

    assert type(tomllib.loads(result["result"])["n"]) is float


def doubling_aliases(anchored: str, times: int) -> str:
    lines = [f"a0: &a0 {anchored}"]
    lines += [f"a{i}: &a{i} [*a{i - 1}, *a{i - 1}]" for i in range(1, times + 1)]
    return "\n".join(lines) + "\n"


@pytest.mark.parametrize("read", [load_yaml_documents, check_and_count_documents])
@pytest.mark.parametrize(
    "text",
    [
        pytest.param(doubling_aliases("[x, x]", 25), id="many-aliases"),
        pytest.param(
            doubling_aliases(f"[{', '.join(['x'] * 5000)}]", 8), id="long-list"
        ),
        pytest.param(
            doubling_aliases(f"{{{', '.join(f'k{i}: x' for i in range(2500))}}}", 8),
            id="large-mapping",
        ),
        pytest.param(
            "---\n".join([doubling_aliases(f"[{', '.join(['x'] * 5000)}]", 5)] * 4),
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
    ("value", "written"),
    [
        ("2024-01-02T03:04:05", " '2024-01-02T03:04:05'"),
        ("2024-01-02", " '2024-01-02'"),
        (LOCAL_DATETIME, " 2024-01-02T03:04:05"),
        (DATE, " 2024-01-02"),
        (datetime.time(7, 32), " !toml-local-time 07:32:00"),
        (1.0, " 1.0"),
        (1e22, " 1e+22"),
        (-math.inf, " -.inf"),
        (2**64, " 18446744073709551616"),
        ("null", ' "null"'),
        ("<<", ' "<<"'),
        ("a\x85\u2028\ufeffb\x7f", r' "a\N\L\uFEFFb\x7F"'),
        ("a\n\nb\n", " |\n  a\n\n  b"),
        (
            {"k" * 2000: "", "": [], "a.b*": {}},
            f'\n  ? {"k" * 2000}\n  : ""\n  "": []\n  a.b*: {{}}',
        ),
    ],
)
def test_dump_when_value_is_unusual_then_writes_it_with_its_type(
    value: Any, written: str
) -> None:
    text = dump_yaml({"a": value}, tag_times=True)

    assert text == f"a:{written}\n"
    assert load_yaml_documents(text) == [{"a": value}]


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
        "base: &base {x: 1, y: 'two', z: 3}\nweb: *base\n01: [a,   b]\napi: *base\n"
    )


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        (
            "a: &a [1, 2, 3]\nb: &b [1, 2, 3]\nc: *b\n",
            "a: &a [1, 2, 3]\nb: *a\nc: *a\n",
        ),
        (
            (
                "a: {p: 1, q: 2, r: 3}\nb: {p: &p 1, q: 2, r: 3}\nc: *p\n"
                "d: {p: 1, q: 2, r: 3}\n"
            ),
            "a: &a {p: 1, q: 2, r: 3}\nb: {p: &p 1, q: 2, r: 3}\nc: *p\nd: *a\n",
        ),
        ('b: &b 1\nc: *b\n"*": [1, 2, 3]\nd: [1, 2, 3]\n', None),
        ("a: &a [1, 2, 3]\nb: &a [1, 2, 3]\nc: *a\n", None),
        (
            "k: &k web\n*k : 1\nb: [1, 2, 3]\nc: [1, 2, 3]\n",
            "k: &k web\n*k : 1\nb: &b [1, 2, 3]\nc: *b\n",
        ),
        ("a: &a {x: 1, y: 2, z: 3}\nb: {z: 3, y: 2, x: 1}\n", None),
        ("a: &a {x: 1, y: 2, z: 3}\nb: !!map {z: 3, y: 2, x: 1}\n", None),
        ("a: &a [1, 2, 3]\nb: !T [1, 2, 3]\n", None),
        ("a: &a [1, 2, 3]\nb: [1, 2, 3] # why\n", None),
        ("a: &a [1, 2, 3]\n---\nb: [1, 2, 3]\n", None),
    ],
    ids=[
        "own-anchor",
        "inner-anchor",
        "asterisk-key",
        "reused-name",
        "alias-key",
        "key-order",
        "tagged-key-order",
        "tag",
        "comment",
        "documents",
    ],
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


@pytest.mark.parametrize("read", [load_yaml_documents, check_and_count_documents])
@pytest.mark.parametrize(
    ("text", "message"),
    [
        ("a: &a [x]\nb: {? *a : 1}\n", "list or mapping as a key .at 'b'"),
        ("a: &a {x: 1}\nb:\n  *a : 1\n", "list or mapping as a key .at 'b'"),
        ("a: &a {x: 1}\nb: &b {x: 2}\nc:\n  <<: *a\n  <<: *b\n", "duplicate key '<<'"),
        ("a: &a 1\n---\nb: *a\n", "unknown anchor 'a'"),
    ],
)
def test_read_when_yq_would_accept_bad_yaml_then_raises(
    read: Callable[[str], object], text: str, message: str
) -> None:
    with pytest.raises(YQExecutionError, match=message):
        read(text)


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        (
            "name: &name web\n*name : {image: x}\nb: *name\n",
            {"name": "web", "web": {"image": "x"}, "b": "web"},
        ),
        (
            "x:\n  k: &k name\n  *k : &m {a: 1}\ny: *m\n",
            {"x": {"k": "name", "name": {"a": 1}}, "y": {"a": 1}},
        ),
        (
            "size: &größe 1\nb: [*größe, '&größe', x &größe]\n",
            {"size": 1, "b": [1, "&größe", "x &größe"]},
        ),
        (
            "größe: &größe {é: &é 1}\nb: *größe\nc: *é\n",
            {"größe": {"é": 1}, "b": {"é": 1}, "c": 1},
        ),
        ("a: &é 1\nb: &_e9_ 2\nc: *é\nd: *_e9_\n", {"a": 1, "b": 2, "c": 1, "d": 2}),
        (
            "a: !x\nb: !x ''\nc: !!python/name:os.path\n",
            {"a": None, "b": "", "c": None},
        ),
        (
            "- !x ---\n- !x ...\n- !x <<\n- !x 5\n- !x a\n\n  b\n",
            ["---", "...", "<<", 5, "a\nb"],
        ),
        (
            "- 2024-01-15 10:30:00 -0800\n- 2024-01-15T10:30:00+0530\n- 2024-1-5\n",
            ["2024-01-15 10:30:00 -0800", "2024-01-15T10:30:00+0530", "2024-1-5"],
        ),
    ],
)
def test_load_when_yq_reads_yaml_differently_then_keeps_the_data(
    text: str, expected: Any
) -> None:
    assert load_yaml_documents(text) == [expected]


@pytest.mark.parametrize(
    "text",
    [
        "=",
        "2024-02-30",
        "0xFFFFFFFFFFFFFFFFFF",
        "1e400",
        "-0o7777777777777777777777777",
        "0xFFFF_FFFFFFFFFFFFFF",
        "0x_FFFFFFFFFFFFFFFFFF",
    ],
)
def test_dump_when_string_looks_like_another_type_then_quotes_it(text: str) -> None:
    dumped = dump_yaml({"a": text, "b": ["plain", 1]})

    assert dumped == f"a: '{text}'\nb:\n  - plain\n  - 1\n"
    assert load_yaml_documents(dumped) == [{"a": text, "b": ["plain", 1]}]


@pytest.mark.parametrize(
    ("first", "second"),
    [
        ("2024-01-02T03:04:05.123456789Z", "2024-01-02T03:04:05.123456111Z"),
        ("2024-01-02T03:04:05.123456111Z", "2024-01-02T03:04:05.123456222Z"),
        ("1.10", "1.1"),
    ],
)
def test_set_when_scalars_are_written_differently_then_keeps_both(
    tmp_path: Path, first: str, second: str
) -> None:
    text = (
        "k: &k {q: 1}\nr: *k\n"
        f"a:\n  m: {first}\n  n: 1\n  o: 2\nb:\n  m: {second}\n  n: 1\n  o: 2\n"
    )
    path = tmp_path / "in.yaml"
    path.write_text(text, encoding="utf-8")

    data(str(path), "set", key_path="new", value="1")

    assert path.read_text(encoding="utf-8") == text + "new: 1\n"


def test_query_when_block_string_is_last_then_toml_keeps_its_newline(
    tmp_path: Path,
) -> None:
    path = tmp_path / "in.toml"
    path.write_text('[t]\nd = 2024-01-02\ns = """a \nb\n"""\n', encoding="utf-8")

    result = data_query(str(path), ".t", output_format=FormatType.TOML)

    assert tomllib.loads(result["result"]) == {"d": DATE, "s": "a \nb\n"}


def test_query_when_two_documents_match_then_toml_error_counts_two(
    tmp_path: Path,
) -> None:
    path = tmp_path / "in.yaml"
    path.write_text("a: {x: 1}\n---\na: {y: 2}\n", encoding="utf-8")

    with pytest.raises(ToolError, match="there are 2 results"):
        data_query(str(path), ".a", output_format=FormatType.TOML)


ADDRESS = "0x742d35Cc6634C0532925a3b844Bc454e4438f44e"


@pytest.mark.integration
@pytest.mark.parametrize(
    "text",
    [
        ADDRESS,
        "0x" + "0" * 20 + "F" * 20,
        "0x" + "F" * 8000,
        "-0xFFFF_FFFFFFFFFFFFFF",
        "0x_FFFFFFFFFFFFFFFFFF",
        "+0o1000000000000000000000000",
        "0b1" + "0" * 72,
    ],
)
def test_merge_when_integer_is_large_then_text_and_quotes_are_kept(
    tmp_path: Path, text: str
) -> None:
    first = tmp_path / "first.yaml"
    first.write_text(f"plain: {text}\ntagged: !Num {text}\n", encoding="utf-8")
    second = tmp_path / "second.yaml"
    second.write_text(f"quoted: '{text}'\n", encoding="utf-8")

    merged = {
        output_format: data_merge(str(first), str(second), output_format).result or ""
        for output_format in ("yaml", "json", "toml")
    }

    expected = {"plain": text, "tagged": text, "quoted": text}
    assert merged["yaml"] == f"plain: {text}\ntagged: {text}\nquoted: '{text}'\n"
    assert json.loads(merged["json"]) == expected
    assert tomllib.loads(merged["toml"]) == expected


@pytest.mark.integration
def test_set_when_string_looks_like_a_large_integer_then_schema_accepts_it(
    tmp_path: Path,
) -> None:
    schema = tmp_path / "schema.json"
    schema.write_text('{"properties": {"addr": {"type": "string"}}}', encoding="utf-8")
    config = tmp_path / "config.yaml"
    config.write_text(
        f"# yaml-language-server: $schema={schema.as_uri()}\naddr: x\n",
        encoding="utf-8",
    )

    data(str(config), "set", key_path="addr", value=ADDRESS, value_type="string")
    data(str(config), "set", key_path="port", value="1", value_type="number")

    converted = data_convert(str(config), "toml").result or ""
    assert tomllib.loads(converted) == {"addr": ADDRESS, "port": 1}
