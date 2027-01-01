"""Tests for how the check after an edit explains what breaks a schema."""

from __future__ import annotations

import json
from typing import TYPE_CHECKING, Any

import httpx
import pytest
from referencing import Resource
from referencing.jsonschema import DRAFT202012

from mcp_json_yaml_toml.runtime import schema_manager
from mcp_json_yaml_toml.tests.hook_engine import judge

if TYPE_CHECKING:
    from pathlib import Path

    from pytest_mock import MockerFixture


def explain(tmp_path: Path, content: Any, schema: Any) -> str:
    """Say what breaks a schema in JSON data."""
    source = tmp_path / "source.json"
    source.write_text(json.dumps(content), encoding="utf-8")
    return judge(source, schema)[1]


@pytest.mark.integration
def test_validate_when_a_long_list_has_errors_then_reports_them_in_its_order(
    tmp_path: Path,
) -> None:
    """Item 2 comes before item 10, so a cut list keeps the first errors of the file."""
    items: list[Any] = ["ok"] * 12
    items[2], items[10] = 2, 10

    message = explain(
        tmp_path, {"v": items}, {"properties": {"v": {"items": {"type": "string"}}}}
    )

    assert message == (
        "$.v[2]: 2 is not of type 'string'; $.v[10]: 10 is not of type 'string'"
    )


@pytest.mark.integration
@pytest.mark.parametrize(
    "dialect",
    [
        None,
        "https://json-schema.org/draft/2020-12/schema",
        "https://json-schema.org/draft/2019-09/schema",
        "http://json-schema.org/draft-07/schema#",
        "http://json-schema.org/draft-06/schema#",
        "http://json-schema.org/draft-04/schema#",
        "http://json-schema.org/draft-03/schema#",
    ],
)
def test_validate_when_prices_are_multiples_of_a_cent_then_none_is_blamed(
    tmp_path: Path, dialect: str | None
) -> None:
    rule = "divisibleBy" if dialect and "draft-03" in dialect else "multipleOf"
    schema: dict[str, Any] = {"items": {rule: 0.01}}
    if dialect:
        schema["$schema"] = dialect
    prices = [cents / 100 for cents in range(1, 10_001)]

    assert not explain(tmp_path, prices, schema)
    wrong = explain(tmp_path, [19.99, 19.995], schema)
    assert wrong == "$[1]: 19.995 is not a multiple of 0.01"


@pytest.mark.integration
@pytest.mark.parametrize(
    ("number", "step", "result"),
    [
        ("0.00751", "0.0001", "invalid"),
        ("3e-7", "1e-7", "valid"),
        ("3.5e-7", "1e-7", "invalid"),
        ("-19.99", "0.01", "valid"),
        ("4.0", "2", "valid"),
        ("4.5", "2", "invalid"),
        ("0", "0.01", "valid"),
        ("1e308", "0.5", "valid"),
        ("1e308", "0.123456789", "valid"),
        ("1e308", "1e-308", "valid"),
        # No float holds the nearest multiple
        ("1.7976931348623157e308", "1e308", "invalid"),
        # Next to it is a multiple that a division of floats takes it for
        ("90071992547409930", "20", "invalid"),
        ("90071992547409920", "7", "invalid"),
        ("90071992547409930", "0.1", "valid"),
        # The file says more digits than a float keeps
        ("1999999999999999.75", "0.25", "valid"),
        ("1999999999999999.75", "1", "invalid"),
        ("98332048054025.91", "0.19", "valid"),
        ("808387432082368.05", "0.15", "valid"),
        ("6273650568532419.9", "0.3", "valid"),
        ("0.30000000000000004", "0.1", "invalid"),
        ("true", "2", "valid"),
        ('"19.995"', "0.01", "valid"),
    ],
)
def test_validate_when_a_number_must_be_a_multiple_then_reads_it_as_written(
    tmp_path: Path, number: str, step: str, result: str
) -> None:
    source = tmp_path / "source.json"
    source.write_text(number, encoding="utf-8")

    assert judge(source, {"multipleOf": json.loads(step)})[0] == result


