"""Tests for values that a schema can only partly check, such as dates in TOML."""

from __future__ import annotations

import json
import random
from collections import Counter
from pathlib import Path
from typing import Any

import pytest

from mcp_json_yaml_toml.server import data_schema
from mcp_json_yaml_toml.services.schema_validation import build_validator, find_problems
from mcp_json_yaml_toml.tools.hook import check_changed_files
from mcp_json_yaml_toml.uncertain_values import TaggedValue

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
        {
            "if": {"properties": {"v": DAY}},
            "then": {"properties": {"v": {}}},
            "else": {"properties": {"v": {}, "n": {}}},
            "unevaluatedProperties": False,
        },
        {"$schema": DRAFT_3, "disallow": [{"properties": {"v": DAY}}]},
    ],
    ids=["not", "oneOf", "if", "unevaluatedProperties", "disallow"],
)
def test_validate_when_a_rule_refuses_what_a_toml_date_fits_as_text_then_waits(
    tmp_path: Path, schema: Any
) -> None:
    """The date fits the format as text, and the rule above it then refuses the file."""
    result, message = check(tmp_path, "a.toml", "v = 2024-01-02\nn = 1\n", schema)

    assert result == "not checked"
    assert "1 date or time without quotes was not checked ($.v)" in message


@pytest.mark.parametrize(
    ("items", "limits", "expected"),
    [
        (f'["{DATE}", {DATE}]', {"maxContains": 1}, "not checked"),
        (f'["{DATE}", "2024-01-03", {DATE}]', {"maxContains": 1}, "invalid"),
        (f'["{DATE}", {DATE}]', {"maxContains": 2}, "valid"),
        (f'["{DATE}", {DATE}]', {"minContains": 2}, "valid"),
        (f"[{DATE}, 1]", {"minContains": 2}, "invalid"),
    ],
)
def test_validate_when_a_toml_date_has_the_format_in_contains_then_only_a_maximum_waits(
    tmp_path: Path, items: str, limits: dict[str, int], expected: str
) -> None:
    """The format asks for a date, so the date counts as a match where that helps."""
    schema = with_key({"contains": DAY} | limits)

    result, _ = check(tmp_path, "a.toml", f"v = {items}\n", schema)

    assert result == expected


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


def test_validate_when_a_tag_decides_an_if_in_a_form_then_does_not_blame_the_other_form(
    tmp_path: Path,
) -> None:
    form = {
        "if": {"properties": {"v": {"const": "x"}}},
        "then": {"properties": {"n": INTEGER}},
        "else": {"properties": {"n": {"type": "boolean"}}},
    }
    schema = {"anyOf": [{**form, "properties": {"n": {}}}, {"type": "null"}]}

    result, message = check(tmp_path, "a.yaml", "v: !Ref x\nn: text\n", schema)

    assert result == "invalid"
    assert "null" not in message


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


@pytest.mark.parametrize(
    ("content", "rules", "note"),
    [
        ("v: !Ref Name", INTEGER, "1 value with a tag was not checked (!Ref)"),
        ("v: !Sub {a: !Ref Name}", TEXT, "1 value with a tag was not checked (!Sub)"),
        ("v: &x !Ref Name\nw: *x", TEXT, "1 value with a tag was not checked (!Ref)"),
        (
            "v: [!Sub a, !Ref b, 'c', !Ref d]",
            {"items": TEXT},
            "3 values with tags were not checked (!Ref, !Sub)",
        ),
        ("v: [!Ref a, 1]", {"uniqueItems": True}, "was not checked (!Ref)"),
        ("v: [!Ref a, 1]", {"contains": TEXT}, "was not checked (!Ref)"),
        ("v: [!Ref a]", {"enum": [["x"], ["y"]]}, "was not checked (!Ref)"),
        ("v: {a: !Ref a}", {"const": {"a": 1}}, "was not checked (!Ref)"),
        ("v: !Ref a", {"not": TEXT}, "was not checked (!Ref)"),
        ("v: !Ref a", {"if": TEXT, "then": False}, "was not checked (!Ref)"),
        ("v: !Ref a", {"if": TEXT, "else": False}, "was not checked (!Ref)"),
        ("v: !Ref a", {"anyOf": [TEXT, INTEGER]}, "was not checked (!Ref)"),
        ("v: !Ref a", {"oneOf": [{}, TEXT]}, "was not checked (!Ref)"),
        ("v: !Ref a", {"$ref": "#/$defs/draft7"}, "was not checked (!Ref)"),
        (
            "v: {a: !Ref 1, b: 1}",
            {
                "if": {"properties": {"a": TEXT}},
                "then": {"properties": {"a": {}}},
                "else": {"properties": {"a": {}, "b": {}}},
                "unevaluatedProperties": False,
            },
            "was not checked (!Ref)",
        ),
    ],
)
def test_validate_when_the_result_depends_on_a_tagged_value_then_says_so(
    tmp_path: Path, content: str, rules: Any, note: str
) -> None:
    schema = with_key(rules) | {"$defs": {"draft7": {"$schema": DRAFT_7} | TEXT}}

    result, message = check(tmp_path, "a.yaml", content, schema)

    assert result == "not checked"
    assert message.startswith("No other problem was found. ")
    assert message.endswith(f"{note}.")


