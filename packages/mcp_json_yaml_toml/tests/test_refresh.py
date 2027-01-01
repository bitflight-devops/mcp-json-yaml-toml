"""Tests for the new versions of saved schemas that a person or an agent asks for."""

from __future__ import annotations

import json
import os
import subprocess
import tempfile
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from types import SimpleNamespace
from typing import TYPE_CHECKING, Any

import httpx
import pytest

from mcp_json_yaml_toml.refresh import refresh_schemas
from mcp_json_yaml_toml.schemas import git_files
from mcp_json_yaml_toml.schemas.config_file import IN_USE_SECONDS
from mcp_json_yaml_toml.schemas.git_files import GitFiles
from mcp_json_yaml_toml.schemas.manager import ADDRESS, download_path
from mcp_json_yaml_toml.server import data_schema
from mcp_json_yaml_toml.tests.mcp_protocol_client import server_command
from mcp_json_yaml_toml.tests.test_e2e_check import run
from mcp_json_yaml_toml.tests.test_git_files import (
    HOLD,
    HOST,
    NO_ANSWER,
    ORDERS,
    SETTINGS,
    GitHost,
    catalog,
    entry,
    extend,
    id_is,
    in_the_call,
    in_the_file,
    start_host,
    start_manager,
    validate,
)
from mcp_json_yaml_toml.tests.test_schema_choice import write

if TYPE_CHECKING:
    from collections.abc import Callable, Generator

    from pytest_mock import MockerFixture

    from mcp_json_yaml_toml.schemas import SchemaManager
    from mcp_json_yaml_toml.tests.mcp_protocol_client import MCPClient

pytestmark = pytest.mark.integration

ORDER = "https://schemas.example.com/order.json"
RETURN = "https://schemas.example.com/return.json"
LIST = "https://schemas.example.com/catalog.json"
NAME = "data/orders/a.json"
SECRET = "hunter2"

V2 = f"git+{HOST}/orders.git#v2"
SCHEMA = "contracts/order.schema.json"