@pytest.mark.integration
def test_validate_when_a_linked_schema_names_its_dialect_then_prices_are_exact_too(
    tmp_path: Path, mocker: MockerFixture
) -> None:
    linked = {"$schema": "http://json-schema.org/draft-07/schema#", "multipleOf": 0.01}
    mocker.patch.object(schema_manager, "cache_dir", tmp_path / "schema-cache")
    mocker.patch(
        "httpx.HTTPTransport.handle_request",
        return_value=httpx.Response(200, json=linked),
    )

    message = explain(
        tmp_path, [19.99, 19.995], {"items": {"$ref": "https://a.example/price.json"}}
    )

    assert message == "$[1]: 19.995 is not a multiple of 0.01"


@pytest.mark.integration
def test_validate_when_a_nested_value_fits_no_option_then_names_that_value(
    tmp_path: Path,
) -> None:
    lint = {"type": "object", "properties": {"fix": {"type": "boolean"}}}
    schema = {"properties": {"lint": {"anyOf": [lint, {"type": "null"}]}}}
    content = {"lint": {"fix": "yes", "select": ["rule"] * 1000}}

    message = explain(tmp_path, content, schema)

    assert (
        "$.lint.fix: closest match of 2 allowed forms: 'yes' is not of type 'boolean'"
        in message
    )
    assert "rule" not in message


SHAPES = {
    "items": {
        "anyOf": [
            {"properties": {"kind": {"const": "circle"}, "size": {"type": "integer"}}},
            {"properties": {"kind": {"const": "square"}, "size": {"type": "integer"}}},
        ]
    }
}


@pytest.mark.integration
def test_validate_when_every_form_refuses_a_value_then_names_it_once(
    tmp_path: Path,
) -> None:
    message = explain(tmp_path, [{"size": "big"}], SHAPES)

    assert message == f"$[0].size: {CLOSEST}'big' is not of type 'integer'"


@pytest.mark.integration
def test_validate_when_a_constant_tells_which_option_is_meant_then_names_its_error(
    tmp_path: Path,
) -> None:
    content = [{"kind": "circle", "size": "big"}]

    message = explain(tmp_path, content, SHAPES)

    assert message == f"$[0].size: {CLOSEST}'big' is not of type 'integer'"


@pytest.mark.integration
@pytest.mark.parametrize("command_first", [True, False])
def test_validate_when_a_misspelled_constant_fits_a_loose_option_then_names_it(
    tmp_path: Path, command_first: bool
) -> None:
    options = [
        {
            "properties": {"type": {"const": "command"}, "command": {}},
            "required": ["command"],
        },
        {
            "properties": {"type": {"type": "string"}, "handler": {}},
            "required": ["handler"],
        },
    ]
    schema = {"anyOf": options if command_first else options[::-1]}

    message = explain(tmp_path, {"type": "comand", "command": "x"}, schema)

    assert message == (
        "$.type: closest match of 2 allowed forms: 'command' was expected"
    )


@pytest.mark.integration
def test_validate_when_the_options_are_links_then_follows_them_to_the_constant(
    tmp_path: Path,
) -> None:
    circle, square = SHAPES["items"]["anyOf"]
    schema = {
        "$defs": {
            "circle": circle,
            "square": {"$ref": "#/$defs/a~1b%20c"},
            "a/b c": square,
        },
        "items": {"anyOf": [{"$ref": "#/$defs/circle"}, {"$ref": "#/$defs/square"}]},
    }

    message = explain(tmp_path, [{"kind": "square", "size": "big"}], schema)

    assert message == f"$[0].size: {CLOSEST}'big' is not of type 'integer'"


def needs(*keys: str, **rules: Any) -> dict[str, Any]:
    return {"type": "object", "properties": rules, "required": list(keys)}


TEXT = {"type": "string"}


NOTHING = {"type": "null"}


INFO = {"const": "info"}


PART = {"allOf": [needs("b", a={})]}


CLOSEST = "closest match of 2 allowed forms: "


