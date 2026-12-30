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
DATE = "2024-01-02"
DRAFT_3 = "http://json-schema.org/draft-03/schema#"
MAP_WITH_TEXT = {"type": "object", "properties": {"a": TEXT}}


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
        {"const": "2024-01-02"},
        {"anyOf": [TEXT, INTEGER]},
        {"oneOf": [TEXT, INTEGER]},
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
    "rules",
    [
        {"enum": ["january", "february"]},
        {"const": "january"},
        {"pattern": "^v"},
        {"minLength": 11},
        {"type": ["string", "null"], "maxLength": 3},
        {"not": TEXT},
        {"if": TEXT, "then": False},
        {"oneOf": [TEXT, {"enum": ["2024-01-02"]}]},
        {"oneOf": [DAY, {"enum": ["latest"]}]},
    ],
    ids=json.dumps,
)
def test_validate_when_quotes_would_not_help_a_toml_date_then_advises_nothing(
    tmp_path: Path, rules: Any
) -> None:
    result, message = check(tmp_path, "a.toml", "v = 2024-01-02\n", with_key(rules))

    assert result == "not checked"
    assert message == (
        "No other problem was found. 1 date or time without quotes was not "
        "checked ($.v)."
    )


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
    "schema",
    [
        {"not": {"properties": {"v": DAY}}},
        {"oneOf": [{"properties": {"v": DAY}}, {"properties": {"other": TEXT}}]},
        {"if": {"properties": {"v": DAY}}, "then": False},
    ],
    ids=["not", "oneOf", "if"],
)
def test_validate_when_a_rule_refuses_what_a_toml_date_fits_as_text_then_waits(
    tmp_path: Path, schema: Any
) -> None:
    """The date fits the format as text, and the rule above it then refuses the file."""
    result, message = check(tmp_path, "a.toml", "v = 2024-01-02\n", schema)

    assert result == "not checked"
    assert "1 date or time without quotes was not checked ($.v)" in message


@pytest.mark.parametrize(
    "schema",
    [
        {"properties": {"v": TEXT}, "not": {"properties": {"v": {"const": DATE}}}},
        {
            "anyOf": [
                {"properties": {"v": {"type": "string", "maxLength": 3}}},
                {"properties": {"v": INTEGER}},
            ]
        },
    ],
    ids=["not", "anyOf"],
)
def test_validate_when_quotes_would_break_a_rule_above_a_toml_date_then_advises_none(
    tmp_path: Path, schema: Any
) -> None:
    """The quoted text breaks a rule whose error sits above the date, not at it."""
    result, message = check(tmp_path, "a.toml", f"v = {DATE}\n", schema)

    assert result == "not checked"
    assert "quotes around" not in message


def test_validate_when_a_toml_date_beside_an_undecided_one_fits_then_names_only_it(
    tmp_path: Path,
) -> None:
    """The date in "deep" fits its format, so the file waits for the other one alone."""
    schema = {
        "if": {"properties": {"a": TEXT}},
        "then": {"properties": {"q": {}}},
        "properties": {"a": {}, "deep": {"properties": {"z": DAY}}},
        "unevaluatedProperties": False,
    }
    content = f"a = {DATE}\n\n[deep]\nz = 2024-05-06\n"

    result, message = check(tmp_path, "a.toml", content, schema)

    assert result == "not checked"
    assert "1 date or time without quotes was not checked ($.a)" in message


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


def test_validate_when_a_key_next_to_a_toml_date_fits_no_part_then_reports_it(
    tmp_path: Path,
) -> None:
    schema = {"allOf": [{"properties": {"note": TEXT}}], "unevaluatedProperties": False}

    result, message = check(tmp_path, "a.toml", "note = 2024-01-03\nx = 1\n", schema)

    assert result == "invalid"
    assert "'x' was unexpected" in message
    assert "1 date or time without quotes was not checked ($.note)" in message


def test_validate_when_a_value_next_to_a_toml_date_fits_no_part_then_reports_it(
    tmp_path: Path,
) -> None:
    result, message = check(
        tmp_path, "a.toml", "v = 2024-01-02\nn = 1\n", {"unevaluatedProperties": TEXT}
    )

    assert result == "invalid"
    assert "'n' was unevaluated and invalid" in message


def test_validate_when_an_item_next_to_a_toml_date_fits_no_part_then_reports_it(
    tmp_path: Path,
) -> None:
    schema = with_key({"allOf": [{"prefixItems": [TEXT]}], "unevaluatedItems": False})

    result, message = check(tmp_path, "a.toml", "v = [2024-01-02, 1]\n", schema)

    assert result == "invalid"
    assert "Unevaluated items are not allowed (1 was unexpected)" in message


def test_validate_when_a_toml_date_decides_which_keys_are_checked_then_blames_none(
    tmp_path: Path,
) -> None:
    """The date decides whether "then" applies, and so whether "x" is checked."""
    schema = {
        "if": {"properties": {"a": TEXT}},
        "then": {"properties": {"x": {}}},
        "unevaluatedProperties": False,
    }

    result, message = check(tmp_path, "a.toml", "a = 2024-01-02\nx = 1\n", schema)

    assert result == "not checked"
    assert "unexpected" not in message