@pytest.mark.parametrize(
    ("content", "rules", "expected", "note"),
    [
        ("v: !!binary aGk=", TEXT, "valid", ""),
        ("v: !!set {a, b}", {"type": "array"}, "invalid", "is not of type 'array'"),
        (
            "v: !!omap\n  - a: 1",
            {"type": "object"},
            "invalid",
            "is not of type 'object'",
        ),
        ("v: {!env NAME: 1}", {"required": ["x"]}, "invalid", "is a required property"),
    ],
)
def test_validate_when_a_tag_stands_for_data_then_checks_it(
    tmp_path: Path, content: str, rules: Any, expected: str, note: str
) -> None:
    """YAML defines !!binary, !!set and !!omap, and a key is the text in the file."""
    schema = with_key(rules)

    result, message = check(tmp_path, "a.yaml", content, schema)

    assert result == expected
    assert note in message


@pytest.mark.parametrize(
    ("content", "rules"),
    [
        ("v: !Ref a", True),
        ("v: !Ref a", {"description": "Anything"}),
        ("v: !Ref a", {"$ref": "#/$defs/any"}),
        ("v: !Ref a", {"anyOf": [TEXT, {}]}),
        ("v: {a: !Ref a}", {"type": "object", "required": ["a"]}),
        ("v: [!Ref a, x]", {"contains": TEXT, "maxItems": 2}),
        ("v: [!Ref a, x]", {"not": INTEGER}),
        ("v: {a: 1, b: !Ref a}", {"if": {"required": ["c"]}, "then": False}),
        ("v: {a: 1, b: !Ref a}", {"properties": {"a": INTEGER}}),
        ("v: {b: !Ref a}", {"properties": {"b": {}}, "unevaluatedProperties": False}),
    ],
)
def test_validate_when_a_tagged_value_can_be_anything_then_is_valid(
    tmp_path: Path, content: str, rules: Any
) -> None:
    schema = with_key(rules) | {"$defs": {"any": {}}}

    assert check(tmp_path, "a.yaml", content, schema) == ("valid", "")


@pytest.mark.parametrize(
    ("content", "rules", "error"),
    [
        ("v: !!str 1", INTEGER, "$.v: '1' is not of type 'integer'"),
        ("v: ! 1", INTEGER, "$.v: '1' is not of type 'integer'"),
        ("v: !!int '1'", TEXT, "$.v: 1 is not of type 'string'"),
        ("v: {a: !Ref a}", {"required": ["b"]}, "$.v: 'b' is a required property"),
        ("v: {a: !Ref a}", TEXT, "$.v: {'a': !Ref ...} is not of type 'string'"),
        (
            "v: {a: !Ref a, b: x}",
            {"properties": {"b": INTEGER}},
            "$.v.b: 'x' is not of type 'integer'",
        ),
        (
            "v: {a: !Ref a, b: x}",
            {"properties": {"b": False}},
            "$.v.b: False schema does not allow 'x'",
        ),
        (
            "v: {a: !Ref a, b: x}",
            {"anyOf": [{"properties": {"a": TEXT, "b": INTEGER}}, TEXT]},
            "$.v.b: closest match of 2 allowed forms: 'x' is not of type 'integer'",
        ),
        ("v: {a: !Ref a}", {"not": {"required": ["a"]}}, "should not be valid under"),
        (
            "v: {a: !Ref a, b: x}",
            {"if": {"required": ["b"]}, "then": {"required": ["c"]}},
            "$.v: 'c' is a required property",
        ),
        ("v: [!Ref a, 1, 1]", {"uniqueItems": True}, "has non-unique elements"),
        (
            "v: [!Ref a, 1, 1]",
            {"contains": INTEGER, "maxContains": 1, "items": INTEGER},
            "1 value with a tag was not checked",
        ),
    ],
)
def test_validate_when_there_is_an_error_whatever_the_tag_means_then_reports_it(
    tmp_path: Path, content: str, rules: Any, error: str
) -> None:
    result, message = check(tmp_path, "a.yaml", f"{content}\nn: x\n", with_key(rules))

    assert result == "invalid"
    assert "$.n: 'x' is not of type 'integer'" in message
    assert error in message