@pytest.mark.integration
@pytest.mark.parametrize("reverse", [False, True], ids=["in order", "reversed"])
@pytest.mark.parametrize(
    ("forms", "value", "problem"),
    [
        pytest.param(
            [needs("a", a=TEXT), needs("b", b={"type": "integer"})],
            {"a": 1},
            f"$.v.a: {CLOSEST}1 is not of type 'string'",
            id="more known keys",
        ),
        pytest.param(
            [
                needs("user", mode={"enum": ["ssh", "scp"]}, host=TEXT),
                needs(mode=TEXT, host={"type": "integer"}),
            ],
            {"mode": "ssh", "host": "h"},
            f"$.v: {CLOSEST}'user' is a required property",
            id="a listed value",
        ),
        pytest.param(
            [
                needs("user", at=needs("host", host=TEXT)),
                needs("token", at=needs("path", path=TEXT, host=TEXT)),
            ],
            {"at": {"host": "h"}},
            f"$.v: {CLOSEST}'user' is a required property",
            id="a value inside that fits",
        ),
        pytest.param(
            [
                {"$ref": "#/$defs/job"},
                needs("uses", uses=TEXT) | {"additionalProperties": False},
            ],
            {"steps": [{"run": 5}], "name": "n"},
            f"$.v.steps[0].run: {CLOSEST}5 is not of type 'string'",
            id="a link, a list and a pattern",
        ),
        pytest.param(
            [needs("id"), needs("host", "port")],
            {},
            f"$.v: {CLOSEST}'id' is a required property",
            id="fewer things to correct",
        ),
        pytest.param(
            [
                needs("a", x={"anyOf": [needs("p", p=TEXT, q=TEXT), {"type": "null"}]}),
                needs(x={"maxProperties": 1}),
            ],
            {"x": {"p": "1", "q": "2"}},
            f"$.v: {CLOSEST}'a' is a required property",
            id="a union inside that fits",
        ),
        pytest.param(
            [
                needs(x={"anyOf": [needs("p"), needs("q", "r"), needs("s", "t")]}),
                needs("a", "b"),
            ],
            {"x": {}},
            "$.v.x: closest match of 3 allowed forms: 'p' is a required property",
            id="a union inside with more forms",
        ),
        pytest.param(
            [{"anyOf": [needs("a", x=INFO), needs("c", "d")]}, needs("b", x=TEXT)],
            {"x": "info"},
            f"$.v: {CLOSEST}'a' is a required property",
            id="a union inside, by the value that fits there",
        ),
        pytest.param(
            [needs("a", x={"items": needs(q={})}), needs("b", x={})],
            {"x": [{"q": 1}]},
            f"$.v: {CLOSEST}'a' is a required property",
            id="a list that fits",
        ),
        pytest.param(
            [needs("a", x={"patternProperties": {"^q": {}}}), needs("b", x={})],
            {"x": {"q1": 1}},
            f"$.v: {CLOSEST}'a' is a required property",
            id="a key that fits a pattern",
        ),
        pytest.param(
            [
                {"anyOf": [needs("a", x=needs(y=TEXT)), needs("c", "d")]},
                needs("b", x={}),
            ],
            {"x": {"y": 1}},
            f"$.v: {CLOSEST}'b' is a required property",
            id="a union inside, without the value that breaks it",
        ),
        pytest.param(
            [needs("b", a={"oneOf": [INFO, NOTHING]}), needs("c", a=TEXT)],
            {"a": "info"},
            f"$.v: {CLOSEST}'b' is a required property",
            id="a listed value in a union inside",
        ),
        pytest.param(
            [needs("b", a={"enum": [1]}), needs("c", a={"type": "boolean"})],
            {"a": True},
            f"$.v: {CLOSEST}'c' is a required property",
            id="true is not 1",
        ),
        pytest.param(
            [{"$ref": "#/$defs/job/allOf/1", "required": ["a", "b"]}, needs("c")],
            {"name": "n"},
            f"$.v: {CLOSEST}'a' is a required property; "
            f"$.v: {CLOSEST}'b' is a required property",
            id="a link through a list",
        ),
    ],
)
def test_validate_when_forms_disagree_then_names_the_closest_one(
    tmp_path: Path, forms: list[Any], value: Any, problem: str, reverse: bool
) -> None:
    job = {
        "allOf": [
            {"patternProperties": {"^st": {"items": needs("run", run=TEXT)}}},
            {"properties": {"name": TEXT}},
        ]
    }
    schema = {
        "$defs": {"job": job},
        "properties": {"v": {"oneOf": forms[::-1] if reverse else forms}},
    }

    message = explain(tmp_path, {"v": value}, schema)

    assert message == problem


