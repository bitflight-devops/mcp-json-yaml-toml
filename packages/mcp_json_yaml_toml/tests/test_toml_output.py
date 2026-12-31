"""Tests for writing TOML and for reading TOML that yq cannot parse."""

from __future__ import annotations

import datetime
import json
import subprocess
import tomllib
from typing import TYPE_CHECKING, Any, Literal

import pytest
from fastmcp.exceptions import ToolError

from mcp_json_yaml_toml.backends.base import FormatType, YQExecutionError
from mcp_json_yaml_toml.backends.yq import execute_yq
from mcp_json_yaml_toml.server import data, data_diff, data_query
from mcp_json_yaml_toml.toml_utils import load_toml
from mcp_json_yaml_toml.yaml_utils import load_yaml_documents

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
def test_convert_when_json_to_toml_then_keeps_every_value(
    tmp_path: Path, content: dict[str, Any]
) -> None:
    """Every value and its type survives the conversion."""
    source = tmp_path / "source.json"
    source.write_text(json.dumps(content), encoding="utf-8")

    result = data_query(str(source), ".", output_format=FormatType.TOML).result

    converted = tomllib.loads(result)
    assert json.dumps(converted, sort_keys=True) == json.dumps(content, sort_keys=True)


@pytest.mark.integration
def test_convert_when_yaml_to_toml_then_resolves_anchors_and_keeps_dates(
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

    result = data_query(str(source), ".", output_format=FormatType.TOML).result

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
        ("list.json", "[1, 2]", "table at the top level"),
        ("documents.yaml", "a: 1\n---\nb: 2\n", "2 results"),
        ("recursive.yaml", "v: &x [*x]\n", "contains it"),
        ("same_key.yaml", 'a: {1: x, "1": y}\n', "duplicate key"),
        ("list_key.yaml", "a:\n  ? [1, 2]\n  : x\n", r"as a key \(at 'a'\)"),
        ("large.json", '{"a": 9223372036854775808}', r"64 bits \(at 'a'\)"),
    ],
)
def test_convert_when_toml_cannot_store_data_then_raises(
    tmp_path: Path, name: str, content: str, message: str
) -> None:
    """Data TOML cannot hold is reported, not dropped."""
    source = tmp_path / name
    source.write_text(content, encoding="utf-8")

    with pytest.raises(ToolError, match=message):
        data_query(str(source), ".", output_format=FormatType.TOML)


@pytest.mark.integration
def test_convert_when_yaml_keys_are_not_strings_then_matches_json_output(
    tmp_path: Path,
) -> None:
    """A key has the same spelling in TOML as in JSON."""
    source = tmp_path / "source.yaml"
    source.write_text(
        "true: a\nnull: b\n1.5: c\n1: d\n1e3: e\n2024-01-01T10:00:00Z: f\n",
        encoding="utf-8",
    )

    as_toml = data_query(str(source), ".", output_format=FormatType.TOML).result
    as_json = data_query(str(source), ".", output_format=FormatType.JSON).result

    assert tomllib.loads(as_toml) == as_json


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
    content = '[server]\nmark = "a\\u0001b"\n'
    source = tmp_path / "source.toml"
    source.write_text(content, encoding="utf-8")

    result = data_query(str(source), ".server").result

    assert tomllib.loads(str(result)) == {"mark": "a\u0001b"}


@pytest.mark.integration
def test_data_get_when_toml_value_is_list_then_returns_json(tmp_path: Path) -> None:
    """A list is not a TOML document, so the default output falls back to JSON."""
    source = tmp_path / "source.toml"
    source.write_text("[[servers]]\nport = 80\n[[servers]]\nport = 81\n", "utf-8")

    result = data(str(source), key_path="servers")

    assert result["format"] == "json"
    assert result["result"] == [{"port": 80}, {"port": 81}]


