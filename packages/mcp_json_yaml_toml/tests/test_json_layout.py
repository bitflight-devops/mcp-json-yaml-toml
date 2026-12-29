"""Tests that edits to JSON files leave the layout and the comments alone."""

from __future__ import annotations

import json
import random
import re
from typing import TYPE_CHECKING, Any

import pytest
from fastmcp.exceptions import ToolError

from mcp_json_yaml_toml.backends.base import FormatType
from mcp_json_yaml_toml.json_text import delete_json_value, set_json_value
from mcp_json_yaml_toml.key_paths import KeyPath
from mcp_json_yaml_toml.tools.data import data
from mcp_json_yaml_toml.tools.query import data_query

if TYPE_CHECKING:
    from pathlib import Path

SETTINGS = """{
    // Header
    "a": 1, // one
    "b": [1, 2, 3],
    "c": {
        "x": 1.50 // last
    }, /* about c */
    "url": "https://a.example/*, }",
    "e": {},
}
"""


@pytest.mark.integration
@pytest.mark.parametrize(
    ("operation", "key_path", "value", "old", "new"),
    [
        ("set", "a", "2", '"a": 1,', '"a": 2,'),
        ("set", "b[3]", "4", "2, 3]", "2, 3, 4]"),
        ("set", "b", "[4, 5]", "[1, 2, 3]", "[4, 5]"),
        ("delete", "b[1]", None, "[1, 2, 3]", "[1, 3]"),
        ("delete", "b", None, '    "b": [1, 2, 3],\n', ""),
        ("delete", "e", None, '    "e": {},\n', ""),
        ("set", "e.k", "1", "{}", '{\n        "k": 1\n    }'),
        ("set", "c.y", "1", "1.50 // last", '1.50, // last\n        "y": 1'),
        ("set", "new", "[]", '"e": {},', '"e": {},\n    "new": [],'),
        ("set", "c.x", "[5]", "1.50", "[\n            5\n        ]"),
        ("set", "a", "0.00005", '"a": 1,', '"a": 0.00005,'),
        ("set", "url", '"//"', "https://a.example/*, }", "//"),
    ],
)
@pytest.mark.parametrize("newline", ["\n", "\r\n"])
def test_edit_when_json_has_comments_then_changes_only_that_text(
    tmp_path: Path,
    operation: Any,
    key_path: str,
    value: str | None,
    old: str,
    new: str,
    newline: str,
) -> None:
    path = tmp_path / "settings.jsonc"
    path.write_text(SETTINGS, encoding="utf-8", newline=newline)

    data(str(path), operation, key_path=key_path, value=value)

    expected = SETTINGS.replace(old, new).replace("\n", newline)
    assert path.read_bytes().decode() == expected


@pytest.mark.integration
@pytest.mark.parametrize(
    ("before", "after"),
    [
        ('{"a":1,"b":[1,2]}', '{"a":2,"b":[1,2]}'),
        ('{"a": 1, "b": [1, 2]}', '{"a": 2, "b": [1, 2]}'),
        ('{\n\t"a": 1,\n\t"b": [\n\t\t1]\n}', '{\n\t"a": 2,\n\t"b": [\n\t\t1]\n}'),
        ('{"a": 1, "n": 12345678901234567890.10}', None),
        ('{"a": 1, "n": 1e5, "u": "\\u00e9"}\n\n', None),
        ('\ufeff{"a": 1}', None),
        ('{"b": {"a": 0}, "a": 0, "a": 1}', None),
        ('{"a": 1, "n": 123456789012345678901, "u": "\\ud83d"}', None),
        ('{"a": 1.0}', '{"a": 2}'),
        ('{"a": null}', '{"a": 2}'),
        ("", '{\n  "a": 2\n}\n'),
        ("// Mine\n", '// Mine\n{\n  "a": 2\n}\n'),
        ("{}", '{"a":2}'),
        ("null", '{"a":2}'),
        ('{"a": 1}\n{"b": 1}\n', '{"a": 2}\n{"b": 1, "a": 2}\n'),
        ('{\n  "b": 1\n  , "c": 2\n}', '{\n  "b": 1\n  , "c": 2,\n  "a": 2\n}'),
        ('{\n  "b": 1 /* b\n  b */\n}', '{\n  "b": 1, /* b\n  b */\n  "a": 2\n}'),
        ('// one\r{"a": 1}\r', None),
        ("{\n  // Nothing yet\n}\n", '{\n  // Nothing yet\n  "a": 2\n}\n'),
    ],
)
def test_edit_when_json_has_any_layout_then_keeps_it(
    tmp_path: Path, before: str, after: str | None
) -> None:
    path = tmp_path / "a.json"
    path.write_text(before, encoding="utf-8")

    data(str(path), "set", key_path="a", value="2")

    text = path.read_bytes().decode()
    assert text == (after or before.replace('"a": 1', '"a": 2'))