@pytest.mark.integration
@pytest.mark.parametrize(
    ("rule", "value", "problem"),
    [
        pytest.param(
            {"anyOf": [{"anyOf": [{"type": "object"}, {"type": "array"}]}, NOTHING]},
            "a.B",
            ": closest match of 3 allowed forms: 'a.B' is not of type 'object', "
            "or 'a.B' is not of type 'array', or 'a.B' is not of type 'null'",
            id="a list, in a union inside",
        ),
        pytest.param(
            {"anyOf": [{"$ref": "#/$defs/entry"}, {"type": "array"}]},
            {"import": 3},
            ".import: closest match of 3 allowed forms: 3 is not of type 'string', "
            "or 3 is not of type 'object', or 3 is not of type 'array'",
            id="text, in a link to the same schema",
        ),
        pytest.param(
            {"oneOf": [{"const": "off"}, {"oneOf": [{"const": "debug"}, INFO]}]},
            "inf",
            ": closest match of 3 allowed forms: "
            "'off' was expected, or 'debug' was expected, or 'info' was expected",
            id="a constant, in a union inside",
        ),
        pytest.param(
            {"anyOf": [{"type": "string", "enum": ["2021"]}, {"type": "object"}]},
            2021,
            ": closest match of 2 allowed forms: 2021 is not one of ['2021'], "
            "or 2021 is not of type 'object'",
            id="text, in a form that a number breaks twice",
        ),
        pytest.param(
            {"anyOf": [needs("a", b={"anyOf": [TEXT, NOTHING]}), needs("c", b=INFO)]},
            {"b": 1},
            f": {CLOSEST}b: (1 is not of type 'string', "
            "or 1 is not of type 'null') and 'a' is a required property, "
            "or b: 'info' was expected and 'c' is a required property",
            id="one of two, where one has a union inside",
        ),
        pytest.param(
            {"anyOf": [needs("name", kind={"const": kind}) for kind in "ab"]},
            {"kind": "c"},
            f": {CLOSEST}'name' is a required property; "
            f"$.v.kind: {CLOSEST}'a' was expected, or 'b' was expected",
            id="a value inside, beside a key that every form wants",
        ),
        pytest.param(
            {
                "anyOf": [
                    needs(w={"anyOf": [needs(x=needs(**{key: TEXT})) for key in "ab"]}),
                    needs(u=TEXT),
                ]
            },
            {"w": {"x": {"a": 1, "b": 2}}, "u": 3},
            ": closest match of 3 allowed forms: w.x.a: 1 is not of type 'string', "
            "or w.x.b: 2 is not of type 'string', or u: 3 is not of type 'string'",
            id="a key deep in a union inside",
        ),
        pytest.param(
            {"anyOf": [{"pattern": f"^{key * 40}$"} for key in "abcde"]},
            "x",
            ": closest match of 5 allowed forms: "
            f"'x' does not match '^{'a' * 40}$', "
            f"or 'x' does not match '^{'b' * 40}$', "
            f"or 'x' does not match '^{'c' * 40}$', or 2 more",
            id="one of a list that is too long to show",
        ),
    ],
)
def test_validate_when_a_value_fits_no_form_then_leaves_out_no_form_silently(
    tmp_path: Path, rule: dict[str, Any], value: Any, problem: str
) -> None:
    link = {"$ref": "#/$defs/either"}
    either = {"anyOf": [{"$ref": "#/$defs/entry"}, {"type": "array"}]}
    entry = {"anyOf": [TEXT, {"type": "object", "properties": {"import": link}}]}
    schema = {"$defs": {"entry": entry, "either": either}, "properties": {"v": rule}}

    message = explain(tmp_path, {"v": value}, schema)

    assert message == f"$.v{problem}"


