"""Tests for the view of a schema."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
from fastmcp import Client
from fastmcp.exceptions import ToolError

from mcp_json_yaml_toml.backends import core
from mcp_json_yaml_toml.server import data, mcp
from mcp_json_yaml_toml.tests.test_schema_choice import write

pytestmark = pytest.mark.integration

LONG: dict[str, Any] = {
    "title": "Long",
    "description": "A schema with many keys",
    "properties": {
        "port": {"type": "integer", "title": "Port"},
        "names": {"title": "Names", "enum": [f"name {n}" for n in range(2_000)]},
    },
}


@pytest.fixture
def project(tmp_path: Path) -> Path:
    write(tmp_path / "app.json", "{}")
    return tmp_path


@pytest.fixture
def long_schema(project: Path) -> str:
    return write(project / "contracts/long.json", json.dumps(LONG))


def view(
    path: Path,
    schema_url: str | None = None,
    key_path: str | None = None,
    page: int = 1,
) -> Any:
    return data(
        str(path),
        key_path=key_path,
        data_type="schema",
        schema_url=schema_url,
        page=page,
    )


def test_view_when_a_schema_is_long_then_gives_its_outline_and_what_it_is_for(
    project: Path, long_schema: str
) -> None:
    reply = view(project / "app.json", Path(long_schema).as_uri())
    shown = reply.model_dump()

    assert reply["success"]
    assert (shown["title"], shown["description"]) == (
        LONG["title"],
        LONG["description"],
    )
    assert ".properties.port.type  string" in shown["outline"]
    assert shown["schema"] is None
    assert "name 1999" not in reply.model_dump_json()
    assert shown["schema_file"] == long_schema


def test_view_when_the_description_is_long_too_then_shows_how_it_starts(
    project: Path,
) -> None:
    description = f"Settings of the app. {'More about it. ' * 9_000}"
    url = write(project / "long.json", json.dumps({**LONG, "description": description}))

    reply = view(project / "app.json", Path(url).as_uri())

    assert reply["description"].startswith("Settings of the app. ")
    assert len(reply.model_dump_json()) < 12_000


def test_view_when_a_key_path_is_given_then_shows_that_part(
    project: Path, long_schema: str
) -> None:
    url = Path(long_schema).as_uri()

    port = view(project / "app.json", url, "properties.port")
    second = view(project / "app.json", url, "properties.names.enum[1]")
    long_part = view(project / "app.json", url, ".properties.names").model_dump()

    assert port["schema"] == {"type": "integer", "title": "Port"}
    assert "outline" not in port.model_dump()
    assert second["schema"] == "name 1"
    assert long_part["title"] == "Names"
    assert ".properties.names.enum[]" in long_part["outline"]


@pytest.mark.parametrize(
    ("key_path", "why"),
    [
        ("properties.no", "The schema has nothing at"),
        ("properties.names.enum[9999]", "The schema has nothing at"),
        ("properties.names.enum.a", "The schema has nothing at"),
        ("title[0]", "The schema has nothing at"),
        ("a b", "The key path a b cannot be read"),
    ],
)
def test_view_when_a_key_path_leads_to_nothing_then_says_so(
    project: Path, long_schema: str, key_path: str, why: str
) -> None:
    with pytest.raises(ToolError, match=why):
        view(project / "app.json", long_schema, key_path)


def test_view_when_an_outline_names_a_path_then_that_path_shows_the_part(
    project: Path, long_schema: str
) -> None:
    outline = view(project / "app.json", long_schema).model_dump()["outline"]
    paths = [line.split("  ")[0] for line in outline.splitlines()]
    shown = {path: view(project / "app.json", long_schema, path) for path in paths}

    port, names = LONG["properties"]["port"], LONG["properties"]["names"]
    assert {path: part["schema"] for path, part in shown.items() if part["schema"]} == {
        ".title": LONG["title"],
        ".description": LONG["description"],
        ".properties.port": port,
        ".properties.port.type": port["type"],
        ".properties.port.title": port["title"],
        ".properties.names.title": names["title"],
    }
    long_parts = {path: part for path, part in shown.items() if not part["schema"]}
    assert set(long_parts) == {
        ".",
        ".properties",
        ".properties.names",
        ".properties.names.enum",
        ".properties.names.enum[]",
    }
    for path, part in long_parts.items():
        assert part["outline"].startswith(f"{path}  ")


def test_view_when_an_outline_has_several_pages_then_each_has_its_own_lines(
    project: Path,
) -> None:
    titles = []

    def nested(name: str, depth: int) -> dict[str, Any]:
        titles.append(f'["title {name}"]  string, 1x: "{name}"')
        below = [f"{name}a", f"{name}b"] if depth else []
        return {f"title {name}": name} | {n: nested(n, depth - 1) for n in below}

    url = write(project / "deep.json", json.dumps(nested("x", 7)))

    first = view(project / "app.json", url).model_dump()
    pages = [
        view(project / "app.json", url, page=n + 1).model_dump()
        for n in range(first["pages"])
    ]

    assert first["pages"] > 1
    assert [page["page"] for page in pages] == list(range(1, first["pages"] + 1))
    lines = [line for page in pages for line in page["outline"].splitlines()]
    for title in titles:
        assert sum(line.endswith(title) for line in lines) == 1, title
    with pytest.raises(ToolError, match=f"The last one is {first['pages']}"):
        view(project / "app.json", url, page=first["pages"] + 1)


def test_view_when_a_key_is_twice_then_names_it(project: Path) -> None:
    url = write(project / "twice.json", '{"type": "object",\n"type": "string"}')

    reply = view(project / "app.json", url)

    assert reply["schema"] is None
    assert ".type is there twice in one object: see line 2." in reply["message"]


def test_view_when_the_program_is_missing_then_names_the_file_with_the_schema(
    project: Path, long_schema: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(core, "CORE_PATH", Path("no program"))

    reply = view(project / "app.json", long_schema, ".properties.port")

    assert not reply["success"]
    assert reply["schema_file"] == long_schema
    assert "has no program that reads files for" in reply["message"]


def test_view_when_a_part_ends_behind_what_is_read_at_once_then_does_not_cut_it(
    project: Path,
) -> None:
    # The program keeps up to 32 MB at once. The start of this part is in them, and its end is not
    part = {"start": 1, "long": "x" * 30_000_000}
    schema = {"title": "x" * 10_000_000, "part": part}
    url = write(project / "huge.json", json.dumps(schema, separators=(",", ":")))

    reply = view(project / "app.json", url, ".part")

    assert reply["schema"] is None
    assert ".part.long  string, 1x" in reply["outline"]


@pytest.mark.parametrize(
    ("text", "reason"),
    [
        pytest.param('["{}"]', "It is not a schema", id="a list"),
        pytest.param('"{}"', "It is not a schema", id="a text"),
        pytest.param('{{"a": "{}"}} 1', "Line 1 cannot be read", id="two values"),
        pytest.param('{{"a": "{}", b}}', "Line 1 cannot be read", id="broken"),
    ],
)
def test_view_when_a_huge_file_holds_no_schema_then_blames_the_file(
    project: Path, text: str, reason: str
) -> None:
    url = write(project / "huge.json", text.format("x" * 34_000_000))

    reply = view(project / "app.json", url)

    assert not reply["success"]
    assert f"cannot be shown: {reason}" in reply["message"]


@pytest.mark.asyncio
@pytest.mark.parametrize(("levels", "shown"), [(200, True), (1_100, False)])
async def test_view_when_a_short_schema_is_deep_then_the_server_can_reply(
    project: Path, levels: int, shown: bool
) -> None:
    value = "[" * levels + "]" * levels
    url = write(project / "deep.json", f'{{"default": {value}}}')
    request = {"file_path": str(project / "app.json"), "data_type": "schema"}

    async with Client(mcp) as client:
        result = await client.call_tool(
            "data", {**request, "schema_url": url, "key_path": ".default"}
        )
    reply = json.loads(result.content[0].text)

    assert (json.dumps(reply["schema"]) == value) is shown
    assert reply.get("outline", "").startswith(".default  list, 1x") is not shown


def test_view_when_the_file_does_not_exist_then_shows_the_schema_of_the_call(
    project: Path, long_schema: str
) -> None:
    short = {"title": "Short"}
    write(Path(long_schema).with_name("short.json"), json.dumps(short))

    reply = view(project / "contracts/new.json", "short.json")

    assert reply["schema"] == short
    assert reply["schema_info"].source == "call"


def test_view_when_the_schema_cannot_be_read_then_the_message_is_about_the_schema(
    project: Path,
) -> None:
    missing = (project / "no.json").as_uri()

    reply = view(project / "app.json", missing)

    assert not reply["success"]
    assert reply["message"].startswith(f"The schema {missing} cannot be shown: ")


def test_data_when_a_schema_is_named_for_an_outline_then_refuses(project: Path) -> None:
    with pytest.raises(ToolError, match="schema_url needs data_type 'schema'"):
        data(str(project / "app.json"), schema_url="https://a.example/web.json")
