"""Tests for which schema a file gets, and what a guessed one may do."""

from __future__ import annotations

import json
from typing import TYPE_CHECKING, Any

import httpx
import pytest
from fastmcp.exceptions import ToolError

from mcp_json_yaml_toml.schemas import SCHEMA_STORE_CATALOG_URL, SchemaManager
from mcp_json_yaml_toml.server import data, data_schema
from mcp_json_yaml_toml.tools.hook import check_changed_files

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path

    from pytest_mock import MockerFixture

pytestmark = pytest.mark.integration

# Each schema wants another type for "v", so an error shows which one was used
STORE = {
    "text": (["one.json", "one.yaml", "shared.json"], "string"),
    "number": (["shared.json"], "integer"),
    "part": (["**/parts/*/shared.json"], "boolean"),
}


def write_catalog(folder: Path, schemas: dict[str, tuple[list[str], str]]) -> Path:
    entries = []
    for name, (patterns, value_type) in schemas.items():
        schema = folder / f"{name}.schema.json"
        schema.write_text(
            json.dumps({"properties": {"v": {"type": value_type}}}), "utf-8"
        )
        entries.append({"name": name, "url": schema.as_uri(), "fileMatch": patterns})
    catalog = folder / "catalog.json"
    catalog.write_text(json.dumps({"schemas": entries}), "utf-8")
    return catalog


@pytest.fixture
def extensions(tmp_path: Path, mocker: MockerFixture) -> Path:
    folder = tmp_path / "extensions"
    folder.mkdir()
    module = "mcp_json_yaml_toml.schemas.ide_cache"
    mocker.patch(f"{module}.expand_ide_patterns", return_value=[folder])
    mocker.patch(
        f"{module}.get_ide_schema_index_path", return_value=tmp_path / "index.json"
    )
    return folder


@pytest.fixture(autouse=True)
def store(tmp_path: Path, extensions: Path, mocker: MockerFixture) -> Path:
    """Serve STORE as Schema Store, and return the folder of its schemas."""
    folder = tmp_path / "store"
    folder.mkdir()
    catalog = write_catalog(folder, STORE)
    served = {SCHEMA_STORE_CATALOG_URL: catalog.read_bytes()}
    mocker.patch(
        "httpx.HTTPTransport.handle_request",
        side_effect=lambda request: httpx.Response(
            200, content=served[str(request.url)]
        ),
    )
    manager = SchemaManager(cache_dir=tmp_path / "cache")
    for tool in ("data", "schema", "hook"):
        mocker.patch(f"mcp_json_yaml_toml.tools.{tool}.schema_manager", manager)
    return folder


def install_extension(folder: Path, version: str, *patterns: str) -> None:
    extension = folder / f"acme.tool-{version}"
    extension.mkdir()
    (extension / "tool.schema.json").write_text(
        '{"properties": {"v": {"type": "array"}}}', "utf-8"
    )
    rules = [{"fileMatch": name, "url": "./tool.schema.json"} for name in patterns]
    (extension / "package.json").write_text(
        json.dumps({
            "publisher": "acme",
            "name": "tool",
            "contributes": {"jsonValidation": rules},
        }),
        "utf-8",
    )


def write(path: Path, content: str) -> str:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, "utf-8")
    return str(path)


def hook_report(path: str) -> str:
    result: dict[str, Any] = json.loads(check_changed_files("/", file_path=path))
    return result["hookSpecificOutput"]["additionalContext"] if result else ""


@pytest.mark.parametrize(
    ("name", "before", "error"),
    [
        ("one.json", '{"v": "a"}', "$.v: 5 is not of type 'string'"),
        ("one.json", '{"v": 1}', "$.v: 5 is not of type 'string'"),
        (
            "one.yaml",
            "v: a\n---\nv: b\n",
            "document 1: Schema validation failed: $.v: 5 is not of type 'string'",
        ),
    ],
    ids=["fitted-before", "never-fitted", "several-documents"],
)
def test_edit_when_it_breaks_a_guessed_schema_then_is_made_and_lists_the_errors(
    tmp_path: Path, store: Path, name: str, before: str, error: str
) -> None:
    path = write(tmp_path / name, before)

    edited = data(path, "set", key_path="v", value="5")

    assert "5" in (tmp_path / name).read_text("utf-8")
    assert (store / "text.schema.json").as_uri() in edited["message"]
    assert "only a guess" in edited["message"]
    assert error in edited["message"]
    assert edited["schema_info"].guessed