@pytest.mark.integration
@pytest.mark.parametrize(
    ("rules", "value", "problem"),
    [
        pytest.param(
            {"additionalProperties": False},
            {"extra": 1, "other": 2},
            f"$: {CLOSEST}Additional properties are not allowed "
            "('extra', 'other' were unexpected)",
            id="unknown keys",
        ),
        pytest.param(
            {
                "allOf": [{"properties": {"name": {}, "port": {"type": "integer"}}}],
                "unevaluatedProperties": False,
            },
            {"name": "x", "port": "bad"},
            f"$.port: {CLOSEST}'bad' is not of type 'integer'",
            id="a value in a part of each form",
        ),
    ],
)
def test_validate_when_close_forms_share_an_error_then_says_it_once_before_the_others(
    tmp_path: Path, rules: dict[str, Any], value: Any, problem: str
) -> None:
    forms = [needs(key, **{key: {}}) | rules for key in ("run", "uses")]

    message = explain(tmp_path, value, {"anyOf": forms})

    assert message == (
        f"{problem}; "
        f"$: {CLOSEST}'run' is a required property, or 'uses' is a required property"
    )


@pytest.mark.integration
def test_validate_when_forms_name_other_keys_then_does_not_contradict_itself(
    tmp_path: Path,
) -> None:
    forms = [{"propertyNames": {"enum": keys}} for keys in (["push"], ["cron"])]

    message = explain(tmp_path, {"push": 1, "cron": 2}, {"anyOf": forms})

    assert message == (
        f"$: {CLOSEST}'cron' is not one of ['push'], or 'push' is not one of ['cron']"
    )


@pytest.mark.integration
def test_validate_when_a_value_and_one_inside_it_are_wrong_then_names_both(
    tmp_path: Path,
) -> None:
    port = {"properties": {"port": {"type": "integer"}}}
    schema = {
        "properties": {"list": {"items": port}},
        "anyOf": [needs("a", "b"), needs("c")],
    }

    message = explain(tmp_path, {"list": [{"port": "x"}]}, schema)

    assert message == (
        f"$: {CLOSEST}'c' is a required property; "
        "$.list[0].port: 'x' is not of type 'integer'"
    )


@pytest.mark.integration
def test_validate_when_forms_are_equally_close_then_shows_some_and_counts_the_rest(
    tmp_path: Path,
) -> None:
    forms = [needs(**{key: TEXT}) for key in "bcdef"]
    value = {key: [key * 400] for key in "bcdef"}
    schema = {"properties": {"v": {"anyOf": forms}}}

    message = explain(tmp_path, {"v": value}, schema)

    assert message == (
        "$.v: closest match of 5 allowed forms: "
        "b: ['bbbbbbbb [...] bbbbbbbb'] is not of type 'string', "
        "or c: ['cccccccc [...] cccccccc'] is not of type 'string', "
        "or d: ['dddddddd [...] dddddddd'] is not of type 'string', "
        "or e: ['eeeeeeee [...] eeeeeeee'] is not of type 'string', or 1 more"
    )


@pytest.mark.integration
@pytest.mark.parametrize(
    "form",
    [
        pytest.param({"$ref": "other.json#/form"}, id="in another file"),
        pytest.param({"$ref": "#/$defs/loose"}, id="with a broken part"),
    ],
)
def test_validate_when_a_form_cannot_be_compared_then_names_what_each_one_wants(
    tmp_path: Path, mocker: MockerFixture, form: dict[str, Any]
) -> None:
    other = needs("b", a={"type": "object"}, b=TEXT)
    mocker.patch(
        "mcp_json_yaml_toml.services.schema_validation.retrieve_linked_schema",
        return_value=Resource.from_contents(
            {"form": other}, default_specification=DRAFT202012
        ),
    )
    schema = {
        "$defs": {
            # jsonschema stops at the first, which fits
            "loose": needs(
                "b", a={"anyOf": [{"type": "object"}, {"$ref": "#/x-parts/broken"}]}
            )
        },
        "x-parts": {"broken": {"patternProperties": [1]}},
        "properties": {"v": {"anyOf": [needs(a=TEXT, d=TEXT), form]}},
    }

    message = explain(tmp_path, {"v": {"a": {"k": 1}, "d": "1"}}, schema)

    assert message == (
        f"$.v: {CLOSEST}a: {{'k': 1}} is not of type 'string', or 'b' is a required property"
    )


