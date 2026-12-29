"""Tests that edits to JSON files leave the layout and the comments alone."""

from __future__ import annotations

import json
import random
import re
from typing import TYPE_CHECKING, Any

import pytest
from fastmcp.exceptions import ToolError

from mcp_json_yaml_toml.backends.base import FormatType
from mcp_json_yaml_toml.json_text import change_json_text, without_comments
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
    "url": "https://a.example/*",
    "e": {},
}
"""


@pytest.mark.integration
@pytest.mark.parametrize(
    ("operation", "key_path", "value", "old", "new"),
    [
        ("set", "a", "2", '"a": 1,', '"a": 2,'),
        ("set", "b[3]", "4", "2, 3]", "2, 3, 4]"),
        ("delete", "b[1]", None, "[1, 2, 3]", "[1, 3]"),
        ("delete", "b", None, '    "b": [1, 2, 3],\n', ""),
        ("delete", "e", None, '    "e": {},\n', ""),
        ("set", "e.k", "1", "{}", '{\n        "k": 1\n    }'),
        ("set", "c.y", "1", "1.50 // last", '1.50, // last\n        "y": 1'),
        ("set", "new", "[]", '"e": {},', '"e": {},\n    "new": [],'),
        ("set", "url", '"//"', "https://a.example/*", "//"),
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
        ("{\n  // Nothing yet\n}\n", '{\n  // Nothing yet\n  "a": 2\n}\n'),
    ],
)
def test_edit_when_json_has_any_layout_then_keeps_it(
    tmp_path: Path, before: str, after: str | None
) -> None:
    path = tmp_path / "a.json"
    path.write_text(before, encoding="utf-8")

    data(str(path), "set", key_path="a", value="2")

    assert path.read_text("utf-8") == (after or before.replace('"a": 1', '"a": 2'))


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
    assert data_query(str(path), ".", output_format=FormatType.YAML).result


def test_query_when_json_is_broken_then_says_so(tmp_path: Path) -> None:
    path = tmp_path / "a.json"
    path.write_text('{"a": // why\n}', "utf-8")

    with pytest.raises(ToolError, match="Query failed"):
        data_query(str(path), ".a")


def random_data(rng: random.Random, depth: int) -> Any:
    kind = rng.random() if depth else 1
    if kind < 0.4:
        keys = rng.sample("abcdef", rng.randint(0, 4))
        return {key: random_data(rng, depth - 1) for key in keys}
    if kind < 0.7:
        return [random_data(rng, depth - 1) for _ in range(rng.randint(0, 3))]
    return rng.choice([1, 1.0, 2.5, True, None, "x, }", "// no", '"q"', "", 'a\\"/*'])


def random_change(rng: random.Random, value: Any) -> Any:
    if isinstance(value, dict):
        value = {
            key: random_change(rng, item) if rng.random() < 0.4 else item
            for key, item in value.items()
            if rng.random() > 0.2
        }
        return value | ({"new": random_data(rng, 2)} if rng.random() < 0.3 else {})
    if isinstance(value, list):
        value = [item for item in value if rng.random() > 0.25]
        return value + ([random_data(rng, 2)] if rng.random() < 0.3 else [])
    return random_data(rng, 1) if rng.random() < 0.3 else value


def random_text(rng: random.Random, value: Any) -> str:
    indent = rng.choice([None, 2, "\t"])
    text = json.dumps(value, indent=indent, separators=rng.choice([None, (",", ":")]))
    if indent and rng.random() < 0.6:
        text = re.sub(r'([\d"el}\]])(\n\s*[}\]])', r"\1,\2", text)
        text = "\n".join(
            line + rng.choice(["", "", " // k, ]", " /* z */", "\n// }"])
            for line in text.split("\n")
        )
    return text


def test_change_when_data_and_layout_are_random_then_holds_the_new_data() -> None:
    for seed in range(1500):
        rng = random.Random(seed)
        old = {"root": random_data(rng, 4)}
        new = random_change(rng, old)
        text = random_text(rng, old)

        changed = json.loads(without_comments(change_json_text(text, old, new)))

        as_text = [json.dumps(value, sort_keys=True) for value in (changed, new)]
        assert as_text[0] == as_text[1], text
