"""Tests for TOML that yq refuses or reads wrong."""

from __future__ import annotations

import datetime
import json
from typing import TYPE_CHECKING, Any

import pytest
from fastmcp.exceptions import ToolError

from mcp_json_yaml_toml.backends.base import FormatType, YQExecutionError
from mcp_json_yaml_toml.backends.yq import execute_yq
from mcp_json_yaml_toml.server import data, data_diff
from mcp_json_yaml_toml.toml_utils import load_toml

if TYPE_CHECKING:
    from pathlib import Path


def read(path: Path) -> Any:
    return execute_yq(".", input_file=path, input_format=FormatType.TOML).data


LOCAL_DATE_TOML = "released = 2024-01-01\nversion = 1.0\n"


@pytest.mark.integration
def test_data_diff_when_toml_dates_differ_then_reports_change(tmp_path: Path) -> None:
    """Files with local dates can be compared."""
    first = tmp_path / "first.toml"
    first.write_text(LOCAL_DATE_TOML, encoding="utf-8")
    second = tmp_path / "second.toml"
    second.write_text(LOCAL_DATE_TOML.replace("2024", "2025"), encoding="utf-8")

    assert data_diff(str(first), str(second)).summary == "1 values changed"


FILE_PATTERNS_TOML = """\
[tool.ruff.lint.per-file-ignores]
"tests/conftest.py" = ["F401"] # Fixtures
"tests/*" = ["S101"]
"tests/conftest.p?" = ["D100"]
"""
FILE_PATTERNS = {
    "tests/conftest.py": ["F401"],
    "tests/*": ["S101"],
    "tests/conftest.p?": ["D100"],
}


@pytest.fixture
def file_patterns(tmp_path: Path) -> Path:
    """A TOML file with keys that match an earlier key when read as patterns."""
    path = tmp_path / "pyproject.toml"
    path.write_text(FILE_PATTERNS_TOML, encoding="utf-8")
    return path


@pytest.mark.integration
def test_execute_yq_when_toml_keys_are_patterns_then_keeps_each_key(
    file_patterns: Path,
) -> None:
    assert read(file_patterns)["tool"]["ruff"]["lint"] == {
        "per-file-ignores": FILE_PATTERNS
    }


@pytest.mark.integration
def test_outline_when_later_toml_key_is_a_pattern_then_describes_own_value(
    tmp_path: Path,
) -> None:
    path = tmp_path / "config.toml"
    path.write_text('port = 80\n"p*" = 443\n', encoding="utf-8")

    result = data(str(path), key_path="port")

    assert result["result"] == ".port  number, 1x, 2 chars, values: 80"


@pytest.mark.integration
def test_outline_when_toml_keys_are_patterns_then_lists_each_key(
    file_patterns: Path,
) -> None:
    outline = data(str(file_patterns))["result"]

    for key, [rule] in FILE_PATTERNS.items():
        assert f'["{key}"][]  string, 1x, 6 chars, values: "{rule}"' in outline


@pytest.mark.integration
def test_diff_when_toml_key_is_a_pattern_then_reports_only_that_key(
    tmp_path: Path, file_patterns: Path
) -> None:
    before = tmp_path / "before.toml"
    before.write_text(
        FILE_PATTERNS_TOML.replace('"tests/*" = ["S101"]\n', ""), encoding="utf-8"
    )

    differences = data_diff(str(before), str(file_patterns)).differences

    assert differences is not None
    assert list(differences) == ["dictionary_item_added"]
    assert "tests/*" in str(differences)


@pytest.mark.integration
def test_execute_yq_when_toml_table_name_matches_a_value_then_reads_file(
    tmp_path: Path,
) -> None:
    path = tmp_path / "config.toml"
    path.write_text(
        '[servers]\ndefault = "a"\n\n[servers."*"]\nport = 80\n', encoding="utf-8"
    )

    assert read(path) == {"servers": {"default": "a", "*": {"port": 80}}}


@pytest.mark.integration
@pytest.mark.parametrize(
    ("content", "expected"),
    [
        ("a = {b.c = 1, b.d = 2}\n", {"a": {"b": {"c": 1, "d": 2}}}),
        ('"<<" = 1\n', {"<<": 1}),
        ("a = 0b1011\n", {"a": 11}),
        ("a = 3.10\nb = [true, false]\n", {"a": 3.1, "b": [True, False]}),
        ("# only a comment\n", {}),
        ('a = {\n  b = "\\e",\n}\n', {"a": {"b": "\x1b"}}),
        (
            "z = {q = 1,}\n[[a.b]]\n[c]\n[[a.b.d]]\nn = 1\n",
            {"z": {"q": 1}, "a": {"b": [{"d": [{"n": 1}]}]}, "c": {}},
        ),
    ],
    ids=[
        "dotted-inline",
        "merge-key",
        "binary",
        "float-and-boolean",
        "no-keys",
        "toml-1.1",
        "split-list",
    ],
)
def test_execute_yq_when_toml_is_valid_then_returns_every_value(
    tmp_path: Path, content: str, expected: dict[str, Any]
) -> None:
    source = tmp_path / "source.toml"
    source.write_text(content, encoding="utf-8")

    # As JSON, because 1 == True in Python
    assert json.dumps(read(source)) == json.dumps(expected)


@pytest.mark.integration
def test_outline_when_toml_integer_is_above_64_bits_then_names_it(
    tmp_path: Path,
) -> None:
    source = tmp_path / "source.toml"
    source.write_text("[a]\nb = 18446744073709551616\n", encoding="utf-8")

    with pytest.raises(ToolError, match=r"64 bits \(at 'a\.b'\)"):
        data(str(source))