@pytest.mark.integration
def test_validate_when_a_skipped_form_is_empty_or_too_deep_then_still_names_the_key(
    tmp_path: Path,
) -> None:
    value: Any = "x"
    for _ in range(100):
        value = {"n": value}
    skipped = {"allOf": [{"anyOf": [{"properties": {"n": {"$ref": "#/$defs/deep"}}}]}]}
    schema = {
        # jsonschema stops at the first, which fits
        "$defs": {"deep": {"anyOf": [{}, {"$ref": "#/x-empty"}, skipped]}},
        "x-empty": {"anyOf": []},
        "properties": {
            "v": {
                "anyOf": [
                    needs("a", v={"$ref": "#/$defs/deep"}),
                    needs("b", "c", v={"$ref": "#/$defs/deep"}),
                ]
            }
        },
    }

    message = explain(tmp_path, {"v": {"v": value}}, schema)

    assert message == f"$.v: {CLOSEST}'a' is a required property"


@pytest.mark.integration
def test_validate_when_a_form_links_to_itself_then_still_names_what_is_missing(
    tmp_path: Path,
) -> None:
    link = {"$ref": "#/$defs/n"}
    schema = {
        "$defs": {"n": {"anyOf": [TEXT, link]}},
        "properties": {"v": {"anyOf": [needs("b", a=link), needs("c", "d", a=link)]}},
    }

    message = explain(tmp_path, {"v": {"a": "x"}}, schema)

    assert message == f"$.v: {CLOSEST}'b' is a required property"


@pytest.mark.integration
def test_validate_when_two_rules_find_the_same_error_then_says_it_once(
    tmp_path: Path,
) -> None:
    ports = {"properties": {"port": {"type": "integer"}}}

    message = explain(tmp_path, {"port": "x"}, {**ports, "allOf": [ports]})

    assert message == "$.port: 'x' is not of type 'integer'"


@pytest.mark.integration
@pytest.mark.parametrize("sure_first", [True, False])
def test_validate_when_a_form_repeats_a_sure_error_then_does_not_call_it_a_guess(
    tmp_path: Path, sure_first: bool
) -> None:
    rules = [("required", ["a"]), ("anyOf", [needs("a"), needs("b", "c")])]
    schema = dict(rules if sure_first else rules[::-1])

    message = explain(tmp_path, {}, schema)

    assert message == "$: 'a' is a required property"


@pytest.mark.integration
def test_validate_when_one_option_has_several_errors_then_names_each(
    tmp_path: Path,
) -> None:
    numbers = {"type": "object", "additionalProperties": {"type": "integer"}}
    schema = {"properties": {"limits": {"oneOf": [{"type": "string"}, numbers]}}}

    message = explain(tmp_path, {"limits": {"cpu": "a", "ram": "b"}}, schema)

    assert f"$.limits.cpu: {CLOSEST}'a' is not of type 'integer'" in message
    assert f"$.limits.ram: {CLOSEST}'b' is not of type 'integer'" in message


@pytest.mark.integration
@pytest.mark.parametrize("optional", [True, False])
@pytest.mark.parametrize(
    ("port", "place", "problem"),
    [
        ("80", "$.app.port", "'80' is not of type 'integer'"),
        (
            80,
            "$.app",
            "Unevaluated properties are not allowed ('extra' was unexpected)",
        ),
    ],
)
def test_validate_when_a_schema_extends_another_then_blames_only_the_mistake(
    tmp_path: Path, port: object, place: str, problem: str, optional: bool
) -> None:
    app: dict[str, Any] = {
        "type": "object",
        "allOf": [
            {"properties": {"image": {"type": "string"}, "port": {"type": "integer"}}}
        ],
        "unevaluatedProperties": False,
    }
    if optional:
        app = {"anyOf": [app, {"type": "null"}]}
    config = {"image": "web", "port": port} | ({"extra": 1} if port == 80 else {})

    message = explain(tmp_path, {"app": config}, {"properties": {"app": app}})

    assert message == f"{place}: {CLOSEST if optional else ''}{problem}"