@pytest.mark.parametrize(
    "rules", [{"disallow": [MAP_WITH_TEXT]}, {"type": [MAP_WITH_TEXT, "integer"]}]
)
def test_validate_when_draft_3_names_a_schema_that_a_toml_date_decides_then_waits(
    tmp_path: Path, rules: Any
) -> None:
    schema = {"$schema": DRAFT_3, "properties": {"v": rules}}

    result, message = check(tmp_path, "a.toml", "[v]\na = 2024-01-02\n", schema)

    assert result == "not checked"
    assert "1 date or time without quotes was not checked ($.v.a)" in message


@pytest.mark.parametrize(
    ("content", "rules", "error"),
    [
        ("[v]\na = 'x'\n", {"disallow": [MAP_WITH_TEXT]}, "is disallowed for"),
        ("[v]\na = 1\n", {"type": [MAP_WITH_TEXT, "integer"]}, "is not of type"),
    ],
)
def test_validate_when_draft_3_names_a_schema_and_no_date_decides_it_then_reports(
    tmp_path: Path, content: str, rules: Any, error: str
) -> None:
    schema = {"$schema": DRAFT_3, "properties": {"v": rules}}

    result, message = check(tmp_path, "a.toml", content, schema)

    assert result == "invalid"
    assert error in message


def test_validate_when_a_list_with_a_toml_date_has_true_where_one_fits_then_is_invalid(
    tmp_path: Path,
) -> None:
    """``true`` and ``1`` are different values, whatever the date next to them means."""
    schema = with_key({"enum": [[1, "2024-01-02"]]})

    result, message = check(tmp_path, "a.toml", "v = [true, 2024-01-02]\n", schema)

    assert result == "invalid"
    assert "is not one of" in message


def test_validate_when_a_rule_for_unchecked_keys_is_inside_one_then_blames_no_date(
    tmp_path: Path,
) -> None:
    """The item before the date goes through the same rule, which must not end it."""
    inner = {"unevaluatedProperties": False, "type": "string"}
    schema = with_key({"unevaluatedItems": inner})

    result, message = check(tmp_path, "a.toml", "v = ['a', 2024-01-02]\n", schema)

    assert result == "not checked"
    assert "unexpected" not in message


@pytest.mark.parametrize("wrap", ["none", "allOf", "anyOf", "$ref", "else"])
def test_validate_when_a_toml_date_decides_an_if_then_blames_no_key_of_a_branch(
    tmp_path: Path, wrap: str
) -> None:
    rules: dict[str, Any] = {
        "if": {"properties": {"v": TEXT}},
        "then": {"properties": {"v": {}}},
        "else": {"properties": {"v": {}, "n": {}}},
    }
    wrapped = {
        "none": rules,
        "allOf": {"allOf": [rules]},
        "anyOf": {"anyOf": [rules]},
        "$ref": {"$ref": "#/$defs/rules"},
        "else": {"if": {"required": ["other"]}, "else": rules},
    }[wrap]
    schema = wrapped | {"$defs": {"rules": rules}, "unevaluatedProperties": False}

    result, _ = check(tmp_path, "a.toml", "v = 2024-01-02\nn = 1\n", schema)

    assert result == "not checked"


def test_validate_when_another_key_decides_an_if_then_reports_an_unknown_key(
    tmp_path: Path,
) -> None:
    schema = {
        "properties": {"v": TEXT, "kind": TEXT},
        "if": {"properties": {"kind": {"const": "big"}}},
        "then": {"properties": {"n": {}}},
        "unevaluatedProperties": False,
    }
    content = 'v = 2024-01-02\nn = 1\nkind = "small"\n'

    result, message = check(tmp_path, "a.toml", content, schema)

    assert result == "invalid"
    assert "'n' was unexpected" in message


def test_validate_when_both_branches_refuse_a_toml_date_then_is_invalid(
    tmp_path: Path,
) -> None:
    rules = {"if": TEXT, "then": {"minimum": 1, "type": "integer"}, "else": False}

    result, _ = check(tmp_path, "a.toml", "v = 2024-01-02\n", with_key(rules))

    assert result == "invalid"


@pytest.mark.parametrize(
    ("limits", "content", "expected"),
    [
        ({"minContains": 2}, "v = [2024-01-02]", "invalid"),
        ({"maxContains": 1}, 'v = ["a", "b", 2024-01-02]', "invalid"),
        ({"minContains": 2}, 'v = ["a", 2024-01-02]', "not checked"),
        ({"maxContains": 1}, 'v = ["a", 2024-01-02]', "not checked"),
        ({"minContains": 1, "maxContains": 2}, 'v = ["a", 2024-01-02]', "valid"),
    ],
)
def test_validate_when_a_toml_date_can_match_contains_then_counts_with_and_without_it(
    tmp_path: Path, limits: dict[str, int], content: str, expected: str
) -> None:
    schema = with_key({"contains": TEXT} | limits)

    result, _ = check(tmp_path, "a.toml", content, schema)

    assert result == expected
