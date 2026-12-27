"""Tests for writing TOML and for reading TOML that yq cannot parse."""

from __future__ import annotations

import datetime
import json
import tomllib
from typing import TYPE_CHECKING, Any

import pytest
from fastmcp.exceptions import ToolError

from mcp_json_yaml_toml.backends.base import FormatType
from mcp_json_yaml_toml.server import data, data_convert, data_diff, data_query

if TYPE_CHECKING:
    from pathlib import Path

LOCAL_DATE_TOML = "released = 2024-01-01\nversion = 1.0\n"


@pytest.mark.integration
@pytest.mark.parametrize(
    "content",
    [
        {"a": {"b": {"c": {"d": [1, 2]}}}, "after": "table"},
        {"servers": [{"name": "x", "ports": [80, 443]}, {"name": "y"}]},
        {"mixed": [1, {"k": 2}, "s"], "nested": [[1, 2], [3]]},
        {"whole": 1.0, "small": 1e-9, "large": 12345678901},
        {"text": 'tab\t "quote" back\\slash \u0001 \u00e9', "lines": "a\nb\n"},
        {"date_like": "2024-01-01", "bool_like": "yes", "number_like": "1_000"},
        {"a.b": 1, "with space": {'quo"te': 2}, "": 3},
        {"table": {}, "array": [], "tables": [{}, {"a": 1}]},
    ],
    ids=[
        "nested",
        "array-of-tables",
        "mixed-arrays",
        "numbers",
        "escapes",
        "ambiguous-strings",
        "quoted-keys",
        "empty",
    ],
)
def test_data_convert_when_json_to_toml_then_keeps_every_value(
    tmp_path: Path, content: dict[str, Any]
) -> None:
    """Every value and its type survives the conversion."""
    source = tmp_path / "source.json"
    source.write_text(json.dumps(content), encoding="utf-8")
    target = tmp_path / "target.toml"

    data_convert(str(source), "toml", output_file=str(target))

    converted = tomllib.loads(target.read_text(encoding="utf-8"))
    assert json.dumps(converted, sort_keys=True) == json.dumps(content, sort_keys=True)


@pytest.mark.integration
def test_data_convert_when_yaml_to_toml_then_resolves_anchors_and_keeps_dates(
    tmp_path: Path,
) -> None:
    """Aliases and merge keys are expanded, and dates stay dates."""
    source = tmp_path / "source.yaml"
    source.write_text(
        "base: &base {image: nginx, port: 80}\n"
        "web:\n  <<: *base\n  port: 81\n"
        "released: 2024-01-01\n"
        "ratio: 1.0\n",
        encoding="utf-8",
    )

    result = data_convert(str(source), "toml").result

    assert result is not None
    converted = tomllib.loads(result)
    assert converted == {
        "base": {"image": "nginx", "port": 80},
        "web": {"image": "nginx", "port": 81},
        "released": datetime.date(2024, 1, 1),
        "ratio": 1.0,
    }
    assert isinstance(converted["ratio"], float)


@pytest.mark.integration
@pytest.mark.parametrize(
    ("name", "content", "message"),
    [
        ("null.json", '{"a": {"b": null}}', r"null \(at 'a\.b'\)"),
        ("null_item.json", '{"a": [1, null]}', r"null \(at 'a\[1\]'\)"),
        ("list.json", "[1, 2]", "mapping at the top level"),
        ("scalar.json", "42", "mapping at the top level"),
        ("documents.yaml", "a: 1\n---\nb: 2\n", "2 documents"),
        ("null_document.json", "null", "mapping at the top level"),
        ("recursive.yaml", "v: &x [*x]\n", "contains it"),
        ("same_key.yaml", 'a: {1: x, "1": y}\n', "duplicate key"),
        ("list_key.yaml", "a:\n  ? [1, 2]\n  : x\n", r"as a key \(at 'a'\)"),
        ("large.json", '{"a": 9223372036854775808}', r"64 bits \(at 'a'\)"),
    ],
)
def test_data_convert_when_toml_cannot_store_data_then_writes_nothing(
    tmp_path: Path, name: str, content: str, message: str
) -> None:
    """Data TOML cannot hold is reported, not dropped, and no file is written."""
    source = tmp_path / name
    source.write_text(content, encoding="utf-8")
    target = tmp_path / "target.toml"

    with pytest.raises(ToolError, match=message):
        data_convert(str(source), "toml", output_file=str(target))

    assert not target.exists()


@pytest.mark.integration
def test_data_convert_when_yaml_keys_are_not_strings_then_matches_json_output(
    tmp_path: Path,
) -> None:
    """A key has the same spelling in TOML as in JSON."""
    source = tmp_path / "source.yaml"
    source.write_text(
        "true: a\nnull: b\n1.5: c\n1: d\n1e3: e\n2024-01-01T10:00:00Z: f\n",
        encoding="utf-8",
    )

    as_toml = data_convert(str(source), "toml").result
    as_json = data_convert(str(source), "json").result

    assert tomllib.loads(str(as_toml)) == json.loads(str(as_json))