@pytest.mark.integration
@pytest.mark.parametrize(
    ("rules", "value", "problem"),
    [
        pytest.param(
            {"anyOf": [needs("b", "c", a={}), needs("d", d={})]},
            {"a": 1},
            f"$: {CLOSEST}'b' is a required property; "
            f"$: {CLOSEST}'c' is a required property",
            id="correct ones, after a mistake in a part of the schema",
        ),
        pytest.param(
            {"additionalProperties": TEXT},
            {"env": {"a": 1}, "host": "h"},
            "$.env: {'a': 1} is not of type 'string'",
            id="a correct one, after a mistake in the value of a key without a rule",
        ),
        *(
            pytest.param(
                rules | {"$defs": {"part": {"$dynamicAnchor": "part", **PART}}},
                {"a": 1},
                "$: 'b' is a required property",
                id=f"a correct one, after a mistake in {next(reversed(rules))}",
            )
            for rules in (
                {"if": {}, "then": PART},
                {"if": {"not": {}}, "else": PART},
                {"dependentSchemas": {"a": PART}},
                {"$dynamicRef": "#part"},
            )
        ),
        pytest.param(
            PART
            | {
                "$schema": "https://json-schema.org/draft/2019-09/schema",
                "$recursiveAnchor": True,
                "properties": {
                    "b": {},
                    "c": {"$recursiveRef": "#", "unevaluatedProperties": False},
                },
            },
            {"b": 1, "c": {"a": 1}},
            "$.c: 'b' is a required property",
            id="a correct one, after a mistake in a part behind a recursive link",
        ),
        pytest.param(
            {
                "$defs": {"part": {"$dynamicAnchor": "part", **needs(a=TEXT)}},
                "$dynamicRef": "#part",
            },
            {"a": 1, "extra": 2},
            "$: Unevaluated properties are not allowed ('extra' was unexpected); "
            "$.a: 1 is not of type 'string'",
            id="an unknown one beside a mistake behind a link",
        ),
        pytest.param(
            {"contains": INFO, "unevaluatedItems": False},
            ["inf"],
            "$: ['inf'] does not contain items matching the given schema",
            id="a list without the item that it must contain",
        ),
        pytest.param(
            needs("name", name={}),
            {"nme": 1},
            "$: 'name' is a required property; "
            "$: Unevaluated properties are not allowed ('nme' was unexpected)",
            id="an unknown one beside another mistake",
        ),
    ],
)
def test_validate_when_jsonschema_calls_keys_unexpected_then_names_only_wrong_ones(
    tmp_path: Path, rules: dict[str, Any], value: Any, problem: str
) -> None:
    schema = {**rules, "unevaluatedProperties": False}

    message = explain(tmp_path, value, schema)

    assert message == problem


@pytest.mark.integration
@pytest.mark.parametrize(
    ("rules", "value", "problem"),
    [
        pytest.param(
            {"properties": {"build": False}},
            {"build": "."},
            "$.build: False schema does not allow '.'",
            id="a key",
        ),
        pytest.param(
            {"patternProperties": {"^b": False}},
            {"build": "."},
            "$.build: False schema does not allow '.'",
            id="a key by a pattern",
        ),
        pytest.param(
            {"prefixItems": [{}, False]},
            ["a", "b"],
            "$[1]: False schema does not allow 'b'",
            id="an item",
        ),
        pytest.param(
            {
                "$schema": "http://json-schema.org/draft-07/schema#",
                "properties": {"build": False},
            },
            {"build": "."},
            "$.build: False schema does not allow '.'",
            id="a key, in another draft",
        ),
    ],
)
def test_validate_when_a_schema_forbids_a_part_of_a_value_then_names_its_place(
    tmp_path: Path, rules: dict[str, Any], value: Any, problem: str
) -> None:
    message = explain(tmp_path, value, rules)

    assert message == problem


@pytest.mark.integration
def test_validate_when_the_closest_form_forbids_a_key_then_does_not_blame_another_form(
    tmp_path: Path,
) -> None:
    image = {"properties": {"image": TEXT, "build": False}}
    schema = {"properties": {"v": {"anyOf": [image, needs("command")]}}}

    message = explain(tmp_path, {"v": {"image": "a", "build": "."}}, schema)

    assert message == f"$.v.build: {CLOSEST}False schema does not allow '.'"