@pytest.mark.integration
def test_outline_when_toml_is_not_utf8_then_says_where(tmp_path: Path) -> None:
    source = tmp_path / "source.toml"
    source.write_bytes(b'a = "\xff"\n')

    with pytest.raises(ToolError, match=r"not UTF-8 text \(byte 5\)"):
        data(str(source), "a")


@pytest.mark.integration
def test_diff_when_a_toml_file_is_broken_then_names_that_file(tmp_path: Path) -> None:
    good, broken = tmp_path / "good.toml", tmp_path / "broken.toml"
    good.write_text("a = 1\n", encoding="utf-8")
    broken.write_text("a = \n", encoding="utf-8")

    with pytest.raises(ToolError, match=r"broken\.toml"):
        data_diff(str(good), str(broken))


@pytest.mark.integration
@pytest.mark.parametrize("value", ["inf", "-inf", "nan"])
def test_outline_when_toml_has_infinity_then_does_not_call_it_text(
    tmp_path: Path, value: str
) -> None:
    source = tmp_path / "source.toml"
    source.write_text(f"a = {value}\n", encoding="utf-8")

    with pytest.raises(ToolError, match="Cannot outline the file"):
        data(str(source))


def test_execute_yq_when_toml_file_is_gone_then_raises_execution_error(
    tmp_path: Path,
) -> None:
    with pytest.raises(YQExecutionError, match=r"gone\.toml"):
        execute_yq(
            ".a", input_file=tmp_path / "gone.toml", input_format=FormatType.TOML
        )


@pytest.mark.integration
@pytest.mark.parametrize(
    ("date", "expected"),
    [
        ("1979-05-27T00:32:00.123456789Z", "1979-05-27T00:32:00.123456789Z"),
        ("1979-05-27 07:32:00.120+00:00", "1979-05-27T07:32:00.120+00:00"),
        ("07:32:00.123456789", "07:32:00.123456789"),
        ("1979-05-27T07:32Z", "1979-05-27T07:32:00Z"),
        ("1979-05-27", "1979-05-27"),
    ],
    ids=["nanoseconds", "offset", "time", "no-seconds", "day"],
)
def test_execute_yq_when_toml_has_a_date_then_keeps_its_digits_and_offset(
    tmp_path: Path, date: str, expected: str
) -> None:
    source = tmp_path / "source.toml"
    source.write_text(f"when = {date}\n", encoding="utf-8")

    assert read(source) == {"when": expected}


@pytest.mark.integration
def test_diff_when_toml_and_yaml_have_the_same_date_then_finds_no_difference(
    tmp_path: Path,
) -> None:
    text = "2024-01-01T00:00:00.123+00:00"
    as_toml, as_yaml = tmp_path / "a.toml", tmp_path / "a.yaml"
    as_toml.write_text(f"when = {text}\n", encoding="utf-8")
    as_yaml.write_text(f"when: {text}\n", encoding="utf-8")

    assert not data_diff(str(as_toml), str(as_yaml)).has_differences


@pytest.mark.integration
@pytest.mark.parametrize(
    ("content", "message"),
    [
        (b"a=1\rb=2\n", "Invalid TOML"),
        (b"a = " + b"[" * 2000 + b"]" * 2000 + b"\nb = 2\n", "nested too deeply"),
    ],
    ids=["lone-carriage-return", "deep"],
)
def test_outline_when_toml_cannot_be_read_then_says_why(
    tmp_path: Path, content: bytes, message: str
) -> None:
    source = tmp_path / "source.toml"
    source.write_bytes(content)

    with pytest.raises(ToolError, match=message):
        data(str(source), "b")


def test_load_toml_when_a_file_has_unusual_times_then_keeps_their_text() -> None:
    """tomlkit refuses this order of tables, and takes minutes for many dotted keys."""
    content = (
        "[[a.b]]\n[c] # it's 01:02:03.1\n"
        "long = 2024-01-02 03:04:05.123456789Z\n"
        "zero = [2024-01-02t03:04:05+00:00, 01:02:03.50, 01:02:03]\n"
        "day = 2024-01-02\n"
        '"at 01:02:03.5" = "from 01:02:03.7 to 01\\u003a02:03.000001"\n'
        'quotes = ["""a " \\""" 01:02:03.1""""", "", "\\"", \'\', 01:02:03.4]\n'
        "[[a.b.d]]\nn = 1.50\n"
        '["at 01:02:03.5"]\nt = 01:02:03.6\n["at 01:02:03.5".sub]\nx = 1\n'
    )

    data = load_toml(content)

    assert data["a"] == {"b": [{"d": [{"n": 1.5}]}]}
    assert data["c"]["long"].text == "2024-01-02T03:04:05.123456789Z"
    assert data["c"]["long"].value == datetime.datetime(
        2024, 1, 2, 3, 4, 5, 123456, tzinfo=datetime.UTC
    )
    assert [time.text for time in data["c"]["zero"]] == [
        "2024-01-02T03:04:05+00:00",
        "01:02:03.50",
        "01:02:03",
    ]
    assert data["c"]["day"] == datetime.date(2024, 1, 2)
    assert data["c"]["at 01:02:03.5"] == "from 01:02:03.7 to 01:02:03.000001"
    *texts, time = data["c"]["quotes"]
    assert texts == ['a " """ 01:02:03.1""', "", '"', ""]
    assert time.text == "01:02:03.4"
    assert data["at 01:02:03.5"]["t"].text == "01:02:03.6"
    assert data["at 01:02:03.5"]["sub"] == {"x": 1}


@pytest.mark.integration
def test_execute_yq_when_text_has_a_line_separator_then_keeps_it(
    tmp_path: Path,
) -> None:
    source = tmp_path / "source.toml"
    source.write_text('a = "x\u2028y"\nn = 0x5\n', encoding="utf-8")

    assert read(source) == {"a": "x\u2028y", "n": 5}
