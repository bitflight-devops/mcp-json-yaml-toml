"""Tests for the new versions of saved schemas that a person or an agent asks for."""

from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

import httpx
import pytest

from mcp_json_yaml_toml.schemas.manager import ADDRESS, download_path
from mcp_json_yaml_toml.server import data_schema
from mcp_json_yaml_toml.tests.test_git_files import (
    catalog,
    entry,
    id_is,
    in_the_file,
    start_manager,
    validate,
)
from mcp_json_yaml_toml.tests.test_schema_choice import write

if TYPE_CHECKING:
    from pathlib import Path

    from pytest_mock import MockerFixture

    from mcp_json_yaml_toml.schemas import SchemaManager

pytestmark = pytest.mark.integration

ORDER = "https://schemas.example.com/order.json"
RETURN = "https://schemas.example.com/return.json"
LIST = "https://schemas.example.com/catalog.json"
NAME = "data/orders/a.json"
SECRET = "hunter2"


@dataclass
class Web:
    """What the web has at each address, and which addresses were asked for."""

    texts: dict[str, str] = field(default_factory=dict)
    asked: list[str] = field(default_factory=list)

    def answer(self, request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        self.asked.append(url)
        text = self.texts.get(url)
        return httpx.Response(404 if text is None else 200, text=text or "")


@pytest.fixture(autouse=True)
def manager(tmp_path: Path, extensions: Path, mocker: MockerFixture) -> SchemaManager:
    manager = start_manager(tmp_path, mocker)
    # It gets the schemas that another one links to
    module = "mcp_json_yaml_toml.services.schema_validation"
    mocker.patch(f"{module}.schema_manager", manager)
    return manager


@pytest.fixture(autouse=True)
def web(mocker: MockerFixture) -> Web:
    """Let the web have only what a test puts here."""
    web = Web()
    mocker.patch("httpx.HTTPTransport.handle_request", side_effect=web.answer)
    return web


@pytest.fixture
def shop(tmp_path: Path) -> Path:
    """Make a repository with a file that names no schema."""
    shop = tmp_path / "shop"
    (shop / ".git").mkdir(parents=True)
    write(shop / NAME, '{"id": 7}')
    return shop


def refresh() -> dict[str, Any]:
    result: dict[str, Any] = data_schema("refresh")
    return result


def breaks(value_type: str) -> str:
    return f"$.id: 7 is not of type '{value_type}'"


def add_list(url: str = LIST) -> dict[str, Any]:
    return data_schema("add_catalog", name="acme", uri=url)


def test_refresh_when_a_schema_changed_then_the_next_check_uses_the_new_one(
    shop: Path, web: Web, manager: SchemaManager
) -> None:
    web.texts[ORDER] = id_is("string")
    in_the_file(shop, ORDER)
    web.texts[ORDER] = id_is("boolean")
    before = validate(shop)

    reply = refresh()

    assert before["schema_message"] == breaks("string")
    assert reply == {
        "success": True,
        "action": "refresh",
        "new": {ORDER: str(download_path(manager.cache_dir, ORDER))},
        "unchanged": 0,
    }
    assert validate(shop)["schema_message"] == breaks("boolean")


def test_refresh_when_a_linked_schema_changed_then_it_is_new_too(
    shop: Path, web: Web
) -> None:
    linked = "https://schemas.example.com/id.json"
    web.texts[ORDER] = json.dumps({"properties": {"id": {"$ref": linked}}})
    web.texts[linked] = '{"type": "string"}'
    in_the_file(shop, ORDER)
    web.texts[linked] = '{"type": "boolean"}'

    reply = refresh()

    assert list(reply["new"]) == [linked]
    assert reply["unchanged"] == 1
    assert validate(shop)["schema_message"] == breaks("boolean")


def test_refresh_when_a_list_changed_then_its_new_entry_counts(
    shop: Path, web: Web
) -> None:
    web.texts[LIST] = catalog()
    web.texts[ORDER] = id_is("string")
    add_list()
    before = validate(shop)
    web.texts[LIST] = catalog(entry("Order", ORDER, "a.json"))

    reply = refresh()

    assert "schema_info" not in before
    assert list(reply["new"]) == [LIST]
    assert validate(shop)["schema_message"] == breaks("string")


def test_refresh_when_nothing_changed_then_new_is_empty(shop: Path, web: Web) -> None:
    web.texts |= {ORDER: id_is("string"), LIST: catalog()}
    in_the_file(shop, ORDER)
    add_list()
    web.asked.clear()

    reply = refresh()

    assert reply == {"success": True, "action": "refresh", "new": {}, "unchanged": 2}
    assert sorted(web.asked) == [LIST, ORDER]


def test_refresh_when_one_address_fails_then_its_copy_stays_and_the_others_are_new(
    shop: Path, web: Web, manager: SchemaManager
) -> None:
    web.texts |= {ORDER: id_is("string"), RETURN: id_is("string")}
    in_the_file(shop, RETURN)
    in_the_file(shop, ORDER)
    del web.texts[ORDER]
    web.texts[RETURN] = id_is("boolean")
    saved = download_path(manager.cache_dir, ORDER)

    reply = refresh()

    assert reply["success"] is False
    assert list(reply["new"]) == [RETURN]
    assert reply["unchanged"] == 0
    assert reply["not_fetched"] == {
        ORDER: f"the server answered HTTP 404. This one stays: {saved}"
    }
    assert validate(shop)["schema_message"] == breaks("string")


@pytest.mark.parametrize(
    "answer", ["{}", '{"message": "login required"}', id_is("string")]
)
def test_refresh_when_a_list_answers_with_something_else_then_the_saved_list_stays(
    shop: Path, web: Web, answer: str
) -> None:
    web.texts[LIST] = catalog(entry("Order", ORDER, "a.json"))
    web.texts[ORDER] = id_is("string")
    add_list()
    validate(shop)
    web.texts[LIST] = answer

    reply = refresh()

    assert list(reply["not_fetched"]) == [LIST]
    assert "the server did not send a list of schemas" in reply["not_fetched"][LIST]
    assert validate(shop)["schema_message"] == breaks("string")


def test_refresh_when_a_saved_copy_is_damaged_then_it_is_replaced(
    shop: Path, web: Web, manager: SchemaManager
) -> None:
    web.texts[ORDER] = id_is("string")
    in_the_file(shop, ORDER)
    saved = download_path(manager.cache_dir, ORDER)
    saved.write_text('{"prop', "utf-8")

    reply = refresh()

    assert list(reply["new"]) == [ORDER]
    assert json.loads(saved.read_text("utf-8")) == json.loads(web.texts[ORDER])


@pytest.mark.parametrize(
    ("address", "shown"),
    [
        (f"https://user:{SECRET}@c.example/c.json", "https://...@c.example/c.json"),
        (f"https://c.example/c.json?token={SECRET}", "https://c.example/c.json?..."),
    ],
)
def test_refresh_when_an_address_holds_a_token_then_the_reply_hides_it(
    web: Web, address: str, shown: str
) -> None:
    web.texts[address] = catalog()
    add_list(address)
    web.texts[address] = catalog(entry("Order", ORDER, "a.json"))
    web.asked.clear()

    new = refresh()
    del web.texts[address]
    gone = refresh()

    assert list(new["new"]) == list(gone["not_fetched"]) == [shown]
    assert web.asked == [address, address]
    assert SECRET not in str([new, gone])


def test_refresh_when_only_the_hidden_part_differs_then_each_address_is_named(
    web: Web, manager: SchemaManager
) -> None:
    addresses = [f"https://c.example/c.json?team={team}" for team in ("a", "b")]
    for address in addresses:
        web.texts[address] = catalog()
        data_schema("add_catalog", name=address[-1], uri=address)
        web.texts[address] = catalog(entry("Order", ORDER, "a.json"))

    reply = refresh()

    for address in addresses:
        saved = download_path(manager.cache_dir, address)
        assert str(saved) in reply["new"]["https://c.example/c.json?..."]
    assert reply["unchanged"] == 0


def test_refresh_when_this_computer_cannot_save_then_nothing_is_called_new(
    shop: Path, web: Web, monkeypatch: pytest.MonkeyPatch
) -> None:
    web.texts[ORDER] = id_is("string")
    in_the_file(shop, ORDER)
    web.texts[ORDER] = id_is("boolean")

    def refuse(_: object) -> None:
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(os, "fsync", refuse)

    reply = refresh()

    assert reply["new"] == {}
    assert "could not" in reply["not_fetched"][ORDER]
    assert "No space left on device" in reply["not_fetched"][ORDER]
    assert validate(shop)["schema_message"] == breaks("string")


def test_refresh_when_it_ends_then_the_saved_settings_are_the_same(
    shop: Path, web: Web, manager: SchemaManager
) -> None:
    web.texts[LIST] = catalog()
    add_list()
    data_schema("associate", str(shop / NAME), schema_url=ORDER)
    data_schema("add_dir", path=str(shop))
    data_schema("scan", search_paths=[str(shop.parent)])
    settings = manager.config_path.read_bytes()
    web.asked.clear()

    reply = refresh()

    assert reply == {"success": True, "action": "refresh", "new": {}, "unchanged": 1}
    assert web.asked == [LIST]
    assert manager.config_path.read_bytes() == settings


def test_refresh_when_the_copy_of_a_dead_address_was_deleted_then_it_is_not_asked(
    shop: Path, web: Web, manager: SchemaManager
) -> None:
    web.texts[ORDER] = id_is("string")
    in_the_file(shop, ORDER)
    del web.texts[ORDER]
    saved = download_path(manager.cache_dir, ORDER)
    assert str(saved) in refresh()["not_fetched"][ORDER]
    web.asked.clear()

    saved.unlink()
    reply = refresh()

    assert reply == {"success": True, "action": "refresh", "new": {}, "unchanged": 0}
    assert web.asked == []


def test_refresh_when_a_saved_copy_cannot_be_read_then_it_is_named_and_others_are_new(
    shop: Path, web: Web, manager: SchemaManager
) -> None:
    web.texts |= {ORDER: id_is("string"), RETURN: id_is("string")}
    in_the_file(shop, ORDER)
    in_the_file(shop, RETURN)
    web.texts[ORDER] = id_is("boolean")
    unreadable = download_path(manager.cache_dir, RETURN)
    unreadable.unlink()
    unreadable.mkdir()

    reply = refresh()

    assert list(reply["new"]) == [ORDER]
    assert str(unreadable) in str(reply["not_fetched"])


def test_download_when_it_ends_halfway_then_no_schema_is_saved_without_its_address(
    shop: Path, web: Web, manager: SchemaManager, monkeypatch: pytest.MonkeyPatch
) -> None:
    web.texts[ORDER] = id_is("string")
    to_disk = os.fsync
    written = []

    def write_one_file(file: Any) -> None:
        written.append(file)
        if len(written) > 1:
            raise OSError(28, "No space left on device")
        to_disk(file)

    monkeypatch.setattr(os, "fsync", write_one_file)

    result = in_the_file(shop, ORDER)

    assert result["schema_message"] == breaks("string")
    assert len(written) == 2
    saved = download_path(manager.cache_dir, ORDER)
    assert saved.with_suffix(ADDRESS).exists()
    assert not saved.exists()


@pytest.mark.e2e
@pytest.mark.skipif(os.name == "nt", reason="Windows has no such permissions")
def test_address_when_it_is_saved_then_only_its_owner_can_read_it(
    web: Web, manager: SchemaManager
) -> None:
    address = f"https://c.example/c.json?token={SECRET}"
    web.texts[address] = catalog()
    umask = os.umask(0o022)
    try:
        add_list(address)
        refresh()
    finally:
        os.umask(umask)

    holders = [f for f in manager.cache_dir.iterdir() if SECRET in f.read_text("utf-8")]

    saved = download_path(manager.cache_dir, address).with_suffix(ADDRESS)
    assert sorted(holders) == sorted([manager.config_path, saved])
    assert saved.stat().st_mode & 0o077 == 0