@pytest.mark.integration
def test_data_get_when_toml_requested_for_list_then_raises(tmp_path: Path) -> None:
    """An explicit request for TOML is not silently answered with JSON."""
    source = tmp_path / "source.toml"
    source.write_text("ports = [80, 81]\n", encoding="utf-8")

    with pytest.raises(ToolError, match="table at the top level"):
        data(str(source), key_path="ports", output_format="toml")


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
        (FormatType.YAML, "started: 07:32:00\nended: 17:00:00.5\n"),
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
def test_convert_when_text_is_not_valid_unicode_then_raises(tmp_path: Path) -> None:
    source = tmp_path / "source.json"
    source.write_text(r'{"s": "\ud800"}', encoding="utf-8")

    with pytest.raises(ToolError, match="surrogates"):
        data_query(str(source), ".", output_format=FormatType.TOML)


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
@pytest.mark.parametrize("output_format", [FormatType.JSON, FormatType.YAML])
def test_query_when_toml_keys_are_patterns_then_keeps_each_key(
    file_patterns: Path, output_format: FormatType
) -> None:
    result = data_query(
        str(file_patterns),
        ".tool.ruff.lint.per-file-ignores",
        output_format=output_format,
    ).result

    assert load_yaml_documents(str(result)) == [FILE_PATTERNS]


@pytest.mark.integration
@pytest.mark.parametrize("output_format", ["json", "toml"])
def test_get_when_later_toml_key_is_a_pattern_then_returns_own_value(
    tmp_path: Path, output_format: Literal["json", "toml"]
) -> None:
    path = tmp_path / "config.toml"
    path.write_text('port = 80\n"p*" = 443\n', encoding="utf-8")

    result = data(str(path), key_path="port", output_format=output_format)

    assert str(result["result"]).strip() == "80"


@pytest.mark.integration
def test_outline_when_toml_keys_are_patterns_then_lists_each_key(
    file_patterns: Path,
) -> None:
    outline = data(str(file_patterns), return_type="keys")["result"]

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
def test_query_when_toml_table_name_matches_a_value_then_reads_file(
    tmp_path: Path,
) -> None:
    path = tmp_path / "config.toml"
    path.write_text(
        '[servers]\ndefault = "a"\n\n[servers."*"]\nport = 80\n', encoding="utf-8"
    )

    result = data_query(
        str(path), ".servers.default", output_format=FormatType.JSON
    ).result

    assert result == "a"


@pytest.mark.integration
@pytest.mark.parametrize("output_format", [FormatType.JSON, FormatType.YAML])
@pytest.mark.parametrize(
    ("content", "expected"),
    [
        ("a = {b.c = 1, b.d = 2}\n", {"a": {"b": {"c": 1, "d": 2}}}),
        ('"<<" = 1\n', {"<<": 1}),
        ("a = 0b1011\n", {"a": 11}),
        ("# only a comment\n", {}),
        ('a = {\n  b = "\\e",\n}\n', {"a": {"b": "\x1b"}}),
        (
            "z = {q = 1,}\n[[a.b]]\n[c]\n[[a.b.d]]\nn = 1\n",
            {"z": {"q": 1}, "a": {"b": [{"d": [{"n": 1}]}]}, "c": {}},
        ),
    ],
    ids=["dotted-inline", "merge-key", "binary", "no-keys", "toml-1.1", "split-list"],
)
def test_query_when_toml_is_valid_then_returns_every_value(
    tmp_path: Path, content: str, expected: dict[str, Any], output_format: FormatType
) -> None:
    source = tmp_path / "source.toml"
    source.write_text(content, encoding="utf-8")

    result = data_query(str(source), ".", output_format=output_format).result

    values = load_yaml_documents(result) if isinstance(result, str) else [result]
    assert values == [expected]


@pytest.mark.integration
def test_query_when_toml_integer_is_above_64_bits_then_names_it(tmp_path: Path) -> None:
    source = tmp_path / "source.toml"
    source.write_text("[a]\nb = 18446744073709551616\n", encoding="utf-8")

    with pytest.raises(ToolError, match=r"64 bits \(at 'a\.b'\)"):
        data_query(str(source), ".", output_format=FormatType.JSON)


@pytest.mark.integration
def test_query_when_toml_is_not_utf8_then_says_where(tmp_path: Path) -> None:
    source = tmp_path / "source.toml"
    source.write_bytes(b'a = "\xff"\n')

    with pytest.raises(ToolError, match=r"not UTF-8 text \(byte 5\)"):
        data_query(str(source), ".a", output_format=FormatType.TOML)


