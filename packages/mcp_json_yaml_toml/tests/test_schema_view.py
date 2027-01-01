"""Tests for the view of a schema."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
from fastmcp.exceptions import ToolError

from mcp_json_yaml_toml.server import data
from mcp_json_yaml_toml.tests.test_schema_choice import write

pytestmark = pytest.mark.integration

LONG = {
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


def view(path: Path, schema_url: str | None = None, key_path: str | None = None) -> Any:
    return data(str(path), key_path=key_path, data_type="schema", schema_url=schema_url)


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
    "key_path",
    [
        "properties.no",
        "properties.names.enum[9999]",
        "properties.names.enum.a",
        "title[0]",
        "a b",
    ],
)
def test_view_when_a_key_path_leads_to_nothing_then_says_so(
    project: Path, long_schema: str, key_path: str
) -> None:
    with pytest.raises(ToolError, match=r"nothing at|is not a key path"):
        view(project / "app.json", long_schema, key_path)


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
