"""Tests for the outline of a file, which data returns."""

from __future__ import annotations

import json
from typing import TYPE_CHECKING, Any

import pytest

from mcp_json_yaml_toml.backends.base import FormatType
from mcp_json_yaml_toml.backends.yq import MAX_ALIAS_CHECK_BYTES, execute_yq
from mcp_json_yaml_toml.models.responses import DataResponse
from mcp_json_yaml_toml.services.get_operations import (
    MAX_KEY_CHECK_BYTES,
    UNAPPLIED_MERGE_KEY,
)
from mcp_json_yaml_toml.tools.data import data

if TYPE_CHECKING:
    from pathlib import Path


def outline(path: Path, content: Any, key_path: str | None = None) -> list[str]:
    text = content if isinstance(content, str) else json.dumps(content)
    path.write_text(text, encoding="utf-8")
    response = data(str(path), key_path=key_path)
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
    assert "490 more" in lines[1]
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


def test_outline_when_values_are_short_then_shows_them_under_any_key(
    tmp_path: Path,
) -> None:
    content = {"env": {"LOG_LEVEL": "debug2"}, "primary_key": "id", "monkey": 7}

    lines = outline(tmp_path / "a.json", content)

    assert '.env.LOG_LEVEL  string, 1x, 8 chars, values: "debug2"' in lines
    assert '.primary_key  string, 1x, 4 chars, values: "id"' in lines
    assert ".monkey  number, 1x, 1 chars, values: 7" in lines


def test_outline_when_values_need_too_much_room_then_still_names_all_paths(
    tmp_path: Path,
) -> None:
    content = {f"host_{i}": f"10.0.0.{i}:8080" for i in range(250)}

    lines = outline(tmp_path / "a.json", content)

    assert ".host_0  string, 1x, 15 chars" in lines
    assert ".host_249  string, 1x, 17 chars" in lines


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

    assert len("\n".join(lines)) < 6000
    assert lines[1].startswith(".all  object")
    assert "and 19" in lines[1] or "and 10 more" in lines[1]
    assert lines[2].startswith(".all[]  ")


@pytest.mark.parametrize(
    "content",
    [
        {"database": {"host": "a"}, "server": {"host": "b"}, "logging": {"host": "c"}},
        {f"option{i}": i % 3 == 0 for i in range(40)},
        {f"tool{i}": {f"setting{i}": 1} for i in range(12)},
        {f"option{i}": [1, "a", None, {}][i % 4] for i in range(200)},
        {
            f"part{i}": {"enabled": True, **{f"p{i}s{j}": j for j in range(5)}}
            for i in range(12)
        },
        {f"field{i}": "text" for i in range(60)},
        {f"field{i}": "text" for i in range(10)} | {"author": {"name": "Ann"}},
    ],
)
def test_outline_when_the_parts_of_a_record_are_alike_then_keeps_them_apart(
    tmp_path: Path, content: dict[str, Any]
) -> None:
    lines = outline(tmp_path / "a.json", content)

    assert all(any(line.startswith(f".{key}  ") for line in lines) for key in content)
    assert "keys:" not in lines[0]