@pytest.mark.integration
def test_diff_when_a_toml_file_is_broken_then_names_that_file(tmp_path: Path) -> None:
    good, broken = tmp_path / "good.toml", tmp_path / "broken.toml"
    good.write_text("a = 1\n", encoding="utf-8")
    broken.write_text("a = \n", encoding="utf-8")

    with pytest.raises(ToolError, match=r"broken\.toml"):
        data_diff(str(good), str(broken))


def test_execute_yq_when_toml_file_is_gone_then_raises_execution_error(
    tmp_path: Path,
) -> None:
    with pytest.raises(YQExecutionError, match=r"gone\.toml"):
        execute_yq(
            ".a", input_file=tmp_path / "gone.toml", input_format=FormatType.TOML
        )


@pytest.mark.integration
@pytest.mark.parametrize(
    "output_format", [FormatType.JSON, FormatType.YAML, FormatType.TOML]
)
@pytest.mark.parametrize(
    ("date", "expected"),
    [
        ("1979-05-27T00:32:00.123456789Z", "1979-05-27T00:32:00.123456789Z"),
        ("1979-05-27 07:32:00.120+00:00", "1979-05-27T07:32:00.120+00:00"),
        ("07:32:00.123456789", "07:32:00.123456789"),
        ("1979-05-27T07:32Z", "1979-05-27T07:32:00Z"),
    ],
    ids=["nanoseconds", "offset", "time", "no-seconds"],
)
def test_query_when_toml_has_a_date_then_keeps_its_digits_and_offset(
    tmp_path: Path, date: str, expected: str, output_format: FormatType
) -> None:
    source = tmp_path / "source.toml"
    source.write_text(f"when = {date}\n", encoding="utf-8")

    result = data_query(str(source), ".when", output_format=output_format).result

    assert str(result).strip() == expected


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
def test_query_when_toml_cannot_be_read_then_says_why(
    tmp_path: Path, content: bytes, message: str
) -> None:
    source = tmp_path / "source.toml"
    source.write_bytes(content)

    with pytest.raises(ToolError, match=message):
        data_query(str(source), ".b", output_format=FormatType.JSON)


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
@pytest.mark.parametrize(
    ("expression", "expected"),
    [
        ('.a tag = "!!int"', ("15", "'2024-01-01T10:00:00'", "7")),
        ('.d tag = "!!timestamp"', ('"15"', "!!timestamp 2024-01-01T10:00:00", "7")),
        ('.n style = "single"', ('"15"', "'2024-01-01T10:00:00'", "'7'")),
    ],
    ids=["to number", "to date", "quote a number"],
)
def test_query_when_expression_changes_a_type_then_yaml_quotes_follow_it(
    tmp_path: Path, expression: str, expected: tuple[str, str, str]
) -> None:
    text, date, number = expected
    source = tmp_path / "source.toml"
    source.write_text(
        'a = "15"\nd = "2024-01-01T10:00:00"\nlocal = 2024-01-01T10:00:00\nn = 7\n',
        encoding="utf-8",
    )

    result = data_query(str(source), expression, output_format=FormatType.YAML).result

    local = "local: 2024-01-01T10:00:00"
    assert result == f"a: {text}\nd: {date}\n{local}\nn: {number}\n"


@pytest.mark.integration
@pytest.mark.parametrize(
    ("expression", "expected"),
    [
        (".a", "inf\n"),
        (".b[]", "1.0\n-inf\nnan\n"),
        (".a > 1", "true\n"),
        (".a * 2", "inf\n"),
        ('{"x": -1 * .a}', "x = -inf\n"),
    ],
    ids=["one", "several", "compare", "calculate", "table"],
)
def test_query_when_toml_has_infinity_then_result_is_as_in_toml(
    tmp_path: Path, expression: str, expected: str
) -> None:
    source = tmp_path / "source.toml"
    source.write_text("a = inf\nb = [1.0, -inf, nan]\n", encoding="utf-8")

    assert data_query(str(source), expression).result == expected