def test_validate_when_the_whole_file_is_a_tagged_value_then_is_not_checked(
    tmp_path: Path,
) -> None:
    result, message = check(tmp_path, "a.yaml", "!include b.yaml\n", {"type": "object"})

    assert result == "not checked"
    assert message == "1 value with a tag was not checked (!include)."


@pytest.mark.parametrize(
    ("documents", "index", "expected", "message"),
    [
        (
            ["v: x", "v: !Ref a", "v: !Sub b"],
            None,
            ["valid", "not checked", "not checked"],
            (
                "Document 1: No other problem was found. 1 value with a tag was not "
                "checked (!Ref); Document 2: No other problem was found. 1 value with "
                "a tag was not checked (!Sub)."
            ),
        ),
        (
            ["v: !Ref a", "v: 1"],
            None,
            ["not checked", "invalid"],
            (
                "Document 1: $.v: 1 is not of type 'string'; Document 0: No other "
                "problem was found. 1 value with a tag was not checked (!Ref)"
            ),
        ),
        (
            ["v: !Ref a", "v: 1"],
            0,
            ["not checked"],
            (
                "Only document 0 was checked. Document 0: No other problem was found. "
                "1 value with a tag was not checked (!Ref)."
            ),
        ),
    ],
)
def test_validate_when_some_documents_hold_tagged_values_then_gives_each_result(
    tmp_path: Path,
    documents: list[str],
    index: int | None,
    expected: list[str],
    message: str,
) -> None:
    file = tmp_path / "a.yaml"
    file.write_text("\n---\n".join(documents), encoding="utf-8")
    schema_file = tmp_path / "rules.json"
    schema_file.write_text(json.dumps(with_key(TEXT)), encoding="utf-8")

    result = data_schema(
        "validate", str(file), schema_path=str(schema_file), document_index=index
    )

    assert [each["schema_check"] for each in result["document_results"]] == expected
    worst = "invalid" if "invalid" in expected else "not checked"
    assert result["schema_check"] == worst
    assert result["schema_message"] == message


def test_validate_when_a_found_schema_leaves_a_tagged_value_open_then_does_not_blame_it(
    tmp_path: Path,
) -> None:
    schema_file = tmp_path / "rules.json"
    schema_file.write_text(json.dumps(with_key(TEXT)), encoding="utf-8")
    file = tmp_path / "a.yaml"
    file.write_text("v: !Ref a\n---\nv: !Ref a\n", encoding="utf-8")

    result = data_schema("validate", str(file), schema_url=schema_file.as_uri())

    assert result["schema_check"] == "not checked"
    assert "could not be used" not in result["schema_message"]


def test_hook_when_a_file_has_tagged_values_then_reports_only_real_errors(
    tmp_path: Path,
) -> None:
    schema = with_key(INTEGER)

    assert report_after_edit(tmp_path, "a.yaml", "v: !Ref a\n", schema) == "{}"
    report = report_after_edit(tmp_path, "b.yaml", "v: !Ref a\nn: x\n", schema)
    assert "$.n: 'x' is not of type 'integer'" in report
    assert "!Ref" not in report


SAMPLES = [None, True, 1, 2, "a", "b", [], [1], ["a"], {}, {"a": 1}, {"b": "a"}]


def random_data(rng: random.Random, depth: int = 0) -> Any:
    """Make data from a few values, so that a rule often meets the value it names."""
    kind = rng.choice("vvll" if depth < 2 else "v") if depth else rng.choice("lm")
    if kind == "v":
        return rng.choice(SAMPLES)
    if kind == "l" and rng.random() < 0.5:
        return [random_data(rng, depth + 1) for _ in range(rng.randint(1, 3))]
    return {key: random_data(rng, depth + 1) for key in rng.sample("abc", 2)}


def random_schema(rng: random.Random, depth: int = 0) -> dict[str, Any]:
    """Make a schema whose rules depend on each other."""

    def inner() -> dict[str, Any]:
        return random_schema(rng, depth + 1)

    simple = {
        "type": lambda: rng.choice(["string", "integer", "array", "object"]),
        "enum": lambda: rng.sample(SAMPLES, 3),
        "const": lambda: rng.choice(SAMPLES),
        "required": lambda: rng.sample("abc", 1),
        "uniqueItems": lambda: True,
        "minItems": lambda: 2,
        "maxProperties": lambda: 1,
    }
    nested = {
        "properties": lambda: {key: inner() for key in rng.sample("abc", 2)},
        "additionalProperties": lambda: rng.choice([False, inner()]),
        "unevaluatedProperties": lambda: False,
        "unevaluatedItems": lambda: rng.choice([False, inner()]),
        "items": inner,
        "contains": inner,
        "not": inner,
        "if": inner,
        "allOf": lambda: [inner()],
        "anyOf": lambda: [inner(), inner()],
        "oneOf": lambda: [inner(), inner()],
    }
    rules = simple if depth > 2 else simple | nested | nested
    schema = {key: rules[key]() for key in rng.sample(sorted(rules), rng.randint(1, 3))}
    if "if" in schema:
        schema |= {"then": inner(), "else": inner()}
    if "contains" in schema:
        schema["maxContains"] = 1
    # A schema with "$schema" makes jsonschema look for the class of its draft
    return schema if rng.random() < 0.8 else {"$schema": DRAFT_7} | schema


