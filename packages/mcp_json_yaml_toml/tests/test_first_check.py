"""Tests for schema checks where jsonschema and jsonschema-rs would not agree."""

from __future__ import annotations

import json
import re
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Thread
from typing import TYPE_CHECKING, Any

import jsonschema_rs
import pytest

from mcp_json_yaml_toml.backends.base import FormatType
from mcp_json_yaml_toml.formats.base import parse_content
from mcp_json_yaml_toml.server import data_schema
from mcp_json_yaml_toml.services.first_check import metaschema_check
from mcp_json_yaml_toml.services.schema_validation import (
    UnusableSchemaError,
    build_validator,
    find_problems,
)

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator

    from pytest_mock import MockerFixture

DRAFT_3 = "http://json-schema.org/draft-03/schema#"
DRAFT_4 = "http://json-schema.org/draft-04/schema#"
DRAFT_7 = "http://json-schema.org/draft-07/schema#"
DRAFT_2019 = "https://json-schema.org/draft/2019-09/schema"

# The name of draft 7 starts with "http:"
SPELLED_WRONG = "https://json-schema.org/draft-07/schema"

# Python takes "" for no pattern at all, and jsonschema-rs for one that fits each key
EMPTY_PATTERN = {"patternProperties": {"": {}}, "additionalProperties": False}
INNER = {
    "$id": "https://example.com/inner",
    "$ref": "#/$defs/rules",
    "$defs": {"link": {"$ref": "#/$defs/rules"}, "rules": EMPTY_PATTERN},
}
ENDLESS_PAIR = {"x": {"$ref": "#/$defs/y"}, "y": {"$ref": "#/$defs/x"}}


def check(schema: dict[str, Any], data: Any) -> str:
    """Check data and return what is wrong with it, or with the schema."""
    try:
        errors, _ = find_problems(build_validator(schema), data, Path("rules.json"))
    except UnusableSchemaError as e:
        return str(e)
    return "; ".join(error.message for error in errors)


def check_file(tmp_path: Path, name: str, content: str, schema: Any) -> dict[str, Any]:
    """Check a file with the tool."""
    source = tmp_path / name
    source.write_text(content, encoding="utf-8")
    rules = tmp_path / "rules.json"
    rules.write_text(json.dumps(schema), encoding="utf-8")
    result: dict[str, Any] = data_schema(
        "validate", str(source), schema_path=str(rules)
    )
    return result


def nested(levels: int) -> list[Any]:
    """Put a list into a list, and so on."""
    value: list[Any] = []
    for _ in range(levels - 1):
        value = [value]
    return value


@pytest.mark.integration
@pytest.mark.parametrize(
    ("link", "message"),
    [
        ("#/$defs/missing", "Cannot resolve schema reference: '/$defs/missing' does"),
        ("other.json", "Cannot resolve schema reference: Unresolvable: other.json"),
        ("#/$defs/x", "references itself without end"),
        ("https://example.com/own.json#/$defs/x", "references itself without end"),
    ],
    ids=["dead-pointer", "dead-file", "endless", "endless-by-name"],
)
def test_validate_when_a_link_leads_nowhere_then_only_data_that_needs_it_is_unchecked(
    tmp_path: Path, link: str, message: str
) -> None:
    schema = {
        "$id": "https://example.com/own.json",
        "properties": {"a": {"$ref": link}},
        "$defs": ENDLESS_PAIR,
    }

    needs_it = check_file(tmp_path, "app.json", '{"a": 1}', schema)
    does_not = check_file(tmp_path, "app.json", '{"b": 1}', schema)

    assert needs_it["schema_check"] == "not checked"
    assert message in needs_it["schema_message"]
    assert does_not["schema_check"] == "valid"


@pytest.mark.integration
def test_validate_when_a_link_names_a_local_file_then_does_not_read_it(
    tmp_path: Path,
) -> None:
    linked = tmp_path / "linked.json"
    linked.write_text('{"type": "integer"}', encoding="utf-8")

    result = check_file(tmp_path, "app.json", "1", {"$ref": linked.as_uri()})

    assert result["schema_check"] == "not checked"
    assert "Cannot resolve schema reference" in result["schema_message"]