def test_delete_when_a_guessed_schema_cannot_read_the_file_then_is_made(
    tmp_path: Path,
) -> None:
    path = write(tmp_path / "one.yaml", "? [a, b]\n: 1\nv: a\nw: b\n")

    edited = data(path, "delete", key_path="v")

    assert (tmp_path / "one.yaml").read_text("utf-8") == "? [a, b]\n: 1\nw: b\n"
    assert "Not validated" in edited["message"]


def test_edit_when_it_fits_a_guessed_schema_then_the_schema_is_marked_as_a_guess(
    tmp_path: Path,
) -> None:
    path = write(tmp_path / "one.json", '{"v": "a"}')

    edited = data(path, "set", key_path="v", value='"b"')

    assert edited["message"] is None
    assert edited["schema_info"].name == "text"
    assert edited["schema_info"].guessed


def test_validate_and_hook_when_a_guessed_schema_is_broken_then_call_it_a_guess(
    tmp_path: Path,
) -> None:
    path = write(tmp_path / "one.json", '{"v": 5}')

    validated = data_schema("validate", path)

    assert validated["schema_info"].guessed
    for text in (validated["schema_message"], hook_report(path)):
        assert "5 is not of type 'string'" in text
        assert "only a guess" in text


def in_the_file(tmp_path: Path, schema: str) -> None:
    write(tmp_path / "one.json", json.dumps({"$schema": schema, "v": 1}))


def associated(tmp_path: Path, schema: str) -> None:
    data_schema("associate", str(tmp_path / "one.json"), schema_url=schema)


def in_an_added_catalog(tmp_path: Path, _schema: str) -> None:
    folder = tmp_path / "mine"
    folder.mkdir()
    catalog = write_catalog(folder, {"mine": (["one.json"], "integer")})
    data_schema("add_catalog", name="mine", uri=str(catalog))


@pytest.mark.parametrize("choose", [in_the_file, associated, in_an_added_catalog])
def test_edit_when_it_breaks_a_chosen_schema_then_is_refused(
    tmp_path: Path, extensions: Path, store: Path, choose: Callable[[Path, str], None]
) -> None:
    """The guesses for the same name, which want other types, do not count."""
    install_extension(extensions, "1.0.0", "one.json")
    path = write(tmp_path / "one.json", '{"v": 1}')
    choose(tmp_path, (store / "number.schema.json").as_uri())
    before = (tmp_path / "one.json").read_text("utf-8")

    with pytest.raises(ToolError, match="'a' is not of type 'integer'"):
        data(path, "set", key_path="v", value='"a"')
    assert (tmp_path / "one.json").read_text("utf-8") == before

    assert data(path, "set", key_path="v", value="2")["message"] is None
    assert data_schema("validate", path)["schema_validated"]


def test_schema_url_when_given_then_decides_for_that_call_only(
    tmp_path: Path, store: Path
) -> None:
    path = write(tmp_path / "shared.json", '{"v": 1, "w": 1}')
    text, number = (
        (store / f"{name}.schema.json").as_uri() for name in ("text", "number")
    )

    with pytest.raises(ToolError, match="'a' is not of type 'integer'"):
        data(path, "set", key_path="v", value='"a"', schema_url=number)
    with pytest.raises(ToolError, match="1 is not of type 'string'"):
        data(path, "delete", key_path="w", schema_url=text)
    assert data_schema("validate", path, schema_url=number)["schema_validated"]
    wrong = data_schema("validate", path, schema_url=text)
    assert wrong["schema_message"].endswith("1 is not of type 'string'")

    assert "Not validated" in data(path, "set", key_path="v", value='"a"')["message"]


