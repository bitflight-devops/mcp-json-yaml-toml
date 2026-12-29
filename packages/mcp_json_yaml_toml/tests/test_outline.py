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


SECRET = "hunter"


@pytest.mark.parametrize(
    ("content", "key_path"),
    [
        *(({key: SECRET}, None) for key in ("apiToken", "PASSWORD", "authorization")),
        *(({key: SECRET}, None) for key in ("env", "db_pwd", "pin", "sessionId")),
        ({"env": {"FOO": SECRET}}, None),
        ({"env": {"FOO": SECRET}}, "env"),
        ({"auth": {"token": SECRET}}, "auth.token"),
        ({f"s{i}": {"v": "a"} for i in range(9)} | {"key": {"v": SECRET}}, None),
        ({f"flag{i}": "a" for i in range(60)} | {"token": SECRET}, None),
        ([{"name": "API", "value": "hunter2"}], None),
        ({"url": "https://a.example/?q=hunter"}, None),
        ({"url": "postgres://u:hunter@h/db"}, None),
    ],
)
def test_outline_when_a_value_can_be_a_credential_then_hides_it(
    tmp_path: Path, content: Any, key_path: str | None
) -> None:
    assert SECRET not in str(outline(tmp_path / "a.json", content, key_path))


def test_outline_when_values_are_many_or_differ_then_leaves_them_out(
    tmp_path: Path,
) -> None:
    words = ["a", "b", "c", "d", "e", "f", "g"]
    items = [
        {"seven": w, "six": min(w, "f"), "id": i, "long": "x" * 25, "author": "Ann"}
        for i, w in enumerate(words * 2)
    ]

    lines = outline(tmp_path / "a.json", items)

    assert "values" not in next(line for line in lines if line.startswith(".[].seven"))
    assert "values" not in next(line for line in lines if line.startswith(".[].id"))
    assert "values" not in next(line for line in lines if line.startswith(".[].long"))
    assert lines[-1].endswith('values: "Ann" (14x)')
    assert 'values: "f" (4x)' in next(
        line for line in lines if line.startswith(".[].six")
    )


SERVERS = {f"server {i}": {"port": i, "tls": True} for i in range(2000)}


@pytest.mark.parametrize(
    "content",
    [
        SERVERS,
        {**SERVERS, "new": {}},
        {**SERVERS, "new": None, "old": "off", "": {"link": True}},
        {f"user {i}": {f"option{i % 90}": 1} for i in range(2000)},
        {f"name {i}": {} for i in range(2000)},
        {f"name {i}": i if i % 2 else i / 7 for i in range(2000)},
        {f"name {i}": None if i % 2 else "on" for i in range(2000)},
        {f"{i} {'x' * 5000}\n": {"port": i} for i in range(20)},
    ],
)
def test_outline_when_a_collection_has_odd_entries_then_stays_short(
    tmp_path: Path, content: Any
) -> None:
    lines = outline(tmp_path / "a.json", {"all": content})

    assert len("\n".join(lines)) < 5000
    assert lines[1].startswith(".all  object")
    assert "and 19" in lines[1] or "and 14 more" in lines[1]
    assert lines[2].startswith(".all[]  ")


@pytest.mark.parametrize(
    "content",
    [
        {"database": {"host": "a"}, "server": {"host": "b"}, "logging": {"host": "c"}},
        {f"option{i}": i % 3 == 0 for i in range(40)},
        {f"tool{i}": {f"setting{i}": 1} for i in range(12)},
        {f"option{i}": [1, "a", None, {}][i % 4] for i in range(200)},
    ],
)
def test_outline_when_the_parts_of_a_record_are_alike_then_keeps_them_apart(
    tmp_path: Path, content: dict[str, Any]
) -> None:
    lines = outline(tmp_path / "a.json", content)

    assert all(any(line.startswith(f".{key}  ") for line in lines) for key in content)


@pytest.mark.integration
@pytest.mark.parametrize(
    ("content", "key_path"),
    [
        ([{"n": 1}, {"n": 2}], None),
        ({f"s {i}": {"n": i} for i in range(9)}, None),
        ({"a": {"b c": [{"n": 1}, {"n": 2}]}}, "a"),
        ({"items": [{"a": 1}, "s", 3, [1, 2]], "x": [[{"a": 1}], {"a": 2}]}, None),
        ([[1], {"a": 1}], None),
        (
            {
                "a.b": {"with space": [1, 2], "1": "x", "it's": False, 'q"': 1},
                "jobs": {"x/y": {"on": 1}, "z": {"on": 2, "off": [{"q": 1}, {"q": 2}]}},
            },
            None,
        ),
    ],
)
def test_outline_paths_when_used_in_a_query_then_find_as_many_values_as_they_say(
    tmp_path: Path, content: Any, key_path: str | None
) -> None:
    path = tmp_path / "a.json"

    for line in outline(path, content, key_path):
        yq_path, described = line.split("  ", 1)
        count = int(described.split("x,")[0].split(", ")[-1])
        query = f"[{yq_path} | select(. != null)] | length"
        assert data_query(str(path), query).result == count, line


@pytest.mark.integration
def test_outline_when_yaml_has_several_documents_then_describes_them_as_one(
    tmp_path: Path,
) -> None:
    path = tmp_path / "a.yaml"
    content = "kind: Pod\n---\nkind: Service\nport: 1\n---\n[]\n"

    assert outline(path, content)[1:] == [
        '. | select(kind == "map") | .kind  string, 2x, 14 chars',
        '. | select(kind == "map") | .port  number, 1x, 1 chars, values: 1',
    ]
    only = data(str(path), "get", return_type="keys", document_index=1)
    assert isinstance(only, DataResponse)
    assert ".port  number, 1x, 1 chars, values: 1" in only.result


def test_outline_when_one_of_a_hundred_entries_is_odd_then_stays_short(
    tmp_path: Path,
) -> None:
    content = {f"server {i}": {"port": i} for i in range(99)} | {"default": "on"}

    assert len(outline(tmp_path / "a.json", content)) == 3


def test_outline_when_data_is_deeply_nested_then_describes_it(tmp_path: Path) -> None:
    depth = 50

    lines = outline(tmp_path / "a.json", '{"a":' * depth + "1" + "}" * depth)

    assert len(lines) == depth + 1


NAMES = [f"part-of-a-record-{i}" for i in range(8)]
SECTIONS = {a: {b: dict.fromkeys(NAMES, 1) for b in NAMES} for a in NAMES}


def test_outline_when_it_is_long_then_pages_are_plain_text(tmp_path: Path) -> None:
    lines = outline(tmp_path / "a.json", SECTIONS)

    assert lines[1].startswith(".part-of-a-record-0  object, 1x, ")
    assert len(lines) > 100