@pytest.mark.integration
def test_edit_when_json_with_comments_breaks_its_schema_then_is_refused(
    tmp_path: Path,
) -> None:
    schema = tmp_path / "s.json"
    schema.write_text('{"properties": {"a": {"type": "integer"}}}', "utf-8")
    path = tmp_path / "a.json"
    text = f'{{"$schema": "{schema.as_uri()}", // why\n"a": 1}}'
    path.write_text(text, "utf-8")

    with pytest.raises(ToolError, match="is not of type 'integer'"):
        data(str(path), "set", key_path="a", value='"text"')

    assert path.read_text("utf-8") == text


@pytest.mark.integration
def test_query_when_json_has_comments_then_answers(tmp_path: Path) -> None:
    path = tmp_path / "a.json"
    path.write_text(SETTINGS, "utf-8")

    assert data_query(str(path), ".b | length").result == 3
    assert data(str(path), "get", key_path="b[2]").model_dump()["result"] == 3
    assert data_query(str(path), ".", output_format=FormatType.YAML).result


def test_query_when_json_is_broken_then_says_so(tmp_path: Path) -> None:
    path = tmp_path / "a.json"
    path.write_text('{"a": // why\n}', "utf-8")

    with pytest.raises(ToolError, match="Query failed"):
        data_query(str(path), ".a")


@pytest.mark.integration
@pytest.mark.parametrize(
    ("before", "after"),
    [
        ('{\n  "b": 1\n  , "a": 2\n}', '{\n  "b": 1\n}'),
        ('{\n  "b": 1, // b\n  // a\n  "a": 2 // a\n}', '{\n  "b": 1 // b\n  // a\n}'),
        ('{\n  "b": 1, // b\n  "a": 2}', '{\n  "b": 1 // b\n}'),
        ('{"b": 1, "a": 2, }', '{"b": 1, }'),
        ('{"a": 0, "b": 1, "a": 2}', '{"b": 1}'),
        ('{\n  "a": 1, // a\n\n  // b\n  "b": 1\n}', '{\n  // b\n  "b": 1\n}'),
        ('{\n  "a": 1\n}', "{}"),
        ('{"b": 1}\n{"a": 1, "c": 2}', '{"b": 1}\n{"c": 2}'),
        (
            '{\n  "b": 1\n  // a\n  , "a": 2\n  // c\n  , "c": 3\n}',
            '{\n  "b": 1\n  // a\n  // c\n  , "c": 3\n}',
        ),
        ('{\n  "a": 1\n  // b\n  , "b": 2\n}', '{\n  // b\n  "b": 2\n}'),
        ('{\n  "b": 1,\n  "a": 2\n  // end\n  ,\n}', '{\n  "b": 1,\n  // end\n  \n}'),
        ('{\n  "b": 1, "a": 2,\n  "c": 3\n}', '{\n  "b": 1,\n  "c": 3\n}'),
    ],
)
def test_delete_when_json_has_any_layout_then_keeps_the_rest(
    tmp_path: Path, before: str, after: str
) -> None:
    path = tmp_path / "a.json"
    path.write_text(before, encoding="utf-8")

    data(str(path), "delete", key_path="a")

    assert path.read_text("utf-8") == after


@pytest.mark.integration
def test_set_when_parent_key_is_repeated_then_changes_the_last(tmp_path: Path) -> None:
    path = tmp_path / "a.json"
    path.write_text('{"p": {"a": 0}, "p": {"a": 1}}', encoding="utf-8")

    data(str(path), "set", key_path="p.a", value="2")

    assert path.read_text("utf-8") == '{"p": {"a": 0}, "p": {"a": 2}}'


@pytest.mark.integration
@pytest.mark.parametrize("text", ['{"a": 1,,}', "{,}", '/* a\n{\n  "a": 1\n}\n'])
def test_set_when_text_is_not_json_then_keeps_the_file(
    tmp_path: Path, text: str
) -> None:
    path = tmp_path / "a.json"
    path.write_text(text, encoding="utf-8")

    with pytest.raises(ToolError, match="Set operation failed"):
        data(str(path), "set", key_path="a", value="2")

    assert path.read_text("utf-8") == text