def test_validate_when_given_a_schema_url_and_a_path_then_refuses_to_choose(
    tmp_path: Path, store: Path
) -> None:
    path = write(tmp_path / "one.json", '{"v": 1}')
    schema = store / "number.schema.json"

    with pytest.raises(ToolError, match="not both"):
        data_schema(
            "validate", path, schema_path=str(schema), schema_url=schema.as_uri()
        )


def test_file_when_several_schemas_fit_equally_then_each_reply_lists_them_unused(
    tmp_path: Path, store: Path
) -> None:
    path = write(tmp_path / "shared.json", '{"v": 1}')

    edited = data(path, "set", key_path="v", value="[]")
    validated = data_schema("validate", path)
    schema = data(path, "get", data_type="schema")

    assert json.loads((tmp_path / "shared.json").read_text("utf-8")) == {"v": []}
    assert edited["schema_info"] is None
    assert not validated["schema_validated"]
    assert not schema["success"]
    for text in (
        edited["message"],
        validated["schema_message"],
        schema["message"],
        hook_report(path),
    ):
        for name in ("text", "number"):
            assert f"{name} ({(store / f'{name}.schema.json').as_uri()})" in text
        assert "schema_url" in text
        assert 'action="associate"' in text


def test_file_when_a_pattern_also_names_its_folder_then_that_schema_wins(
    tmp_path: Path, extensions: Path
) -> None:
    install_extension(extensions, "1.0.0", "shared.json")
    path = write(tmp_path / "parts/lamp/shared.json", '{"v": 5}')

    result = data_schema("validate", path)

    assert "5 is not of type 'boolean'" in result["schema_message"]


def test_file_when_an_extension_and_the_store_fit_equally_then_lists_both_once(
    tmp_path: Path, extensions: Path
) -> None:
    install_extension(extensions, "1.0.0", "one.json")
    install_extension(extensions, "1.1.0", "one.json")
    path = write(tmp_path / "one.json", '{"v": 5}')

    message = data_schema("validate", path)["schema_message"]

    assert message.startswith("2 schemas fit")
    assert "acme.tool (" in message
    assert "text (" in message


def test_file_when_an_extension_has_one_schema_for_several_names_then_each_gets_it(
    tmp_path: Path, extensions: Path
) -> None:
    install_extension(extensions, "1.0.0", "a.json", "b.json")
    install_extension(extensions, "1.1.0", "a.json", "c.json")

    for name in ("a.json", "b.json", "c.json"):
        path = write(tmp_path / name, '{"v": []}')
        message = data(path, "set", key_path="v", value="1").model_dump()["message"]
        assert "1 is not of type 'array'" in message


def test_file_when_an_added_catalog_has_several_that_fit_equally_then_lists_them(
    tmp_path: Path,
) -> None:
    folder = tmp_path / "mine"
    folder.mkdir()
    catalog = write_catalog(
        folder, {"new": (["one.json"], "integer"), "old": (["one.json"], "array")}
    )
    data_schema("add_catalog", name="mine", uri=str(catalog))
    path = write(tmp_path / "one.json", '{"v": 1}')

    message = data(path, "set", key_path="v", value='"a"')["message"]

    assert message.startswith("Not validated: 2 schemas fit")
    assert "new (" in message
    assert "old (" in message


def test_file_when_two_addresses_serve_the_same_schema_then_it_counts_once(
    tmp_path: Path,
) -> None:
    entries = [
        {"name": host, "url": f"https://{host}/a.json", "fileMatch": ["one.json"]}
        for host in ("json.schemastore.org", "www.schemastore.org")
    ]
    catalog = write(tmp_path / "mine.json", json.dumps({"schemas": entries}))
    manager = SchemaManager(cache_dir=tmp_path / "cache")
    manager.add_custom_catalog("mine", catalog)

    assert len(manager.find_schemas(tmp_path / "one.json")) == 1