@pytest.mark.integration
@pytest.mark.parametrize(
    ("name", "content"),
    [("app.toml", "day = 2026-01-02\n"), ("app.yaml", "day: 2026-01-02\n")],
    ids=["toml", "yaml"],
)
def test_validate_when_a_value_is_a_date_then_only_a_rule_for_it_matters(
    tmp_path: Path, name: str, content: str
) -> None:
    wants_number = {"properties": {"day": {"type": "number"}}}

    wrong = check_file(tmp_path, name, content, wants_number)
    right = check_file(tmp_path, name, content, {"required": ["day"]})

    assert wrong["schema_check"] == "invalid"
    assert "$.day: " in wrong["schema_message"]
    assert "2026-01-02" in wrong["schema_message"]
    assert right["schema_check"] == "valid"


@pytest.mark.parametrize(
    ("schema", "data", "expected"),
    [
        ({"$schema": "https://example.com/own", "type": "string"}, "a", ""),
        (
            {"$schema": "https://example.com/own", "type": "string"},
            1,
            "1 is not of type 'string'",
        ),
        (
            {"$schema": "", "contains": {}},
            [],
            "[] does not contain items matching the given schema",
        ),
        ({"$schema": DRAFT_3, "type": "string"}, "a", ""),
        (
            {"$schema": DRAFT_3, "properties": {"a": {"required": True}}},
            {},
            "'a' is a required property",
        ),
        ({"prefixItems": [{"type": "string"}]}, [1], "1 is not of type 'string'"),
        (
            {"$schema": SPELLED_WRONG, "prefixItems": [{"type": "string"}]},
            [1],
            "1 is not of type 'string'",
        ),
        (
            {"items": {"$schema": DRAFT_4, "type": "integer"}},
            [1.0],
            "1.0 is not of type 'integer'",
        ),
        ({"$schema": DRAFT_7, "type": "array", "prefixItems": [False]}, [1], ""),
        (
            {"not": {"dependencies": {"a": ["b"]}}},
            {"a": 1},
            "{'a': 1} should not be valid under {'dependencies': {'a': ['b']}}",
        ),
        (
            {
                "$schema": DRAFT_2019,
                "additionalProperties": {"type": "string"},
                "unevaluatedProperties": False,
            },
            {"a": "b"},
            "Unevaluated properties are not allowed ('a' was unexpected)",
        ),
    ],
    ids=[
        "unknown-fits",
        "unknown-is-read-as-the-latest",
        "empty-is-read-as-the-latest",
        "draft-3-fits",
        "draft-3",
        "none-is-the-latest",
        "nearly-draft-7-is-the-latest",
        "another-one-inside",
        "rule-of-a-later-draft",
        "rule-of-an-earlier-draft",
        "unevaluated",
    ],
)
def test_check_when_drafts_differ_then_applies_the_rules_of_the_named_one(
    schema: dict[str, Any], data: Any, expected: str
) -> None:
    assert check(schema, data) == expected


@pytest.mark.parametrize(
    ("schema", "data", "expected"),
    [
        ({"pattern": r"^\d$"}, "\u0663", ""),
        ({"pattern": r"^\D$"}, "\u0663", "'\u0663' does not match '^\\\\D$'"),
        (
            {"not": {"pattern": "a$"}},
            "a\n",
            "'a\\n' should not be valid under {'pattern': 'a$'}",
        ),
        ({"pattern": r"(?<=a)b\Z"}, "ab", ""),
        (
            {"patternProperties": {r"^\w$": False}},
            {"\u00e9": 1},
            "False schema does not allow 1",
        ),
        (
            {"patternProperties": {"a$": False}},
            {"a\n": 1},
            "False schema does not allow 1",
        ),
        (
            {"patternProperties": {r"a\Z": False}},
            {"a": 1},
            "False schema does not allow 1",
        ),
        (EMPTY_PATTERN, {"a": 1}, "'a' does not match any of the regexes: ''"),
        (
            {"patternProperties": {"[^][a]": False}},
            {"b": 1},
            "False schema does not allow 1",
        ),
        (
            {"patternProperties": {"(?i)\u0131": False}},
            {"i": 1},
            "False schema does not allow 1",
        ),
    ],
    ids=[
        "digit",
        "no-digit",
        "line-break",
        "look-behind",
        "key-of-other-letters",
        "key-with-line-break",
        "key-pattern-only-for-python",
        "empty-key-pattern",
        "key-pattern-with-a-bracket",
        "key-pattern-with-a-flag",
    ],
)
def test_check_when_a_pattern_has_two_meanings_then_uses_the_one_of_python(
    schema: dict[str, Any], data: Any, expected: str
) -> None:
    assert check(schema, data) == expected


