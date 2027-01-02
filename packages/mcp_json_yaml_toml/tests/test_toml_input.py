"""Tests for TOML that yq refuses or reads wrong."""

from __future__ import annotations

import datetime
import json
from typing import TYPE_CHECKING, Any

import pytest

from mcp_json_yaml_toml.backends.base import FormatType, YQExecutionError
from mcp_json_yaml_toml.backends.yq import execute_yq
from mcp_json_yaml_toml.toml_utils import load_toml

if TYPE_CHECKING:
    from pathlib import Path


def read(path: Path) -> Any:
    return execute_yq(".", input_file=path, input_format=FormatType.TOML).data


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
    ids=["nanoseconds", "offset", "time", "no-seconds", "date"],
)
def test_execute_yq_when_toml_has_a_date_then_keeps_its_digits_and_offset(
    tmp_path: Path, date: str, expected: str
) -> None:
    source = tmp_path / "source.toml"
    source.write_text(f"when = {date}\n", encoding="utf-8")

    assert read(source) == {"when": expected}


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