@pytest.mark.integration
@pytest.mark.parametrize(
    ("expression", "expected"),
    [
        (".", "a: .inf\nb:\n  - 1.0\n  - -.inf\n  - .nan\ns: inf\n"),
        ("[.b[] | select(. < 0)]", "- -.inf\n"),
        (".a * 2", ".inf\n"),
        (".a, .a", ".inf\n.inf\n"),
    ],
    ids=["convert", "compare", "calculate", "twice"],
)
def test_query_when_toml_has_infinity_then_yaml_has_it_too(
    tmp_path: Path, expression: str, expected: str
) -> None:
    source = tmp_path / "source.toml"
    source.write_text('a = inf\nb = [1.0, -inf, nan]\ns = "inf"\n', encoding="utf-8")

    result = data_query(str(source), expression, output_format=FormatType.YAML).result

    assert result == expected


@pytest.mark.integration
@pytest.mark.parametrize(
    ("expression", "expected"),
    [
        (".mode", "0o755"),
        (".size", "1_000"),
        (".mode + 1", "0o756"),
        (".mode, .name, .size", "0o755\nx\n493\n1_000"),
    ],
)
def test_query_when_toml_has_a_number_then_keeps_its_notation(
    tmp_path: Path, expression: str, expected: str
) -> None:
    source = tmp_path / "source.toml"
    source.write_text(
        'mode = 0o755\nsize = 1_000\nname = "x\\n493"\n', encoding="utf-8"
    )

    result = data_query(str(source), expression).result

    assert str(result).strip() == expected


@pytest.mark.integration
def test_query_when_a_toml_table_becomes_yaml_text_then_it_is_tidy(
    tmp_path: Path,
) -> None:
    source = tmp_path / "source.toml"
    source.write_text('[t]\nname = "x"\nport = 80\n', encoding="utf-8")

    result = data_query(
        str(source), ".t | @yaml # as text", output_format=FormatType.JSON
    ).result

    assert result == "name: x\nport: 80\n"


@pytest.mark.integration
def test_query_when_a_pattern_key_hides_a_number_then_returns_the_right_one(
    tmp_path: Path,
) -> None:
    source = tmp_path / "source.toml"
    source.write_text('port = 0x50\n"p*" = 443\n', encoding="utf-8")

    assert data_query(str(source), ".port").result == "80\n"


@pytest.mark.integration
def test_query_table_when_a_list_has_dates_beside_a_pattern_key_then_keeps_them(
    tmp_path: Path,
) -> None:
    source = tmp_path / "source.toml"
    table = 'd = [2024-01-02T03:04:05Z, 2024-01-02, "x"]\n"d*" = 1\n'
    source.write_text(f"[t]\n{table}", encoding="utf-8")

    result = data_query(str(source), ".t").result

    assert tomllib.loads(str(result)) == tomllib.loads(table)


@pytest.mark.integration
@pytest.mark.parametrize(
    ("value", "other"),
    [
        ("1", "true"),
        ("1", "1.0"),
        ("2024-01-01T00:00:00Z", "2024-01-01T01:00:00+01:00"),
    ],
    ids=["boolean", "float", "offset"],
)
def test_query_table_when_a_pattern_key_has_an_equal_value_then_keeps_the_right_one(
    tmp_path: Path, value: str, other: str
) -> None:
    source = tmp_path / "source.toml"
    source.write_text(f'port = {value}\n"p*" = {other}\n', encoding="utf-8")

    result = data_query(str(source), '{"x": .port}').result

    assert result == f"x = {value}\n"


@pytest.mark.integration
@pytest.mark.parametrize("output_format", [FormatType.JSON, FormatType.TOML])
def test_query_when_brackets_do_not_match_then_says_so(
    tmp_path: Path, output_format: FormatType
) -> None:
    source = tmp_path / "source.toml"
    source.write_text("a = 1\n[b]\nc = {d = 1}\n", encoding="utf-8")

    with pytest.raises(ToolError, match="bad expression"):
        data_query(str(source), ".b) | (.c", output_format=output_format)


@pytest.mark.integration
def test_query_when_a_bracket_is_in_text_or_a_comment_then_it_does_not_count(
    tmp_path: Path,
) -> None:
    source = tmp_path / "source.toml"
    source.write_text('a = "x"\n', encoding="utf-8")

    result = data_query(
        str(source), '.a + ")" # :)', output_format=FormatType.JSON
    ).result

    assert str(result).strip('"\n') == "x)"