def test_check_when_the_key_is_empty_then_a_pattern_has_the_meaning_of_this_python() -> (
    None
):
    """Before Python 3.14, "\\B" does not match an empty text."""
    schema = {"patternProperties": {r"\B": {}}, "additionalProperties": False}
    matches = re.search(r"\B", "") is not None

    message = check(schema, {"": 1})

    assert message == (
        "" if matches else r"'' does not match any of the regexes: '\\B'"
    )


@pytest.mark.parametrize(
    ("pattern", "message"),
    [
        ("^*a", "Invalid schema: bad regex: nothing to repeat"),
        ("a{99999999999}", "Schema validation error: the repetition number is too"),
        ("(" * 5000 + "a" + ")" * 5000, "Schema references itself without end"),
    ],
    ids=["nothing-to-repeat", "too-many-times", "too-deep"],
)
def test_check_when_python_cannot_read_a_key_pattern_then_says_so(
    pattern: str, message: str
) -> None:
    """The metaschema of draft 4 does not look at these patterns."""
    schema = {
        "$schema": DRAFT_4,
        "patternProperties": {pattern: {}},
        "additionalProperties": False,
    }

    assert check(schema, {"a": 1}).startswith(message)


@pytest.mark.parametrize(
    ("schema", "data", "expected"),
    [
        (
            {"not": {"multipleOf": 0.01}},
            19.99,
            "19.99 should not be valid under {'multipleOf': 0.01}",
        ),
        (
            {"not": {"multipleOf": 7}},
            1e300,
            "1e+300 should not be valid under {'multipleOf': 7}",
        ),
        ({"type": "integer"}, 1.0, ""),
        ({"$schema": DRAFT_4, "type": "integer"}, 1.0, "1.0 is not of type 'integer'"),
        ({"enum": [1]}, True, "True is not one of [1]"),
        (
            {"maximum": 2**64},
            2**64 + 1,
            "18446744073709551617 is greater than the maximum of 18446744073709551616",
        ),
        ({"const": float(2**64)}, 2**64 + 1, "1.8446744073709552e+19 was expected"),
        ({"maximum": 5}, float("inf"), "inf is greater than the maximum of 5"),
        ({"items": {"maximum": 5}}, [float("nan")], ""),
        ({"uniqueItems": True}, [1, True], ""),
        (
            {"not": {"uniqueItems": True}},
            [[1], [True], [1]],
            "[[1], [True], [1]] should not be valid under {'uniqueItems': True}",
        ),
        ({"uniqueItems": True}, [1, 1.0], "[1, 1.0] has non-unique elements"),
        (
            {"uniqueItems": True},
            [{"a": [1], "b": 2}, {"b": 2.0, "a": [1.0]}],
            "[{'a': [1], 'b': 2}, {'b': 2.0, 'a': [1.0]}] has non-unique elements",
        ),
        ({"uniqueItems": True}, [{"a": 1}, {"a": True}, {"a": [1]}], ""),
        ({"format": "date"}, "tomorrow", ""),
    ],
    ids=[
        "cent",
        "large-multiple",
        "whole-float",
        "whole-float-in-draft-4",
        "true-is-not-one",
        "beyond-64-bits",
        "beyond-64-bits-and-float",
        "infinity",
        "nan",
        "one-and-true",
        "one-and-true-in-lists",
        "one-and-one-point-zero",
        "equal-objects",
        "nearly-equal-objects",
        "format",
    ],
)
def test_check_when_values_are_nearly_equal_then_the_result_is_that_of_jsonschema(
    schema: dict[str, Any], data: Any, expected: str
) -> None:
    assert check(schema, data) == expected


