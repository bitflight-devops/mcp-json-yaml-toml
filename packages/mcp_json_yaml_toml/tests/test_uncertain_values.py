"""Tests for values that a schema can only partly check, such as dates in TOML."""

from __future__ import annotations

import json
from typing import TYPE_CHECKING, Any

import pytest

from mcp_json_yaml_toml.server import data_schema
from mcp_json_yaml_toml.tools.hook import check_changed_files

if TYPE_CHECKING:
    from pathlib import Path

DRAFT_7 = "http://json-schema.org/draft-07/schema#"
TEXT = {"type": "string"}
INTEGER = {"type": "integer"}
DAY = {"type": "string", "format": "date"}


def check(
    tmp_path: Path, name: str, content: str, schema: Any, **arguments: Any
) -> tuple[str, str]:
    """Check a file, and return the result and the message."""
    file = tmp_path / name
    file.write_text(content, encoding="utf-8")
    schema_file = tmp_path / "rules.schema.json"
    schema_file.write_text(json.dumps(schema), encoding="utf-8")
    result: dict[str, Any] = data_schema(
        "validate", str(file), schema_path=str(schema_file), **arguments
    )
    return result["schema_check"], result.get("schema_message", "")


def with_key(rules: Any) -> dict[str, Any]:
    """Make a schema that has rules for the key ``v`` and wants a number in ``n``."""
    return {"properties": {"v": rules, "n": INTEGER}}


@pytest.mark.parametrize(
    "rules",
    [
        TEXT,
        {"enum": ["2024-01-02"]},
        {"enum": ["january", "february"]},
        {"const": "2024-01-02"},
        {"pattern": "^v"},
        {"minLength": 11},
        {"type": ["string", "null"], "maxLength": 3},
        {"anyOf": [TEXT, INTEGER]},
        {"oneOf": [TEXT, INTEGER]},
        {"not": TEXT},
        {"if": TEXT, "then": False},
        {"$ref": "#/$defs/draft7"},
    ],
    ids=json.dumps,
)
def test_validate_when_toml_date_stands_for_text_then_advises_quotes(
    tmp_path: Path, rules: Any
) -> None:
    schema = with_key(rules) | {"$defs": {"draft7": {"$schema": DRAFT_7} | TEXT}}

    result, message = check(tmp_path, "a.toml", "v = 2024-01-02\n", schema)

    assert result == "not checked"
    assert "1 date or time without quotes was not checked ($.v)" in message
    assert "put quotes around it" in message


@pytest.mark.parametrize(
    ("value", "text_format"),
    [
        ("2024-01-02", "date"),
        ("2024-01-02T03:04:05Z", "date-time"),
        ("2024-01-02 03:04:05", "date-time"),
        ("03:04:05", "time"),
    ],
)
def test_validate_when_toml_date_has_the_format_then_is_valid(
    tmp_path: Path, value: str, text_format: str
) -> None:
    schema = with_key({
        "type": "string",
        "format": text_format,
        "pattern": r"^\S+( \S+)?$",
    })

    assert check(tmp_path, "a.toml", f"v = {value}\n", schema) == ("valid", "")


@pytest.mark.parametrize(
    ("value", "text_format"),
    [
        ("03:04:05", "date"),
        ("03:04:05", "date-time"),
        ("2024-01-02", "time"),
        ("2024-01-02", "date-time"),
        ("2024-01-02T03:04:05Z", "date"),
    ],
)
def test_validate_when_toml_date_has_another_format_then_does_not_advise_quotes(
    tmp_path: Path, value: str, text_format: str
) -> None:
    schema = with_key({"type": "string", "format": text_format})

    result, message = check(tmp_path, "a.toml", f"v = {value}\n", schema)

    assert result == "not checked"
    assert "another kind of date or time" in message
    assert "quotes around" not in message


@pytest.mark.parametrize(
    ("name", "shown"), [("a.toml", "2024-01-02"), ("a.yaml", "'2024-01-02'")]
)
@pytest.mark.parametrize(
    "rules",
    [
        INTEGER,
        {"type": ["object", "array", "boolean", "null"]},
        {"enum": [1, None]},
        {"anyOf": [INTEGER, {"type": "object"}]},
    ],
    ids=json.dumps,
)
def test_validate_when_a_date_stands_for_other_data_then_is_invalid(
    tmp_path: Path, name: str, shown: str, rules: Any
) -> None:
    content = "v = 2024-01-02\n" if name == "a.toml" else "v: 2024-01-02\n"

    result, message = check(tmp_path, name, content, with_key(rules))

    assert result == "invalid"
    assert message.startswith("$.v: ")
    assert shown in message