@pytest.mark.integration
@pytest.mark.parametrize("extra", ["", "t = 01:02:03.5\n"], ids=["plain", "time"])
def test_query_when_a_toml_float_is_a_version_then_text_and_yaml_keep_its_digits(
    tmp_path: Path, extra: str
) -> None:
    source = tmp_path / "source.toml"
    source.write_text(f"python = 3.10\n{extra}", encoding="utf-8")

    text = data_query(str(source), '"python" + .python').result
    as_yaml = data_query(
        str(source), '{"v": .python}', output_format=FormatType.YAML
    ).result

    assert text == "python3.10\n"
    assert as_yaml == "v: 3.10\n"


@pytest.mark.integration
def test_query_when_text_beside_a_number_has_a_line_separator_then_keeps_it(
    tmp_path: Path,
) -> None:
    source = tmp_path / "source.toml"
    source.write_text('a = "x\u2028y"\nn = 0x5\n', encoding="utf-8")

    assert data_query(str(source), ".a, .n").result == "x\u2028y\n0x5\n"


@pytest.mark.integration
def test_query_when_each_run_has_another_order_then_no_number_is_lost(
    tmp_path: Path,
) -> None:
    source = tmp_path / "source.toml"
    source.write_text('l = [1, 2, "2 # keep"]\n', encoding="utf-8")

    for _ in range(20):
        result = data_query(str(source), ".l | shuffle | .[]").result
        assert sorted(str(result).splitlines()) == ["1", "2", "2 # keep"]


@pytest.mark.integration
@pytest.mark.parametrize("expression", ["", " ", "# all"])
def test_query_when_expression_is_blank_then_returns_the_whole_file(
    tmp_path: Path, expression: str
) -> None:
    source = tmp_path / "source.toml"
    source.write_text("a = 1\n", encoding="utf-8")

    result = data_query(str(source), expression, output_format=FormatType.YAML).result

    assert result == "a: 1\n"


@pytest.mark.integration
def test_query_when_yq_takes_too_long_for_the_comments_then_says_so(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    source = tmp_path / "source.toml"
    source.write_text("[t]\na = 1 # note\n", encoding="utf-8")
    run = subprocess.run

    def run_too_long_on_toml(cmd: list[str], **options: Any) -> Any:
        if b"# note" in (options.get("input") or b""):
            raise subprocess.TimeoutExpired(cmd, 30)
        return run(cmd, **options)

    monkeypatch.setattr(subprocess, "run", run_too_long_on_toml)

    with pytest.raises(ToolError, match="timed out"):
        data_query(str(source), ".t")


@pytest.mark.integration
def test_query_when_a_yaml_file_it_loads_has_a_tagged_float_then_yaml_keeps_the_tag(
    tmp_path: Path,
) -> None:
    source = tmp_path / "source.toml"
    source.write_text("a = 1\n", encoding="utf-8")
    other = tmp_path / "other.yaml"
    other.write_text("x: !!float 1\n", encoding="utf-8")

    result = data_query(
        str(source), f'load("{other.as_posix()}")', output_format=FormatType.YAML
    ).result

    assert result == "x: !!float 1\n"


@pytest.mark.integration
def test_query_when_quoted_text_that_is_no_yaml_gets_a_tag_then_returns_it(
    tmp_path: Path,
) -> None:
    source = tmp_path / "source.toml"
    source.write_text('a = "[x"\n', encoding="utf-8")
    expression = '.a style = "single" | .a tag = "!foo"'

    result = data_query(str(source), expression, output_format=FormatType.YAML).result

    assert result == "a: !foo '[x'\n"


@pytest.mark.integration
def test_query_when_expression_sets_a_style_then_infinity_is_still_a_number(
    tmp_path: Path,
) -> None:
    source = tmp_path / "source.toml"
    source.write_text("i = inf\n[u]\nx = -inf # n\n", encoding="utf-8")

    result = data_query(str(source), '.. style = "flow"').result

    assert tomllib.loads(str(result)) == {"i": float("inf"), "u": {"x": float("-inf")}}