@pytest.mark.parametrize(
    ("schema", "expected"),
    [
        ({"type": "strin"}, "'strin' is not valid under any of the given schemas"),
        ({"pattern": r"\p{L}"}, r"'\\p{L}' is not a 'regex'"),
    ],
    ids=["type", "pattern"],
)
def test_build_validator_when_the_schema_is_invalid_then_says_why(
    schema: dict[str, Any], expected: str
) -> None:
    with pytest.raises(Exception, match="is not") as caught:
        build_validator(schema)

    assert getattr(caught.value, "message", "") == expected


@pytest.mark.parametrize(
    "schema",
    [
        {"$schema": DRAFT_7, "items": True, "additionalItems": {"type": "string"}},
        {"$ref": "#/examples/0", "examples": [{"items": []}]},
    ],
    ids=["additional-items", "link-to-no-schema"],
)
def test_check_when_jsonschema_stops_with_an_error_then_data_is_not_called_valid(
    schema: dict[str, Any],
) -> None:
    assert check(schema, ["a"]).startswith("Schema validation error: ")


@pytest.mark.parametrize(
    "part",
    [INNER, {"$ref": "#/$defs/inner/$defs/link"}],
    ids=["schema-with-an-id", "link-into-a-schema-with-an-id"],
)
def test_check_when_a_schema_inside_has_an_id_then_its_links_start_there(
    part: dict[str, Any],
) -> None:
    schema = {"properties": {"a": part}, "$defs": {"inner": INNER, "rules": {}}}

    message = check(schema, {"a": {"b": 1}})

    assert message == "'b' does not match any of the regexes: ''"