@pytest.mark.integration
def test_set_when_a_comment_is_before_the_first_key_then_does_not_indent_by_it(
    tmp_path: Path,
) -> None:
    path = tmp_path / "a.json"
    path.write_text('{\n  /* a */ "a": 1,\n  "b": {}\n}', encoding="utf-8")

    data(str(path), "set", key_path="b.c", value="1")

    assert '"b": {\n    "c": 1\n  }' in path.read_text("utf-8")


LINE_COMMENTS = [" // k, ]", "\n// }", " /* a\n b */", " /* z */ // {"]
COMMENTS = [*LINE_COMMENTS, " /*,*/"]


def random_data(rng: random.Random, depth: int) -> Any:
    kind = rng.random() if depth else 1
    if kind < 0.4:
        keys = rng.sample(["a", "b", "//", "é", "*", ""], rng.randint(0, 4))
        return {key: random_data(rng, depth - 1) for key in keys}
    if kind < 0.7:
        return [random_data(rng, depth - 1) for _ in range(rng.randint(0, 3))]
    return rng.choice([
        1,
        1.0,
        True,
        None,
        0.00001,
        2**70,
        "// no",
        '"q"',
        "é",
        'a\\"/*',
    ])


def random_text(rng: random.Random, value: Any) -> str:
    """Write data with comments and line breaks in any place that JSON allows."""
    indent = rng.choice(["", "  ", "\t"])
    commented = rng.random() < 0.6
    comma_first = rng.random() < 0.3

    def comment() -> str:
        if not commented or rng.random() < 0.7:
            return ""
        text = rng.choice(COMMENTS)
        return text + "\n" if text in LINE_COMMENTS else text

    def write(value: Any, depth: int) -> str:
        if not isinstance(value, dict | list):
            return json.dumps(value)
        new_line = "\n" + indent * depth if indent and rng.random() < 0.8 else ""
        inner = new_line and new_line + indent
        members = (
            [f"{json.dumps(k)}: {write(v, depth + 1)}" for k, v in value.items()]
            if isinstance(value, dict)
            else [write(item, depth + 1) for item in value]
        )
        text = comment()
        for index, member in enumerate(members):
            if index:
                text += f"{inner}, " if comma_first else f",{comment()}{inner}"
            text += f"{comment() if index else inner}{member}{comment()}"
        text += "," + comment() if members and commented and rng.random() < 0.3 else ""
        return f"{'[{'[isinstance(value, dict)]}{text}{new_line}{']}'[isinstance(value, dict)]}"

    return comment() + write(value, 0) + comment()


def read_without_module(text: str) -> Any:
    """Read text of ``random_text``, whose strings hold none of its comments."""
    for comment in sorted(COMMENTS, key=len, reverse=True):
        text = text.replace(comment.strip(), "")
    return json.loads(re.sub(r",\s*([}\]])", r"\1", text))


def random_place(rng: random.Random, value: Any) -> tuple[list[Any], Any]:
    """Choose a container in data. Returns the path to it, and the container."""
    path: list[Any] = []
    while True:
        items = value.items() if isinstance(value, dict) else enumerate(value)
        inner = [(k, v) for k, v in items if isinstance(v, dict | list)]
        if not inner or rng.random() < 0.3:
            return path, value
        key, value = rng.choice(inner)
        path.append(key)


def test_edit_when_data_and_layout_are_random_then_holds_the_new_data() -> None:
    for seed in range(3000):
        rng = random.Random(seed)
        value = [random_data(rng, 4)]
        text = random_text(rng, value)
        assert read_without_module(text) == value
        path, container = random_place(rng, value)
        keys = list(container) if isinstance(container, dict) else range(len(container))
        if keys and rng.random() < 0.5:
            key = rng.choice(keys)
            del container[key]
            changed = delete_json_value(text, KeyPath("", (*path, key)))
        else:
            new = random_data(rng, 2)
            if isinstance(container, dict):
                key = rng.choice([*keys, "new"])
                container[key] = new
            else:
                key = rng.randint(0, len(container))
                container[key : key + 1] = [new]
            changed = set_json_value(text, KeyPath("", (*path, key)), new)

        assert repr(read_without_module(changed)) == repr(value), text