@pytest.mark.parametrize(
    ("items", "expected"),
    [
        ("2024-01-02, 2024-01-03", "valid"),
        ("2024-01-02, 2024-01-02", "invalid"),
        ("2024-01-02, '2024-01-02'", "not checked"),
    ],
)
def test_validate_when_a_toml_list_with_dates_must_have_no_repeats_then_compares_them(
    tmp_path: Path, items: str, expected: str
) -> None:
    schema = with_key({"uniqueItems": True})

    assert check(tmp_path, "a.toml", f"v = [{items}]\n", schema)[0] == expected


def test_validate_when_a_toml_date_fits_then_unknown_keys_next_to_it_are_reported(
    tmp_path: Path,
) -> None:
    schema = {"properties": {"v": DAY}, "unevaluatedProperties": False}

    assert check(tmp_path, "a.toml", "v = 2024-01-02\n", schema)[0] == "valid"
    result, message = check(tmp_path, "a.toml", "v = 2024-01-02\nw = 1\n", schema)
    assert (result, "'w' was unexpected" in message) == ("invalid", True)


def test_validate_when_a_real_error_is_next_to_a_toml_date_then_reports_both(
    tmp_path: Path,
) -> None:
    result, message = check(
        tmp_path, "a.toml", "n = 'x'\nv = 2024-01-02\n", with_key(TEXT)
    )

    assert result == "invalid"
    assert message.startswith("$.n: 'x' is not of type 'integer'. 1 date or time")


def test_validate_when_many_toml_dates_stand_for_text_then_names_some(
    tmp_path: Path,
) -> None:
    dates = ", ".join(["2024-01-02"] * 12)

    _, message = check(
        tmp_path, "a.toml", f"v = [{dates}]\n", with_key({"items": TEXT})
    )

    assert "12 dates or times without quotes were not checked ($.v[0], " in message
    assert "and 2 more)" in message


@pytest.mark.parametrize(
    ("value", "rules"),
    [
        ("2024-01-02", TEXT),
        ("2024-01-02", {"enum": ["2024-01-02"], "maxLength": 10}),
        ("2024-1-2", {"const": "2024-1-2"}),
        ("2001-12-14 21:59:43.10 -5", {"pattern": r"^2001-12-14 21:59:43\.10 -5$"}),
        ("2024-01-02T03:04:05Z", {"type": "string", "format": "date-time"}),
    ],
)
def test_validate_when_a_yaml_date_stands_for_text_then_is_its_text_in_the_file(
    tmp_path: Path, value: str, rules: Any
) -> None:
    assert check(tmp_path, "a.yaml", f"v: {value}\n", with_key(rules)) == ("valid", "")


@pytest.mark.parametrize(
    ("content", "schema", "error"),
    [
        ("v: 2024-01-02", with_key({"pattern": "^v"}), "does not match '^v'"),
        ("v: 2024-01-02", with_key({"enum": ["2024"]}), "is not one of ['2024']"),
        ("v: [2024-1-2, 2024-1-2]", with_key({"uniqueItems": True}), "non-unique"),
        ("2024-1-2: x", {"propertyNames": {"maxLength": 7}}, "'2024-1-2' is too long"),
    ],
)
def test_validate_when_the_text_of_a_yaml_date_is_wrong_then_is_invalid(
    tmp_path: Path, content: str, schema: Any, error: str
) -> None:
    result, message = check(tmp_path, "a.yaml", content, schema)

    assert result == "invalid"
    assert error in message


def report_after_edit(tmp_path: Path, name: str, content: str, schema: Any) -> str:
    """Return what the hook reports for a new file that names its schema."""
    schema_file = tmp_path / "rules.schema.json"
    schema_file.write_text(json.dumps(schema), encoding="utf-8")
    file = tmp_path / name
    link = (
        f"#:schema {schema_file.as_uri()}"
        if name.endswith("toml")
        else f"# yaml-language-server: $schema={schema_file.as_uri()}"
    )
    file.write_text(f"{link}\n{content}", encoding="utf-8")
    return check_changed_files(str(tmp_path), file_path=str(file))


def test_hook_when_a_toml_date_stands_for_text_then_reports_only_real_errors(
    tmp_path: Path,
) -> None:
    schema = with_key(TEXT)

    assert report_after_edit(tmp_path, "a.toml", "v = 2024-01-02\n", schema) == "{}"
    report = report_after_edit(tmp_path, "b.toml", "v = 2024-01-02\nn = 'x'\n", schema)
    assert "$.n: 'x' is not of type 'integer'" in report
    assert "$.v" not in report