@pytest.mark.integration
def test_validate_when_a_condition_says_which_form_is_meant_then_blames_no_other_form(
    tmp_path: Path,
) -> None:
    def kind(name: str, *keys: str) -> dict[str, Any]:
        is_meant = {"properties": {"type": {"const": name}}}
        return {"if": is_meant, "then": {"required": [*keys]}, "else": False}

    schema = {"oneOf": [kind("command", "id"), kind("panel", "id", "label")]}

    message = explain(tmp_path, {"type": "panel"}, schema)

    assert "'label' is a required property" in message
    assert "False schema" not in message


@pytest.mark.integration
def test_validate_when_forms_forbid_the_keys_of_each_other_then_names_the_extra_key(
    tmp_path: Path,
) -> None:
    run = needs("run", run=TEXT, shell=TEXT, uses=False)
    uses = needs("uses", uses=TEXT, run=False, shell=False, env=False)
    step = {"run": "make", "shell": "bash", "env": {}, "uses": "actions/checkout@v6"}

    message = explain(tmp_path, step, {"oneOf": [uses, run]})

    assert message == (
        f"$.uses: {CLOSEST}False schema does not allow 'actions/checkout@v6'"
    )


@pytest.mark.integration
def test_validate_when_a_form_allows_a_key_but_not_what_is_in_it_then_keeps_the_form(
    tmp_path: Path,
) -> None:
    build = {"properties": {"image": TEXT}, "dependentSchemas": {"image": False}}
    schema = {"anyOf": [{"properties": {"build": build}}, needs("command")]}

    message = explain(tmp_path, {"build": {"image": "a"}}, schema)

    assert message == (
        f"$.build: {CLOSEST}False schema does not allow {{'image': 'a'}}"
    )


@pytest.mark.integration
@pytest.mark.parametrize("turn", [1, -1], ids=["in order", "turned"])
def test_validate_when_forms_share_a_part_then_their_order_changes_nothing(
    tmp_path: Path, turn: int
) -> None:
    shared = {"$ref": "#/$defs/shared"}
    ref = {"properties": {"with": {"properties": {"ref": False}}}}
    names = needs("name", name=TEXT, uses=TEXT)
    schema = {
        "$defs": {"shared": {"properties": {"with": {"properties": {"ref": TEXT}}}}},
        "oneOf": [{"allOf": [shared], **ref}, {"allOf": [shared], **names}][::turn],
    }

    message = explain(tmp_path, {"with": {"ref": "a"}}, schema)

    assert message == f"$: {CLOSEST}'name' is a required property"


@pytest.mark.integration
def test_validate_when_an_option_allows_nothing_then_names_the_cause_in_the_other(
    tmp_path: Path,
) -> None:
    schema = {"items": {"anyOf": [False, {"items": {"type": "string"}}]}}

    message = explain(tmp_path, [[42]], schema)

    assert message == "$[0][0]: 42 is not of type 'string'"


@pytest.mark.integration
def test_validate_when_no_option_allows_anything_then_names_the_value(
    tmp_path: Path,
) -> None:
    message = explain(tmp_path, [42], {"items": {"anyOf": [False, False]}})

    assert message == "$[0]: 42 is not valid under any of the given schemas"


@pytest.mark.integration
def test_validate_when_a_value_is_long_then_still_names_the_broken_rule(
    tmp_path: Path,
) -> None:
    options = "|".join(f"option{number}" for number in range(100))
    schema = {"items": {"pattern": f"^({options})$"}}

    message = explain(tmp_path, ["x" * 400], schema)

    assert "does not match '^(option0|" in message
    assert len(message) < 1000


@pytest.mark.integration
def test_validate_when_the_allowed_values_are_many_then_the_message_stays_short(
    tmp_path: Path,
) -> None:
    schema = {"items": {"enum": [f"R{number}" for number in range(5000)]}}

    message = explain(tmp_path, ["R1", "TCH"], schema)

    assert "$[1]: 'TCH' is not one of ['R0', 'R1'" in message
    assert len(message) < 1000