@pytest.mark.integration
def test_data_query_when_toml_has_local_date_then_reads_file(tmp_path: Path) -> None:
    """yq rejects local dates, but the file is still readable in each format."""
    source = tmp_path / "source.toml"
    source.write_text(LOCAL_DATE_TOML, encoding="utf-8")

    as_json = data_query(str(source), ".released", output_format=FormatType.JSON).result
    as_toml = data_query(str(source), ".").result

    assert as_json == "2024-01-01"
    assert tomllib.loads(str(as_toml)) == tomllib.loads(LOCAL_DATE_TOML)


@pytest.mark.integration
def test_data_query_when_toml_to_toml_then_keeps_comments(tmp_path: Path) -> None:
    """Reading a whole TOML file as TOML keeps its comments."""
    source = tmp_path / "source.toml"
    source.write_text("# about the server\n[server]\nport = 80\n", encoding="utf-8")

    assert "# about the server" in str(data_query(str(source), ".").result)


@pytest.mark.integration
def test_data_query_when_toml_string_has_control_character_then_output_is_valid(
    tmp_path: Path,
) -> None:
    """yq writes an invalid escape for control characters."""
    content = '[server]\nbell = "a\\u0007b"\n'
    source = tmp_path / "source.toml"
    source.write_text(content, encoding="utf-8")

    result = data_query(str(source), ".").result

    assert tomllib.loads(str(result)) == tomllib.loads(content)


@pytest.mark.integration
def test_data_get_when_toml_value_is_list_then_returns_json(tmp_path: Path) -> None:
    """A list is not a TOML document, so the default output falls back to JSON."""
    source = tmp_path / "source.toml"
    source.write_text("[[servers]]\nport = 80\n[[servers]]\nport = 81\n", "utf-8")

    result = data(str(source), "get", key_path="servers")

    assert result["format"] == "json"
    assert result["result"] == [{"port": 80}, {"port": 81}]


@pytest.mark.integration
def test_data_get_when_toml_requested_for_list_then_raises(tmp_path: Path) -> None:
    """An explicit request for TOML is not silently answered with JSON."""
    source = tmp_path / "source.toml"
    source.write_text("ports = [80, 81]\n", encoding="utf-8")

    with pytest.raises(ToolError, match="table at the top level"):
        data(str(source), "get", key_path="ports", output_format="toml")


@pytest.mark.integration
def test_data_diff_when_toml_dates_differ_then_reports_change(tmp_path: Path) -> None:
    """Files with local dates can be compared."""
    first = tmp_path / "first.toml"
    first.write_text(LOCAL_DATE_TOML, encoding="utf-8")
    second = tmp_path / "second.toml"
    second.write_text(LOCAL_DATE_TOML.replace("2024", "2025"), encoding="utf-8")

    assert data_diff(str(first), str(second)).summary == "1 values changed"


LOCAL_TIME_TOML = "# shift\n[day]\nstarted = 07:32:00  # early\nended = 17:00:00.5\n"


@pytest.mark.integration
def test_query_whole_toml_when_it_has_local_times_then_returns_it_unchanged(
    tmp_path: Path,
) -> None:
    """Comments and value types are the file's own."""
    source = tmp_path / "day.toml"
    source.write_text(LOCAL_TIME_TOML, encoding="utf-8")

    result = data_query(str(source), ".", output_format=FormatType.TOML).result

    assert result == LOCAL_TIME_TOML


@pytest.mark.integration
@pytest.mark.parametrize(
    ("output_format", "expected"),
    [
        (FormatType.TOML, "started = 07:32:00\nended = 17:00:00.5\n"),
        (FormatType.YAML, "started: 07:32:00\nended: 17:00:00.500000\n"),
    ],
)
def test_query_table_when_it_has_local_times_then_keeps_them(
    tmp_path: Path, output_format: FormatType, expected: str
) -> None:
    """TOML output keeps the time type. YAML output has no trace of the tag."""
    source = tmp_path / "day.toml"
    source.write_text(LOCAL_TIME_TOML, encoding="utf-8")

    result = data_query(str(source), ".day", output_format=output_format).result

    assert result == expected


@pytest.mark.integration
@pytest.mark.parametrize("name", ["source.toml", "source.yaml"])
@pytest.mark.parametrize("text", ["a: b", "*.py", "123", "true", "null", "# x"])
def test_query_string_as_toml_when_it_looks_like_yaml_then_returns_text(
    tmp_path: Path, name: str, text: str
) -> None:
    """A string is not parsed again as YAML."""
    source = tmp_path / name
    assignment = " = " if name.endswith("toml") else ": "
    source.write_text(f'value{assignment}"{text}"\n', encoding="utf-8")

    result = data_query(str(source), ".value", output_format=FormatType.TOML).result

    assert str(result).strip() == text


@pytest.mark.integration
def test_write_toml_when_text_is_not_valid_unicode_then_keeps_the_file(
    tmp_path: Path,
) -> None:
    """The output file is not opened until its content is known to be writable."""
    source = tmp_path / "source.json"
    source.write_text(r'{"s": "\ud800"}', encoding="utf-8")
    target = tmp_path / "target.toml"
    target.write_text("keep = 1\n", encoding="utf-8")

    with pytest.raises(ToolError, match="surrogates"):
        data_convert(str(source), "toml", output_file=str(target))

    assert target.read_text(encoding="utf-8") == "keep = 1\n"