def test_build_validator_when_an_unused_part_has_a_link_then_does_not_download_it() -> (
    None
):
    requests = []

    class Recorder(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            requests.append(self.path)
            self.send_error(404)

    with ThreadingHTTPServer(("127.0.0.1", 0), Recorder) as server:
        Thread(target=server.serve_forever, daemon=True).start()
        link = f"http://127.0.0.1:{server.server_port}/linked.json"
        schema = {"type": "string", "$defs": {"unused": {"$ref": link}}}

        assert not check(schema, "a")

        server.shutdown()
    assert requests == []


@pytest.mark.parametrize("levels", [10, 24, 25, 200])
def test_check_when_data_is_nested_then_every_level_is_checked(levels: int) -> None:
    schema = {"items": {"$ref": "#"}, "type": "array", "maxItems": 1}
    data = nested(levels)
    assert not check(schema, data)

    innermost = data
    while innermost:
        innermost = innermost[0]
    innermost.append(1)

    assert check(schema, data) == "1 is not of type 'array'"


@pytest.mark.parametrize(
    ("steps", "levels"), [(30, 20), (7, 100)], ids=["schema", "data"]
)
def test_check_when_jsonschema_would_go_too_deep_then_says_so(
    steps: int, levels: int
) -> None:
    links = {str(step): {"$ref": f"#/$defs/{step + 1}"} for step in range(steps)}
    schema = {
        "$ref": "#/$defs/0",
        "$defs": {**links, str(steps): {"items": {"$ref": "#/$defs/0"}}},
    }

    message = check(schema, nested(levels))

    assert "references itself without end" in message


def test_check_when_data_is_nested_very_deeply_then_the_process_lives() -> None:
    """For such data, jsonschema-rs alone ends the process."""
    message = check({"items": {"$ref": "#"}}, nested(30_000))

    assert "references itself without end" in message


def called_from(depth: int, act: Callable[[], str]) -> str:
    """Call a function with more functions waiting for it."""
    return act() if depth == 0 else called_from(depth - 1, act)


def test_check_when_a_schema_is_endless_then_says_so_from_each_depth() -> None:
    """On Python 3.11, some depths reach the limit inside code that is not Python."""
    schema = {
        "$ref": "#/$defs/x~1y",
        "$defs": {"a": {"if": {"$ref": "#/$defs/%61"}}, "x/y": {"$ref": "#/$defs/%61"}},
    }

    messages = {called_from(depth, lambda: check(schema, 1)) for depth in range(20)}

    assert messages == {"Schema references itself without end: rules.json"}


class PanicException(BaseException):
    """Stands for what a bug in Rust raises. It cannot be imported."""


@pytest.fixture
def no_saved_checks() -> Iterator[None]:
    """Let a test replace jsonschema-rs without an effect on other tests."""
    metaschema_check.cache_clear()
    yield
    metaschema_check.cache_clear()


@pytest.mark.usefixtures("no_saved_checks")
@pytest.mark.parametrize("error", [PanicException, ValueError])
def test_check_when_the_first_check_breaks_then_jsonschema_still_answers(
    mocker: MockerFixture, error: type[BaseException]
) -> None:
    mocker.patch.object(jsonschema_rs, "validator_for", side_effect=error)

    assert not check({"type": "string"}, "a")
    assert check({"type": "string"}, 1) == "1 is not of type 'string'"


def test_check_when_a_rule_breaks_in_the_first_check_then_jsonschema_answers(
    mocker: MockerFixture,
) -> None:
    schema = {"not": {"pattern": "a"}}
    validator = build_validator(schema)
    mocker.patch("re.search", side_effect=[MemoryError, True])

    errors, _ = find_problems(validator, "a", Path("rules.json"))

    assert [error.message for error in errors] == [
        "'a' should not be valid under {'pattern': 'a'}"
    ]


def test_check_when_the_user_stops_the_server_in_a_rule_then_it_stops(
    mocker: MockerFixture,
) -> None:
    validator = build_validator({"not": {"pattern": "a"}})
    mocker.patch("re.search", side_effect=KeyboardInterrupt)

    with pytest.raises(KeyboardInterrupt):
        find_problems(validator, "a", Path("rules.json"))


@pytest.mark.usefixtures("no_saved_checks")
def test_check_when_the_user_stops_the_server_then_it_stops(
    mocker: MockerFixture,
) -> None:
    mocker.patch.object(jsonschema_rs, "validator_for", side_effect=KeyboardInterrupt)

    with pytest.raises(KeyboardInterrupt):
        check({"type": "string"}, "a")


@pytest.mark.parametrize("dialect", [DRAFT_4, DRAFT_7, DRAFT_2019, None])
def test_validator_when_schema_and_data_are_ordinary_then_the_first_check_is_enough(
    dialect: str | None,
) -> None:
    schema = {
        **({"$schema": dialect} if dialect else {}),
        "$id" if dialect != DRAFT_4 else "id": "https://example.com/rules.json",
        "type": "object",
        "required": ["name"],
        "additionalProperties": False,
        "patternProperties": {"^x-[a-z]+$": True if dialect != DRAFT_4 else {}},
        "properties": {
            "name": {"type": "string", "pattern": "^[a-z]+$", "format": "hostname"},
            "price": {"multipleOf": 0.01, "minimum": 0},
            "parts": {"items": {"$ref": "#/definitions/part"}, "uniqueItems": True},
        },
        "definitions": {"part": {"anyOf": [{"$ref": "#"}, {"type": "null"}]}},
    }
    data = {
        "name": "a",
        "price": 19.99,
        "parts": [None, {"name": "b", "parts": []}],
        "x-note": [2**70, 1.5, True],
    }
    validator = build_validator(schema)

    assert validator.surely_fits(data)
    assert not validator.surely_fits({**data, "name": "B"})


def test_first_check_when_toml_has_a_float_then_can_say_that_it_fits() -> None:
    data, _ = parse_content("price = 1.50\n", FormatType.TOML)
    schema = {"properties": {"price": {"type": "number"}}}

    assert build_validator(schema).surely_fits(data)
