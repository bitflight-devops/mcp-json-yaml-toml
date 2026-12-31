from __future__ import annotations

import math
from typing import TYPE_CHECKING, Any

import pytest
from fastmcp.exceptions import ToolError

from mcp_json_yaml_toml.backends.base import YQExecutionError
from mcp_json_yaml_toml.backends.yq import execute_yq
from mcp_json_yaml_toml.server import data, data_schema
from mcp_json_yaml_toml.uncertain_values import TaggedValue
from mcp_json_yaml_toml.yaml_utils import (
    count_yaml_documents,
    find_anchor_uses,
    load_yaml_documents,
)

if TYPE_CHECKING:
    from pathlib import Path

pytestmark = pytest.mark.integration


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("1\t", 1),
        ("=", "="),
        ("2024-02-30", "2024-02-30"),
        ("2024-01-02", "2024-01-02"),
        ('"2024-01-02"', "2024-01-02"),
        ("2024-01-02T03:04:05", "2024-01-02T03:04:05"),
        ('"2024-01-02T03:04:05"', "2024-01-02T03:04:05"),
        ("2024-01-02T03:04:05Z", "2024-01-02T03:04:05Z"),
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
        ("0123", 123),
        ("yes", "yes"),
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


@pytest.mark.parametrize(
    ("text", "tag"),
    [
        ("!T 2024-01-02T03:04:05", "!T"),
        ('!Text "0xFFFFFFFFFFFFFFFFFF"', "!Text"),
        ("!Join [a, !Sub b]", "!Join"),
        ("!x", "!x"),
        ("!!python/name:os.path", "!!python/name:os.path"),
        ("!x ---", "!x"),
        ("!x <<", "!x"),
        ("!x a\n\n  b", "!x"),
    ],
)
def test_load_when_value_has_an_unknown_tag_then_keeps_only_the_tag(
    text: str, tag: str
) -> None:
    [document] = load_yaml_documents(f"a: {text}\nb: 1\n")

    assert isinstance(document["a"], TaggedValue)
    assert document["a"].tag == tag
    assert document["b"] == 1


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

    [loaded] = load_yaml_documents(source.read_text(encoding="utf-8"))
    queried = execute_yq(".c", input_file=source).data

    assert loaded["c"] == queried == {"x": 1, "y": 3}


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


def doubling_aliases(anchored: str, times: int) -> str:
    lines = [f"a0: &a0 {anchored}"]
    lines += [f"a{i}: &a{i} [*a{i - 1}, *a{i - 1}]" for i in range(1, times + 1)]
    return "\n".join(lines) + "\n"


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
def test_load_when_aliases_multiply_then_raises(text: str) -> None:
    with pytest.raises(YQExecutionError, match="too many values"):
        load_yaml_documents(text)


def test_anchors_when_none_has_an_alias_then_yq_does_not_read_the_text() -> None:
    """yq would refuse this text, and needs long for a large one."""
    text = "a: AT&T\nb: make x && make y\nc: &z 1\nd: '*bold*'\ne: ["

    assert find_anchor_uses(text) == []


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
    text: str, message: str
) -> None:
    with pytest.raises(YQExecutionError, match=message):
        load_yaml_documents(text)


def test_data_when_yaml_is_broken_then_reports_it(tmp_path: Path) -> None:
    source = tmp_path / "source.yaml"
    source.write_text("a: [\n", encoding="utf-8")

    with pytest.raises(ToolError, match="Cannot outline the file"):
        data(str(source))
    with pytest.raises(ToolError, match="Cannot count the documents"):
        data(str(source), "a", document_index=0)


@pytest.mark.parametrize(
    ("text", "message"),
    [
        ("a: &a [x]\nb: {? *a : 1}\n", "list or mapping as a key .at 'b'"),
        ("a: &a {x: 1}\nb:\n  *a : 1\n", "list or mapping as a key .at 'b'"),
        ("a: &a {x: 1}\nb: &b {x: 2}\nc:\n  <<: *a\n  <<: *b\n", "duplicate key '<<'"),
        ("a: &a 1\n---\nb: *a\n", "unknown anchor 'a'"),
    ],
)
def test_load_when_yq_would_accept_bad_yaml_then_raises(
    text: str, message: str
) -> None:
    with pytest.raises(YQExecutionError, match=message):
        load_yaml_documents(text)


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
            "- 2024-01-15 10:30:00 -0800\n- 2024-01-15T10:30:00+0530\n- 2024-1-5\n",
            ["2024-01-15 10:30:00 -0800", "2024-01-15T10:30:00+0530", "2024-1-5"],
        ),
    ],
)
def test_load_when_yq_reads_yaml_differently_then_keeps_the_data(
    text: str, expected: Any
) -> None:
    assert load_yaml_documents(text) == [expected]


ADDRESS = "0x742d35Cc6634C0532925a3b844Bc454e4438f44e"


@pytest.mark.integration
@pytest.mark.parametrize(
    "text",
    [
        ADDRESS,
        "0x" + "0" * 20 + "F" * 20,
        "-0xFFFF_FFFFFFFFFFFFFF",
        "0x_FFFFFFFFFFFFFFFFFF",
        "+0o1000000000000000000000000",
        "0b1" + "0" * 72,
    ],
)
def test_load_when_integer_is_large_then_its_text_is_kept(text: str) -> None:
    loaded = load_yaml_documents(f"plain: {text}\nquoted: '{text}'\n")

    assert loaded == [{"plain": text, "quoted": text}]


@pytest.mark.integration
def test_validate_when_string_looks_like_a_large_integer_then_schema_accepts_it(
    tmp_path: Path,
) -> None:
    schema = tmp_path / "schema.json"
    schema.write_text('{"properties": {"addr": {"type": "string"}}}', encoding="utf-8")
    config = tmp_path / "config.yaml"
    config.write_text(
        f"# yaml-language-server: $schema={schema.as_uri()}\naddr: '{ADDRESS}'\nport: 1\n",
        encoding="utf-8",
    )

    assert data_schema("validate", str(config))["schema_check"] == "valid"
