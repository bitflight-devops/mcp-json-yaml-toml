"""Tests for the outline of a file, which data returns for return_type "keys"."""

from __future__ import annotations

import json
from typing import TYPE_CHECKING, Any

import pytest

from mcp_json_yaml_toml.models.responses import DataResponse
from mcp_json_yaml_toml.tools.data import data
from mcp_json_yaml_toml.tools.query import data_query

if TYPE_CHECKING:
    from pathlib import Path


def outline(path: Path, content: Any, key_path: str | None = None) -> list[str]:
    text = content if isinstance(content, str) else json.dumps(content)
    path.write_text(text, encoding="utf-8")
    response = data(str(path), "get", key_path=key_path, return_type="keys")
    assert isinstance(response, DataResponse)
    return response.result.splitlines()


def test_outline_when_entries_are_alike_then_describes_them_once(
    tmp_path: Path,
) -> None:
    projects = {
        f"/code/p{i}": {"trusted": i % 2 == 0, "servers": [{"port": i}]}
        for i in range(500)
    }

    lines = outline(tmp_path / "a.json", {"projects": projects})

    assert [line.split("  ")[0] for line in lines] == [
        ".",
        ".projects",
        ".projects[]",
        ".projects[].trusted",
        ".projects[].servers",
        ".projects[].servers[]",
        ".projects[].servers[].port",
    ]
    assert "/code/p0" in lines[1]
    assert "494 more" in lines[1]
    assert "true (250x), false (250x)" in lines[3]


def test_outline_when_a_field_is_rare_then_shows_it_with_its_count(
    tmp_path: Path,
) -> None:
    items = [{"id": i} for i in range(50)] + [{"id": 50, "limit": 9}]

    lines = outline(tmp_path / "a.json", {"items": items})

    assert any(line.startswith(".items[].limit  number, 1x") for line in lines)


def test_outline_when_fields_of_a_record_differ_then_keeps_them_apart(
    tmp_path: Path,
) -> None:
    lines = outline(tmp_path / "a.toml", '[build]\nout = "dist"\n[test]\nretries = 2\n')

    assert '.build.out  string, 1x, 6 chars, values: "dist"' in lines
    assert ".test.retries  number, 1x, 1 chars, values: 2" in lines


@pytest.mark.parametrize("key", ["apiToken", "PASSWORD", "authorization", "env"])
def test_outline_when_a_path_can_hold_a_credential_then_hides_its_value(
    tmp_path: Path, key: str
) -> None:
    lines = outline(tmp_path / "a.json", {key: {"value": "hunter2"}, key + "s": "abc1"})

    assert "hunter2" not in str(lines)
    assert "abc1" not in str(lines)


def test_outline_when_given_a_key_path_then_describes_that_part(tmp_path: Path) -> None:
    lines = outline(tmp_path / "a.yaml", "a:\n  b: 1\nc: 2\n", key_path="a")

    assert lines == [".  object, 1x, 7 chars", ".b  number, 1x, 1 chars, values: 1"]


@pytest.mark.integration
def test_outline_paths_when_used_in_a_query_then_find_as_many_values_as_they_say(
    tmp_path: Path,
) -> None:
    path = tmp_path / "a.json"
    content = {
        "a.b": {
            "with space": [1, 2],
            "1": "x",
            "it's": False,
            "dash-ed": True,
            'q"': 1,
        },
        "jobs": {"x/y": {"on": 1}, "z": {"on": 2, "off": [{"q": 1}, {"q": 2}]}},
    }

    for line in outline(path, content):
        yq_path, described = line.split("  ", 1)
        count = int(described.split("x,")[0].split(", ")[-1])
        assert (
            data_query(str(path), f"[{yq_path} | select(. != null)] | length").result
            == count
        ), line


def test_outline_when_data_is_deeply_nested_then_describes_it(tmp_path: Path) -> None:
    depth = 50

    lines = outline(tmp_path / "a.json", '{"a":' * depth + "1" + "}" * depth)

    assert len(lines) == depth + 1


def test_outline_when_it_is_long_then_pages_are_plain_text(tmp_path: Path) -> None:
    lines = outline(tmp_path / "a.json", {f"k{i}": {f"n{i}": i} for i in range(900)})

    assert lines[1] == ".k0  object, 1x, 8 chars"
    assert len(lines) > 100