@pytest.mark.integration
@pytest.mark.parametrize(
    ("content", "key_path"),
    [
        ([{"n": 1}, {"n": 2}], None),
        ({f"s {i}": {"n": i} for i in range(9)}, None),
        ({"a": {"b c": [{"n": 1}, {"n": 2}]}}, "a"),
        ({"items": [{"a": 1}, "s", 3, [1, 2]], "x": [[{"a": 1}], {"a": 2}]}, None),
        ([[1], {"a": 1}], None),
        ({"a": [{"id": 1, "b": [1]}, {"id": 2, "b": [2, 3]}]}, "a[-1]"),
        ({"a": [{"id": 1, "b": [1]}, {"id": 2, "b": [2, 3]}]}, '["a"][1].b'),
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
        found = execute_yq(query, input_file=path, input_format=FormatType.JSON)
        assert found.data == count, line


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
    only = data(str(path), document_index=1)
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


def test_outline_when_entries_are_lists_of_like_objects_then_describes_them_once(
    tmp_path: Path,
) -> None:
    releases = {f"1.{i}": [{"url": i, "size": i}] * (i % 3) for i in range(12)}

    lines = outline(tmp_path / "a.json", {"releases": releases})

    assert [line.split("  ")[0] for line in lines[2:]] == [
        ".releases[]",
        ".releases[][]",
        ".releases[][].url",
        ".releases[][].size",
    ]


PARTS = {
    f"part{i}": {f"p{i}k{j}": {f"v{k}": 1 for k in range(8)} for j in range(8)}
    for i in range(8)
}


@pytest.mark.parametrize(
    "content",
    [
        PARTS,
        list(PARTS.values()) * 20,
        {f"{i} {'é' * 90}": {f"p{i}k{j}": 1 for j in range(20)} for i in range(200)},
    ],
)
def test_outline_when_data_is_large_and_varied_then_stays_short(
    tmp_path: Path, content: Any
) -> None:
    path = tmp_path / "a.json"

    lines = outline(path, content)

    assert len("\n".join(lines)) < 10_000


def test_outline_when_a_record_is_wide_then_names_all_its_keys(tmp_path: Path) -> None:
    path = tmp_path / "a.json"
    settings = {f"setting_{i}": {f"option_{i}": "x" * i} for i in range(300)}
    content = {"spec": {"production": settings}}

    lines = outline(path, content, "spec.production")

    assert len(lines) == 1
    assert all(f" {name}" in lines[0] for name in settings)
    assert outline(path, content, "spec.production.setting_299")[1].startswith(
        ".spec.production.setting_299.option_299  string, 1x"
    )


def test_outline_when_the_key_path_leads_to_a_collection_then_names_all_its_keys(
    tmp_path: Path,
) -> None:
    content = {"properties": {f"option_{i}": {"type": "string"} for i in range(130)}}

    lines = outline(tmp_path / "a.json", content, "properties")

    assert all(f" {name}," in f"{lines[0]}," for name in content["properties"])
    assert lines[2].startswith(".properties[].type  string, 130x")


def test_outline_when_a_collection_has_more_keys_than_a_page_then_says_how_many_more(
    tmp_path: Path,
) -> None:
    entries = {f"option_{i:04}": {"type": "string"} for i in range(1_000)}

    lines = outline(tmp_path / "a.json", {"properties": entries}, "properties")

    named = lines[0].count("option_")
    assert lines[0].endswith(f" and {1_000 - named} more")
    assert 9_400 < len("\n".join(lines)) <= 9_500


def test_outline_when_a_key_is_too_long_to_show_then_marks_the_cut(
    tmp_path: Path,
) -> None:
    content = {"é" * 70: 1} | {f"k{i}": i for i in range(400)}

    assert f"keys: {'é' * 60}..., k0, " in outline(tmp_path / "a.json", content)[0]


def test_outline_when_parts_are_left_out_then_they_can_be_reached(
    tmp_path: Path,
) -> None:
    path = tmp_path / "a.json"
    content = {"parts of all": [PARTS]}
    lines = outline(path, content)

    response = data(str(path))

    assert isinstance(response, DataResponse)
    key_path = str(response.advisory).split("such as ")[1]
    described = "object, 1x, 57 chars, keys: v0, v1, v2, v3, v4, v5, v6, v7"
    assert f"{key_path.replace('[0]', '[]')}  {described}" in lines
    assert f"{key_path}.v7  number, 1x, 1 chars, values: 1" in outline(
        path, content, key_path
    )


def test_outline_when_all_is_shown_then_says_nothing_about_more(tmp_path: Path) -> None:
    path = tmp_path / "a.json"
    path.write_text("[1]", "utf-8")

    response = data(str(path))

    assert isinstance(response, DataResponse)
    assert response.advisory is None


def test_outline_when_a_wide_object_starts_with_plain_values_then_names_a_full_one(
    tmp_path: Path,
) -> None:
    path = tmp_path / "a.json"
    settings = {f"setting_{i}": {f"option_{i}": "x" * i} for i in range(290)}
    path.write_text(json.dumps({"plain": 1, "empty": {}} | settings), "utf-8")

    response = data(str(path))

    assert isinstance(response, DataResponse)
    assert str(response.advisory).endswith("such as .setting_0")


def test_outline_when_the_key_path_is_almost_a_page_then_describes_the_value(
    tmp_path: Path,
) -> None:
    key = "a" * 9_600

    assert outline(tmp_path / "a.json", {key: 1}, key) == [
        f".{key}  number, 1x, 1 chars, values: 1"
    ]


BAD_KEYS = {
    "repeated": ("a: 1\na: 2\nok: 9\n", "The key 'a' is twice in the top level"),
    "repeated-in-a-merged-mapping": (
        "base: &b\n  x: 1\n  x: 2\nm:\n  <<: *b\nok: 9\n",
        "The key 'x' is twice in '.base'",
    ),
    "two-merge-keys": (
        "one: &a\n  x: 1\ntwo: &b\n  y: 2\nm:\n  <<: *a\n  <<: *b\nok: 9\n",
        "There are two merge keys in '.m'",
    ),
    "a-repeated-key-that-looks-like-a-merge-key": (
        'a:\n  "<<": 1\n  "<<": 2\nok: 9\n',
        "The key '<<' is twice in '.a'",
    ),
    "a-list-as-a-key": ("? [1, 2]\n: value\nok: 9\n", "A list or mapping is a key"),
    "a-list-with-infinity-as-a-key": (
        "? [1, .inf]\n: value\nok: 9\n",
        "A list or mapping is a key",
    ),
    "an-alias-to-a-list-as-a-key": (
        "base: &b [1]\nm:\n  *b : 1\nok: 9\n",
        "A list or mapping is a key in '.m'",
    ),
}


@pytest.mark.integration
@pytest.mark.parametrize(("content", "problem"), BAD_KEYS.values(), ids=BAD_KEYS)
def test_outline_when_yq_cannot_keep_the_keys_then_the_advisory_says_so(
    tmp_path: Path, content: str, problem: str
) -> None:
    source = tmp_path / "source.yaml"
    source.write_text(content, encoding="utf-8")

    whole = data(str(source))
    one_value = data(str(source), "ok")

    assert problem in str(whole["advisory"])
    assert problem in str(one_value["advisory"])
    assert "values: 9" in one_value["result"]


@pytest.mark.integration
def test_outline_when_an_alias_to_text_is_a_key_then_the_advisory_is_quiet(
    tmp_path: Path,
) -> None:
    source = tmp_path / "source.yaml"
    source.write_text("base: &b name\nmap:\n  *b : 1\n", encoding="utf-8")

    result = data(str(source))

    assert ".map.name" in result["result"]
    assert result["advisory"] is None


@pytest.mark.integration
def test_outline_when_another_document_has_the_repeated_key_then_the_advisory_is_quiet(
    tmp_path: Path,
) -> None:
    source = tmp_path / "source.yaml"
    source.write_text("ok: 9\n---\ndup: 1\ndup: 2\n", encoding="utf-8")

    sound = data(str(source), document_index=0)
    faulty = data(str(source), document_index=1)

    assert sound["advisory"] is None
    assert "The key 'dup' is twice" in str(faulty["advisory"])


@pytest.mark.integration
def test_outline_when_several_keys_are_faulty_then_the_advisory_names_five(
    tmp_path: Path,
) -> None:
    source = tmp_path / "source.yaml"
    repeated = "".join(f"m{n}:\n  k: 1\n  k: 2\n" for n in range(6))
    source.write_text(f"? [a, b]\n: v\n{repeated}", encoding="utf-8")

    advisory = data(str(source), "m0")["advisory"]

    assert advisory.startswith("A list or mapping is a key in the top level")
    assert [f"twice in '.m{n}'" in advisory for n in range(6)] == [True] * 4 + [
        False
    ] * 2
    assert advisory.endswith("More such keys: 2.")


@pytest.mark.integration
def test_outline_when_a_key_holds_a_tab_then_the_advisory_names_the_key(
    tmp_path: Path,
) -> None:
    source = tmp_path / "source.yaml"
    source.write_text('outer:\n  "a\\tb":\n    k: 1\n    k: 2\n', encoding="utf-8")

    result = data(str(source))

    assert result["advisory"] == (
        "The key 'k' is twice in '.outer[\"a\\tb\"]'. "
        "An outline shows only the last one."
    )


@pytest.mark.integration
def test_outline_when_the_file_is_over_the_limit_then_the_keys_are_not_checked(
    tmp_path: Path,
) -> None:
    """The check is a second pass over the whole file, so a large file is skipped."""
    repeated = "dup: 1\ndup: 2\n"
    small = tmp_path / "small.yaml"
    small.write_text(repeated, encoding="utf-8")
    large = tmp_path / "large.yaml"
    filler = "".join(f"key_{n}: value {n}\n" for n in range(MAX_KEY_CHECK_BYTES // 10))
    large.write_text(repeated + filler, encoding="utf-8")

    assert large.stat().st_size > MAX_KEY_CHECK_BYTES
    assert "The key 'dup' is twice" in str(data(str(small), "dup")["advisory"])
    assert data(str(large), "dup")["advisory"] is None


@pytest.mark.parametrize(
    ("content", "key_path"),
    [('{"a": 1}', "b"), ('{"a": {"b": null}}', "a.b"), ("null", None)],
)
def test_outline_when_there_is_nothing_to_show_then_says_so(
    tmp_path: Path, content: str, key_path: str | None
) -> None:
    source = tmp_path / "source.json"
    source.write_text(content, encoding="utf-8")

    reply = data(str(source), key_path)

    assert reply["result"] is None
    assert reply["structure_summary"] == "There is no data here, or only null"


@pytest.mark.integration
def test_outline_when_numbers_are_long_then_leaves_them_out(tmp_path: Path) -> None:
    source = tmp_path / "source.jsonl"
    numbers = [str(digit) * 2000 for digit in range(1, 7)] * 2
    source.write_text("\n".join(numbers), encoding="utf-8")

    assert data(str(source))["result"] == ".  number, 12x, 24000 chars"


@pytest.mark.integration
@pytest.mark.parametrize(
    ("content", "advisory"),
    [
        (
            "a: 1\na: 2\nb: 3\nb: 4\n",
            (
                "The key 'a' is twice in the top level. An outline shows only the last one. "
                "The key 'b' is twice in the top level. An outline shows only the last one."
            ),
        ),
        (
            "x: &x {p: 1}\ny: &y {q: 1}\nz:\n  <<: *x\n  <<: *y\n",
            "There are two merge keys in '.z', and yq merges both.",
        ),
        (
            "? [a]\n: 1\n? [b]\n: 2\n",
            (
                "A list or mapping is a key in the top level. "
                'An outline has "" for all such keys there, and shows only the last one.'
            ),
        ),
        (
            "? [1, 2]\n: x\n? [3]\n: y\na: 1\na: 2\n",
            (
                "A list or mapping is a key in the top level. "
                'An outline has "" for all such keys there, and shows only the last one. '
                "The key 'a' is twice in the top level. An outline shows only the last one."
            ),
        ),
        (
            "x: &x [1]\ny: &y [2]\nz:\n  *x : 1\n  *y : 2\n",
            (
                "A list or mapping is a key in '.z'. "
                'An outline has "" for all such keys there, and shows only the last one.'
            ),
        ),
    ],
    ids=[
        "two-repeated-keys",
        "two-merge-keys",
        "two-list-keys",
        "list-and-repeated",
        "two-aliases-to-lists",
    ],
)
def test_outline_when_one_mapping_has_faulty_keys_then_the_advisory_has_no_other_text(
    tmp_path: Path, content: str, advisory: str
) -> None:
    source = tmp_path / "source.yaml"
    source.write_text(content, encoding="utf-8")

    assert data(str(source))["advisory"] == advisory


@pytest.mark.integration
def test_outline_when_faulty_keys_are_long_then_the_advisory_shortens_them(
    tmp_path: Path,
) -> None:
    source = tmp_path / "source.yaml"
    key = "k" * 1000
    source.write_text(f"{key}:\n  {key}: 1\n  {key}: 2\n", encoding="utf-8")

    advisory = data(str(source))["advisory"]

    assert advisory == (
        f"The key '{'k' * 200}...' is twice in '.{'k' * 199}...'. "
        "An outline shows only the last one."
    )


@pytest.mark.integration
@pytest.mark.parametrize(
    ("key_path", "merged"),
    [(None, ".web"), (".web", ".web"), (".stacks", ".stacks[].main.web")],
    ids=["file", "key-path", "aliases-in-aliases"],
)
def test_outline_when_an_alias_points_to_a_merged_mapping_then_shows_its_keys(
    tmp_path: Path, key_path: str | None, merged: str
) -> None:
    """In a list, yq leaves a merge key below an alias as a key named ``<<``."""
    content = (
        "base: &base {restart: always}\n"
        "app: &app {<<: *base, image: app}\n"
        "web: *app\n"
        "services: &services {web: *app}\n"
        "stack: &stack {main: *services}\n"
        "stacks: [*stack]\n"
    )

    lines = outline(tmp_path / "compose.yaml", content, key_path=key_path)

    assert f'{merged}.restart  string, 1x, 8 chars, values: "always"' in lines
    assert not any("<<" in line for line in lines)


@pytest.mark.integration
@pytest.mark.parametrize(
    ("key_path", "advisory", "expected"),
    [
        (".port", None, ".port  number, 1x, 2 chars, values: 80"),
        (
            ".web",
            UNAPPLIED_MERGE_KEY,
            '.web["<<"].restart  string, 1x, 8 chars, values: "always"',
        ),
    ],
    ids=["sound-part", "merge-key-behind-an-alias"],
)
def test_outline_when_another_part_has_a_bad_merge_key_then_shows_what_yq_can_read(
    tmp_path: Path, key_path: str, advisory: str | None, expected: str
) -> None:
    source = tmp_path / "compose.yaml"
    source.write_text(
        "port: &port 80\n"
        "bad: {<<: *port}\n"
        "base: &base {restart: always}\n"
        "app: &app {<<: *base}\n"
        "web: *app\n",
        encoding="utf-8",
    )

    response = data(str(source), key_path=key_path)

    assert response["advisory"] == advisory
    assert expected in response["result"].splitlines()


@pytest.mark.integration
def test_outline_when_a_quoted_key_looks_like_a_merge_key_then_shows_it_as_it_is(
    tmp_path: Path,
) -> None:
    source = tmp_path / "operators.yaml"
    source.write_text('operators: {"<<": {label: shift}}\n', encoding="utf-8")

    response = data(str(source))

    assert response["advisory"] is None
    assert (
        '.operators["<<"].label  string, 1x, 7 chars, values: "shift"'
        in response["result"].splitlines()
    )


@pytest.mark.integration
def test_outline_when_the_aliases_of_a_large_file_are_not_checked_then_notes_a_merge_key(
    tmp_path: Path,
) -> None:
    """Replacing aliases that multiply took yq more than 6 GB."""
    source = tmp_path / "compose.yaml"
    source.write_text(
        f"note: {'x' * MAX_ALIAS_CHECK_BYTES}\n"
        "base: &base {restart: always}\n"
        "app: &app {<<: *base}\n"
        "web: *app\n",
        encoding="utf-8",
    )

    response = data(str(source), key_path=".web")

    assert response["advisory"] == UNAPPLIED_MERGE_KEY
    assert '.web["<<"].restart' in response["result"]


@pytest.mark.integration
def test_outline_when_the_key_path_goes_through_a_merge_key_then_shows_what_is_there(
    tmp_path: Path,
) -> None:
    source = tmp_path / "compose.yaml"
    source.write_text(
        "root: &root {restart: always}\n"
        "base: &base {<<: *root}\n"
        "app: &app {<<: *base}\n"
        "web: *app\n",
        encoding="utf-8",
    )

    response = data(str(source), key_path='.web["<<"]')

    assert response["advisory"] == UNAPPLIED_MERGE_KEY
    assert '.web["<<"]["<<"].restart' in response["result"]