@dataclass
class Web:
    """What the web has at each address, what comes before an answer, and what was asked."""

    texts: dict[str, str] = field(default_factory=dict)
    first: dict[str, Callable[[], object]] = field(default_factory=dict)
    asked: list[str] = field(default_factory=list)

    def answer(self, request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        self.asked.append(url)
        if url in self.first:
            self.first[url]()
        text = self.texts.get(url)
        return httpx.Response(404 if text is None else 200, text=text or "")


@pytest.fixture(autouse=True)
def manager(tmp_path: Path, extensions: Path, mocker: MockerFixture) -> SchemaManager:
    manager = start_manager(tmp_path, mocker)
    # The second one gets the schemas that another schema links to
    for user in ("refresh", "services.schema_validation"):
        mocker.patch(f"mcp_json_yaml_toml.{user}.schema_manager", manager)
    return manager


@pytest.fixture(autouse=True)
def host(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> GitHost:
    return start_host(tmp_path, monkeypatch)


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


def test_add_catalog_when_a_saved_list_cannot_be_loaded_again_then_the_saved_one_counts(
    shop: Path, web: Web
) -> None:
    web.texts |= {
        LIST: catalog(entry("Order", ORDER, "a.json")),
        ORDER: id_is("string"),
    }
    add_list()
    validate(shop)
    del web.texts[LIST]
    web.asked.clear()

    add_list()

    assert web.asked == [LIST]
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
    web: Web, capsys: pytest.CaptureFixture[str], address: str, shown: str
) -> None:
    web.texts[address] = catalog()
    add_list(address)
    web.texts[address] = catalog(entry("Order", ORDER, "a.json"))
    web.asked.clear()

    new = refresh()
    del web.texts[address]
    gone = refresh()
    refresh_schemas()
    printed = capsys.readouterr().out

    assert list(new["new"]) == list(gone["not_fetched"]) == [shown]
    assert f"Could not be fetched: {shown}: " in printed
    assert web.asked == [address] * 3
    assert SECRET not in str([new, gone, printed])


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


@pytest.mark.parametrize("ending", [".json", ADDRESS])
def test_refresh_when_a_saved_file_cannot_be_read_then_it_is_named_and_others_are_new(
    shop: Path, web: Web, manager: SchemaManager, ending: str
) -> None:
    web.texts |= {ORDER: id_is("string"), RETURN: id_is("string")}
    in_the_file(shop, ORDER)
    in_the_file(shop, RETURN)
    web.texts[ORDER] = id_is("boolean")
    unreadable = download_path(manager.cache_dir, RETURN).with_suffix(ending)
    unreadable.unlink()
    unreadable.mkdir()

    reply = refresh()

    assert list(reply["new"]) == [ORDER]
    assert str(unreadable) in str(reply["not_fetched"])


def test_refresh_when_a_saved_address_is_damaged_then_it_is_named_and_others_are_new(
    shop: Path, web: Web, manager: SchemaManager
) -> None:
    web.texts |= {ORDER: id_is("string"), RETURN: id_is("string")}
    in_the_file(shop, ORDER)
    in_the_file(shop, RETURN)
    web.texts[ORDER] = id_is("boolean")
    damaged = download_path(manager.cache_dir, RETURN).with_suffix(ADDRESS)
    damaged.write_bytes(b"\xff\xfe\x00")

    reply = refresh()

    assert list(reply["new"]) == [ORDER]
    assert str(damaged) in str(reply["not_fetched"])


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


def test_refresh_when_a_tag_moved_within_the_hour_then_the_server_is_asked(
    host: GitHost, shop: Path
) -> None:
    old = host.publish("orders", ORDERS, "v2")
    extend(shop, V2)
    validate(shop)
    new = host.publish("orders", {SCHEMA: id_is("boolean")}, "v2")
    before = validate(shop)

    reply = refresh()

    assert before["schema_message"] == breaks("string")
    assert reply == {
        "success": True,
        "action": "refresh",
        "new": {V2: f"commit {new}, before commit {old}"},
        "unchanged": 0,
    }
    after = validate(shop)
    assert after["schema_message"] == breaks("boolean")
    assert f"orders.git#{new}:" in after["schema_info"]["url"]


def test_refresh_when_it_follows_another_then_a_tag_that_moved_since_is_new(
    host: GitHost, shop: Path
) -> None:
    host.publish("orders", ORDERS, "v2")
    extend(shop, V2)
    validate(shop)
    host.publish("orders", {SCHEMA: id_is("boolean")}, "v2")
    refresh()
    new = host.publish("orders", {SCHEMA: id_is("null")}, "v2")

    reply = refresh()

    assert new in reply["new"][V2]
    assert validate(shop)["schema_message"] == breaks("null")
    assert refresh()["unchanged"] == 1


def test_refresh_when_a_repository_failed_a_moment_ago_then_it_is_asked_again(
    host: GitHost, shop: Path, web: Web
) -> None:
    host.publish("orders", ORDERS, "v2")
    web.texts[ORDER] = id_is("string")
    extend(shop, V2)
    validate(shop)
    in_the_call(shop, ORDER)
    host.rename("orders", "gone")
    web.texts.clear()
    failed = refresh()
    host.rename("gone", "orders")
    new = host.publish("orders", {SCHEMA: id_is("boolean")}, "v2")
    web.texts[ORDER] = id_is("boolean")

    reply = refresh()

    assert sorted(failed["not_fetched"]) == [V2, ORDER]
    assert sorted(reply["new"]) == [V2, ORDER]
    assert new in reply["new"][V2]


def test_refresh_when_a_repository_is_gone_then_its_commit_stays_and_is_named(
    host: GitHost, shop: Path
) -> None:
    saved = host.publish("orders", ORDERS, "v2")
    extend(shop, V2)
    validate(shop)
    host.rename("orders", "gone")

    reply = refresh()

    assert reply["success"] is False
    reason, stays = reply["not_fetched"][V2].split(". This one stays: ")
    assert reason.startswith("fatal: ")
    assert "minute" not in reason
    assert stays.startswith(f"commit {saved}")
    assert validate(shop)["schema_message"] == breaks("string")


def test_refresh_when_the_named_file_of_a_dead_repository_is_deleted_then_it_is_not_asked(
    host: GitHost, shop: Path
) -> None:
    saved = host.publish("orders", ORDERS, "v2")
    extend(shop, V2)
    validate(shop)
    host.rename("orders", "gone")
    named = refresh()["not_fetched"][V2].partition(f"commit {saved} in ")[2]

    Path(named).unlink()

    assert refresh()["unchanged"] == 0


def test_refresh_when_an_address_has_a_commit_id_then_no_server_is_asked(
    host: GitHost, shop: Path
) -> None:
    commit = host.publish("orders", ORDERS)
    extend(shop, f"git+{HOST}/orders.git#{commit}")
    validate(shop)
    asked = host.was_asked_for("orders")

    reply = refresh()

    assert asked
    assert host.was_asked_for("orders") == asked
    assert reply == {"success": True, "action": "refresh", "new": {}, "unchanged": 0}


@pytest.mark.e2e
def test_refresh_when_folders_are_beside_the_saved_addresses_then_it_waits_for_none(
    host: GitHost, shop: Path
) -> None:
    commit = host.publish("orders", ORDERS)
    in_the_call(shop, f"git+{HOST}/orders.git#{commit}:{SCHEMA}")
    started = time.monotonic()

    refresh()

    # Windows refuses to read a folder with the error of a file that is in use
    assert time.monotonic() - started < IN_USE_SECONDS


def test_refresh_when_the_network_ends_after_it_then_a_check_has_all_files_of_the_new_commit(
    host: GitHost, shop: Path
) -> None:
    host.publish("orders", ORDERS, "v2")
    extend(shop, V2)
    validate(shop)
    changed = {
        ".schemas/catalog.json": catalog(entry("Order", f"../{SCHEMA}", "**/a.json")),
        SCHEMA: id_is("boolean"),
    }
    new = host.publish("orders", changed, "v2")
    refresh()
    host.rename("orders", "gone")

    after = validate(shop)

    assert after["schema_message"] == breaks("boolean")
    assert after["schema_info"]["pattern"] == "**/a.json"
    assert f"orders.git#{new}:" in after["schema_info"]["url"]


def test_refresh_when_two_tags_lead_to_one_commit_then_each_is_asked(
    host: GitHost, shop: Path
) -> None:
    both = host.publish("orders", ORDERS, "v2", "v3")
    for tag in ("v2", "v3"):
        in_the_call(shop, f"git+{HOST}/orders.git#{tag}:{SCHEMA}")
    new = host.publish("orders", {SCHEMA: id_is("boolean")}, "v3")

    reply = refresh()

    about = f"commit {new}, before commit {both}"
    assert reply["new"] == {f"git+{HOST}/orders.git#v3": about}
    assert reply["unchanged"] == 1


def test_refresh_when_a_tag_has_marks_of_an_address_then_it_is_asked_for(
    host: GitHost, shop: Path
) -> None:
    host.publish("orders", ORDERS, "fix/#12")
    address = f"git+{HOST}/orders.git#fix/%2312"
    in_the_call(shop, f"{address}:{SCHEMA}")
    new = host.publish("orders", {SCHEMA: id_is("boolean")}, "fix/#12")

    assert new in refresh()["new"][address]


@pytest.fixture
def read_only(
    manager: SchemaManager, monkeypatch: pytest.MonkeyPatch
) -> Callable[[bool], None]:
    """Let nothing be written to the saved files of Git, until the next call."""
    make_folder = tempfile.TemporaryDirectory
    state = {"read_only": False}

    def refuse_the_cache(**options: Any) -> tempfile.TemporaryDirectory[str]:
        place = str(options.get("dir", ""))
        if state["read_only"] and place.startswith(str(manager.cache_dir)):
            raise OSError(30, "Read-only file system")
        return make_folder(**options)

    monkeypatch.setattr(tempfile, "TemporaryDirectory", refuse_the_cache)
    return lambda is_on: state.update(read_only=is_on)


def test_refresh_when_the_commits_cannot_be_saved_then_no_temporary_folder_counts(
    host: GitHost, shop: Path, manager: SchemaManager, read_only: Callable[[bool], None]
) -> None:
    saved = host.publish("orders", ORDERS, "v2")
    extend(shop, V2)
    validate(shop)
    new = host.publish("orders", {SCHEMA: id_is("boolean")}, "v2")
    read_only(True)
    manager.git_files = GitFiles(manager.git_files.cache)
    in_the_session = validate(shop)

    refused = refresh()
    read_only(False)
    reply = refresh()

    assert refused["new"] == {}
    assert "Read-only file system" in refused["not_fetched"][V2]
    assert f"This one stays: commit {saved}" in refused["not_fetched"][V2]
    assert saved in in_the_session["schema_info"]["url"]
    assert new in reply["new"][V2]
    assert new in validate(shop)["schema_info"]["url"]


def test_refresh_when_a_server_is_silent_then_the_reply_comes_in_time_and_names_it(
    host: GitHost,
    shop: Path,
    web: Web,
    manager: SchemaManager,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    web.texts |= {ORDER: id_is("string"), RETURN: id_is("string")}
    host.publish("orders", ORDERS, "v2")
    for address in (ORDER, RETURN, f"{V2}:{SCHEMA}"):
        in_the_call(shop, address)
    web.texts |= {ORDER: id_is("boolean"), RETURN: id_is("boolean")}
    answers = threading.Event()
    web.first[ORDER] = lambda: answers.wait(20)
    write(host.settings, f"{SETTINGS}{NO_ANSWER}")
    monkeypatch.setattr("mcp_json_yaml_toml.tools.schema.CALL_SECONDS", 2)
    started = time.monotonic()

    reply = refresh()

    assert time.monotonic() - started < 4
    assert list(reply["new"]) == [RETURN]
    assert list(reply["not_fetched"]) == [V2, ORDER]
    for why in reply["not_fetched"].values():
        assert why.startswith("the server took too long. This one stays: ")
    # An answer after the reply is not saved, and so the next reply calls it new
    saved = download_path(manager.cache_dir, ORDER)
    before = saved.read_bytes()
    answers.set()
    for thread in threading.enumerate():
        if thread.name.startswith("ThreadPoolExecutor"):
            thread.join(20)
    assert saved.read_bytes() == before


def test_refresh_when_the_time_ended_then_the_next_one_starts_with_the_rest(
    shop: Path, web: Web, manager: SchemaManager, monkeypatch: pytest.MonkeyPatch
) -> None:
    hours = {name: f"https://schemas.example.com/{name}.json" for name in "cab"}
    for ago, url in zip((3, 2, 1), hours.values(), strict=True):
        web.texts[url] = id_is("string")
        in_the_call(shop, url)
        web.texts[url] = id_is("boolean")
        then = time.time() - ago * 3600
        os.utime(download_path(manager.cache_dir, url), (then, then))
    first, second, third = hours.values()
    monkeypatch.setattr("mcp_json_yaml_toml.schemas.refresh.MAX_FETCHES", 1)
    clock = "mcp_json_yaml_toml.schemas.refresh.time"
    later_on = SimpleNamespace(monotonic=lambda: time.monotonic() + 60)
    web.first[second] = lambda: monkeypatch.setattr(clock, later_on)
    web.asked.clear()

    reply = refresh()
    monkeypatch.setattr(clock, time)
    web.first.clear()
    later = refresh()

    assert list(reply["new"]) == [first]
    assert list(reply["not_fetched"]) == [second, third]
    assert "before the server was asked" in reply["not_fetched"][third]
    assert web.asked == [first, second, second, third, first]
    assert sorted(later["new"]) == [second, third]


def test_refresh_when_two_run_at_once_then_both_name_the_new_one(
    host: GitHost, shop: Path, web: Web, monkeypatch: pytest.MonkeyPatch
) -> None:
    web.texts[ORDER] = id_is("string")
    host.publish("orders", ORDERS, "v2")
    for address in (ORDER, f"{V2}:{SCHEMA}"):
        in_the_call(shop, address)
    web.texts[ORDER] = id_is("boolean")
    new = host.publish("orders", {SCHEMA: id_is("boolean")}, "v2")
    web.first[ORDER] = threading.Barrier(2, timeout=10).wait
    both_ask = threading.Barrier(2, timeout=10)
    fetch = git_files.fetch

    def fetch_together(*args: Any) -> str:
        both_ask.wait()
        return fetch(*args)

    monkeypatch.setattr(git_files, "fetch", fetch_together)

    with ThreadPoolExecutor() as both:
        replies = list(both.map(lambda _: refresh(), range(2)))

    assert replies[0] == replies[1]
    assert list(replies[0]["new"]) == [V2, ORDER]
    assert new in replies[0]["new"][V2]
    assert in_the_call(shop, ORDER)["schema_message"] == breaks("boolean")


def test_check_when_a_refresh_is_under_way_then_the_saved_schema_counts(
    shop: Path, web: Web
) -> None:
    web.texts[ORDER] = id_is("string")
    in_the_file(shop, ORDER)
    web.texts[ORDER] = id_is("boolean")
    messages = []
    web.first[ORDER] = lambda: messages.append(validate(shop)["schema_message"])

    refresh()

    assert messages == [breaks("string")]
    assert validate(shop)["schema_message"] == breaks("boolean")


def test_command_refresh_when_something_is_new_then_it_says_what(
    host: GitHost,
    shop: Path,
    web: Web,
    manager: SchemaManager,
    capsys: pytest.CaptureFixture[str],
) -> None:
    web.texts |= {ORDER: id_is("string"), RETURN: id_is("string")}
    old = host.publish("orders", ORDERS, "v2")
    for address in (ORDER, RETURN, f"{V2}:{SCHEMA}"):
        in_the_call(shop, address)
    web.texts[ORDER] = id_is("boolean")
    new = host.publish("orders", {SCHEMA: id_is("boolean")}, "v2")

    exit_codes = [refresh_schemas(), refresh_schemas()]

    assert exit_codes == [0, 0]
    assert capsys.readouterr().out.splitlines() == [
        f"New: {V2}: commit {new}, before commit {old}",
        f"New: {ORDER}: {download_path(manager.cache_dir, ORDER)}",
        "3 saved addresses: 2 new, 1 unchanged.",
        "3 saved addresses: 3 unchanged.",
    ]


def test_command_refresh_when_an_address_fails_then_the_exit_code_is_1(
    shop: Path, web: Web, manager: SchemaManager, capsys: pytest.CaptureFixture[str]
) -> None:
    web.texts |= {ORDER: id_is("string"), RETURN: id_is("string")}
    for address in (ORDER, RETURN):
        in_the_call(shop, address)
    del web.texts[ORDER]
    web.texts[RETURN] = id_is("boolean")
    saved = {url: download_path(manager.cache_dir, url) for url in (ORDER, RETURN)}

    exit_code = refresh_schemas()

    assert exit_code == 1
    assert capsys.readouterr().out.splitlines() == [
        f"New: {RETURN}: {saved[RETURN]}",
        (
            f"Could not be fetched: {ORDER}: the server answered HTTP 404. This one stays: "
            f"{saved[ORDER]}"
        ),
        "2 saved addresses: 1 new, 1 not fetched.",
    ]


def test_command_refresh_when_nothing_is_saved_then_it_says_so(
    web: Web, capsys: pytest.CaptureFixture[str]
) -> None:
    assert refresh_schemas() == 0
    assert capsys.readouterr().out == "0 saved addresses.\n"
    assert web.asked == []


@pytest.fixture
def local_web() -> Generator[dict[str, str]]:
    """Serve texts on this computer. Their addresses begin with the one at "base"."""
    texts: dict[str, str] = {}

    class Texts(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            body = texts[self.path].encode()
            self.send_response(200)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    with ThreadingHTTPServer(("127.0.0.1", 0), Texts) as server:
        threading.Thread(target=server.serve_forever, daemon=True).start()
        texts["base"] = f"http://127.0.0.1:{server.server_port}"
        yield texts
        server.shutdown()


@pytest.mark.e2e
def test_command_refresh_when_a_server_runs_then_its_next_check_uses_the_new_schema(
    home: Path,
    shop: Path,
    local_web: dict[str, str],
    start_server: Callable[..., MCPClient],
) -> None:
    url = f"{local_web['base']}/größe.json"
    file = write(shop / NAME, json.dumps({"$schema": url, "id": 7}))
    here = {"NO_PROXY": "127.0.0.1", "HOME": str(home), "USERPROFILE": str(home)}
    server = start_server(**here)
    call = {"action": "validate", "file_path": file}
    local_web["/gr%C3%B6%C3%9Fe.json"] = id_is("string")
    before = server.call_tool("data_schema", call)
    local_web["/gr%C3%B6%C3%9Fe.json"] = id_is("boolean")

    command = [*server_command(), "refresh"]
    result = run(shop, *command, PYTHONIOENCODING="ascii", **here)

    assert before["schema_message"] == breaks("string")
    assert result.returncode == 0, result.stderr
    first, last = result.stdout.splitlines()
    assert first.startswith(f"New: {local_web['base']}/gr\\xf6\\xdfe.json: ")
    assert last == "1 saved address: 1 new."
    after = server.call_tool("data_schema", call)
    assert after["schema_message"] == breaks("boolean")


@pytest.mark.e2e
@pytest.mark.skipif(
    os.name != "nt", reason="Only Windows refuses to replace such a file"
)
def test_refresh_when_a_program_has_the_saved_copy_open_then_it_waits_for_it(
    shop: Path, web: Web, manager: SchemaManager
) -> None:
    web.texts[ORDER] = id_is("string")
    in_the_file(shop, ORDER)
    web.texts[ORDER] = id_is("boolean")
    script = write(shop / "hold.ps1", HOLD)
    shell = ("powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", script)
    saved = download_path(manager.cache_dir, ORDER)

    with subprocess.Popen([*shell, str(saved)], stdout=subprocess.PIPE) as holder:
        assert holder.stdout
        assert holder.stdout.readline().strip() == b"held"
        reply = refresh()

    assert list(reply["new"]) == [ORDER]
    assert validate(shop)["schema_message"] == breaks("boolean")