def replaced(data: Any, path: list[Any], value: Any) -> Any:
    """Copy data with another value at a path."""
    if not path:
        return value
    copied = data.copy()
    copied[path[0]] = replaced(data[path[0]], path[1:], value)
    return copied


def random_path(rng: random.Random, data: Any) -> list[Any]:
    """Choose a place in data."""
    if not data or not isinstance(data, (dict, list)) or rng.random() < 0.3:
        return []
    key = rng.choice(list(data) if isinstance(data, dict) else range(len(data)))
    return [key, *random_path(rng, data[key])]


def test_check_when_schemas_are_random_then_no_result_is_wrong_for_any_meaning() -> (
    None
):
    """A result must hold for each value that the tag can stand for."""
    rng = random.Random(20261230)
    results: Counter[str] = Counter()
    for _ in range(500):
        schema, data = random_schema(rng), random_data(rng)
        path = random_path(rng, data)
        validator = build_validator({"allOf": [schema]})

        errors, undecided = find_problems(
            validator, replaced(data, path, TaggedValue("!t")), Path("schema.json")
        )

        fits = {
            validator.explainer.is_valid(replaced(data, path, value))
            for value in SAMPLES
        }
        case = f"{schema} on {data} with a tag at {path}"
        if errors:
            assert True not in fits, case
        elif not undecided:
            assert False not in fits, case
        results["wrong" if errors else "open" if undecided else "right"] += 1
    assert min(results["wrong"], results["open"], results["right"]) > 50


@pytest.mark.parametrize(
    "content",
    [
        "a: !In {k: 1, k: 2}",
        "a: !If [c, {k: 1, k: 2}]",
        "a: !Out {x: !In {k: 1, k: 2}}",
        "a: !Out {x: !In {y: [{k: 1, k: 2}]}}",
        "!In {k: 1, k: 2}",
        "a: !In &a {k: 1, k: 2}\nb: *a",
        "a: !Out\n  - d: 2024-01-02\n    f: .inf\n    k: !Ref x\n    k: 0b1",
    ],
)
def test_check_when_a_key_repeats_inside_a_tagged_value_then_the_file_is_broken(
    tmp_path: Path, content: str
) -> None:
    report = report_after_edit(tmp_path, "a.yaml", content, with_key(TEXT))

    assert "duplicate key 'k'" in report
    file = str(tmp_path / "a.yaml")
    schema_file = str(tmp_path / "rules.schema.json")
    result: dict[str, Any] = data_schema("validate", file, schema_path=schema_file)
    assert result["parses"] is False


def test_validate_when_a_tagged_value_holds_other_tags_and_dates_then_skips_it(
    tmp_path: Path,
) -> None:
    content = "a: !Out {x: !In {d: 2024-01-02, f: .inf}, y: [!Ref n, !!set {z}]}\nn: 1"

    result, message = check(tmp_path, "a.yaml", content, {"properties": {"a": TEXT}})

    assert result == "not checked"
    assert "1 value with a tag was not checked (!Out)" in message


def test_validate_when_comments_hold_a_bang_then_still_skips_the_tagged_values(
    tmp_path: Path,
) -> None:
    content = (
        "# a comment about !Ref\n"
        "v: !Ref a # and !Sub here\n"
        "  # one more about !env\n"
        "w: 'text with # and !Ref inside'\n"
    )

    result, message = check(tmp_path, "a.yaml", content, with_key(TEXT))

    assert result == "not checked"
    assert "1 value with a tag was not checked (!Ref)" in message


def test_validate_when_a_key_next_to_a_tagged_value_fits_no_part_then_reports_it(
    tmp_path: Path,
) -> None:
    schema = with_key({
        "allOf": [{"properties": {"a": TEXT}}],
        "unevaluatedProperties": False,
    })

    result, message = check(tmp_path, "a.yaml", "v: {a: !Ref a, x: 1}\n", schema)

    assert result == "invalid"
    assert "'x' was unexpected" in message
    assert "1 value with a tag was not checked (!Ref)" in message
