"""Tests for what the check after an edit says if it has no schema to check with."""

from __future__ import annotations

import importlib
import json
import os
import shutil
import sys
import threading
from typing import TYPE_CHECKING, Any

import httpx
import pytest

from mcp_json_yaml_toml.schemas import SCHEMA_STORE_CATALOG_URL, SchemaManager
from mcp_json_yaml_toml.services import schema_validation
from mcp_json_yaml_toml.tests.test_change_check import commit
from mcp_json_yaml_toml.tools import hook

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path

IMPLIED = "https://example.org/implied.json"
CHOSEN = "https://example.org/chosen.json"
LINKED = "https://example.org/linked.json"
SCHEMA = {
    "properties": {"mode": {"enum": ["fast", "slow"]}, "linked": {"$ref": LINKED}}
}
STORE = {
    "schemas": [
        {"name": "app", "url": IMPLIED, "fileMatch": ["app*.json", "app*.yaml"]}
    ]
}
LINES = {"fileMatch": ["*.jsonl"]}


class Web:
    """What the server can download. Everything else cannot be reached."""

    def __init__(self, cache: Path) -> None:
        self.cache = cache
        self.pages: dict[str, Any] = {
            SCHEMA_STORE_CATALOG_URL: STORE,
            IMPLIED: SCHEMA,
            CHOSEN: SCHEMA,
        }

    def answer(self, request: httpx.Request) -> httpx.Response:
        page = self.pages.get(str(request.url))
        if page is None:
            raise httpx.ConnectError("no route to the server")
        return httpx.Response(200, content=json.dumps(page))

    def change(self, url: str, page: Any) -> None:
        self.pages[url] = page
        shutil.rmtree(self.cache, ignore_errors=True)


@pytest.fixture(autouse=True)
def web(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Web:
    """Start like a new server process, with a network that the test controls."""
    importlib.reload(hook)
    web = Web(tmp_path / "cache")
    manager = SchemaManager(cache_dir=web.cache)
    monkeypatch.setattr(manager.ide_provider, "schemas", list)
    monkeypatch.setattr(hook, "schema_manager", manager)
    monkeypatch.setattr(schema_validation, "schema_manager", manager)
    monkeypatch.setattr(httpx.HTTPTransport, "handle_request", web.answer)
    monkeypatch.setattr("mcp_json_yaml_toml.schemas.manager.RETRY_SECONDS", -1)
    return web


@pytest.fixture
def edit(tmp_path: Path) -> Callable[..., str]:
    """Write a file and get what the check then tells the agent, or empty text."""

    def write(name: str, **values: Any) -> str:
        path = tmp_path / name
        path.write_text(json.dumps(values), "utf-8")
        result = json.loads(hook.check_changed_files(str(tmp_path), str(path)))
        return result["hookSpecificOutput"]["additionalContext"] if result else ""

    return write


def test_check_when_the_list_of_schemas_cannot_be_loaded_then_says_so_for_each_file(
    tmp_path: Path, web: Web, edit: Callable[..., str]
) -> None:
    web.change(SCHEMA_STORE_CATALOG_URL, None)

    told = edit("app.json", mode="turbo")

    assert told.startswith(f"{tmp_path / 'app.json'} was not checked")
    assert f"{SCHEMA_STORE_CATALOG_URL}: no route to the server" in told
    assert told.endswith(f'action="find", file_path="{tmp_path / "app.json"}"')
    assert "valid" not in told.replace("validate", "")
    assert not edit("app.json", mode="turbo", a=1)
    assert "other.json was not checked" in edit("other.json", a=1)


def test_check_when_the_list_fails_again_after_it_worked_then_says_so_again(
    web: Web, edit: Callable[..., str]
) -> None:
    web.change(SCHEMA_STORE_CATALOG_URL, None)
    assert "was not checked" in edit("app.json", mode="turbo")

    web.change(SCHEMA_STORE_CATALOG_URL, STORE)
    assert "'turbo' is not one of" in edit("app.json", mode="turbo")
    web.change(SCHEMA_STORE_CATALOG_URL, None)

    assert "was not checked" in edit("app.json", mode="turbo")


@pytest.mark.parametrize(
    ("url", "in_file", "called"),
    [
        pytest.param(CHOSEN, {"$schema": CHOSEN}, "Its schema", id="chosen"),
        pytest.param(IMPLIED, {}, "Its implied schema", id="implied"),
    ],
)
@pytest.mark.parametrize(
    ("page", "why"),
    [
        pytest.param(None, "no route to the server", id="not-downloaded"),
        pytest.param([], "is not a schema", id="not-a-schema"),
    ],
)
def test_check_when_a_schema_from_the_web_cannot_be_used_then_says_so(
    web: Web,
    edit: Callable[..., str],
    url: str,
    in_file: dict[str, str],
    called: str,
    page: Any,
    why: str,
) -> None:
    web.change(url, page)

    told = edit("app.json", **in_file, mode="turbo")

    assert "app.json was not checked" in told
    assert called in told
    assert url in told
    assert why in told
    assert told.count('data_schema action="find"') == 1
    assert not edit("app.json", **in_file, mode="turbo", a=1)

    web.change(url, SCHEMA)
    assert "'turbo' is not one of" in edit("app.json", **in_file, mode="turbo")
    web.change(url, page)
    assert "app.json was not checked" in edit("app.json", **in_file, mode="turbo")


def test_check_when_a_link_in_the_schema_cannot_be_resolved_then_says_so(
    web: Web, edit: Callable[..., str]
) -> None:
    told = edit("app.json", linked=1)

    assert "app.json was not fully checked" in told
    assert LINKED in told
    assert not edit("app.json", linked=2)
    assert not edit("app2.json", mode="fast")

    web.change(LINKED, {"type": "string"})
    assert "2 is not of type 'string'" in edit("app.json", linked=2)


def test_check_when_only_an_old_error_is_left_then_still_names_what_was_not_checked(
    tmp_path: Path, edit: Callable[..., str]
) -> None:
    (tmp_path / "app.json").write_text('{"mode": "turbo"}', "utf-8")
    commit(tmp_path)

    told = edit("app.json", mode="turbo", linked=2)

    assert "app.json was not fully checked" in told
    assert "turbo" not in told


def test_check_when_a_line_has_an_old_error_then_still_names_what_was_not_checked(
    tmp_path: Path, web: Web
) -> None:
    web.change(SCHEMA_STORE_CATALOG_URL, {"schemas": [STORE["schemas"][0] | LINES]})
    log = tmp_path / "log.jsonl"
    log.write_text('{"mode": "turbo"}\n', "utf-8")
    commit(tmp_path)
    log.write_text('{"mode": "slowly"}\n{"mode": "turbo", "linked": 1}\n', "utf-8")

    told = hook.check_changed_files(str(tmp_path), "log.jsonl")

    assert "log.jsonl was not fully checked" in told
    assert "turbo" not in told
    assert "line 1: $.mode: 'slowly' is not one of" in told


def test_check_when_an_old_line_has_an_error_and_a_gap_then_still_checks_the_next_line(
    tmp_path: Path, web: Web
) -> None:
    web.change(SCHEMA_STORE_CATALOG_URL, {"schemas": [STORE["schemas"][0] | LINES]})
    old = '{"mode": "turbo", "linked": 1}\n'
    log = tmp_path / "log.jsonl"
    log.write_text(old, "utf-8")
    commit(tmp_path)
    log.write_text(old + '{"mode": "slowly"}\n', "utf-8")

    told = hook.check_changed_files(str(tmp_path), "log.jsonl")

    assert "line 2: $.mode: 'slowly' is not one of" in told


def test_check_when_the_old_file_was_broken_then_reports_an_error_in_the_repaired_one(
    tmp_path: Path, web: Web
) -> None:
    web.change(IMPLIED, {"const": "ok"})
    path = tmp_path / "app.json"
    path.write_text('"bad', "utf-8")
    commit(tmp_path)
    path.write_text('"bad"', "utf-8")

    told = hook.check_changed_files(str(tmp_path), "app.json")

    assert "'ok' was expected" in told


def test_check_when_a_line_is_not_text_then_still_says_that_a_list_is_missing(
    tmp_path: Path, web: Web
) -> None:
    web.change(SCHEMA_STORE_CATALOG_URL, None)
    (tmp_path / "log.jsonl").write_bytes(b'\xff\n{"mode": "turbo"}\n')

    told = hook.check_changed_files(str(tmp_path), "log.jsonl")

    assert "a list of schemas could not be loaded" in told


@pytest.mark.parametrize("wrong", [1, 90], ids=["short", "cut"])
def test_check_when_only_one_document_needs_the_link_then_says_both(
    tmp_path: Path, wrong: int
) -> None:
    (tmp_path / "app.yaml").write_text(
        "linked: 1\n" + "---\nmode: turbo\n" * wrong, "utf-8"
    )

    told = hook.check_changed_files(str(tmp_path), "app.yaml")

    assert "document 1: $.mode: 'turbo' is not one of" in told
    assert "app.yaml was not fully checked" in told


def test_check_when_yq_cannot_read_a_yaml_schema_then_says_so(
    tmp_path: Path, edit: Callable[..., str], monkeypatch: pytest.MonkeyPatch
) -> None:
    (tmp_path / "s.yaml").write_text("properties: {mode: {enum: [fast]}}\n", "utf-8")
    missing = str(tmp_path / "yq")
    monkeypatch.setenv("YQ_BINARY_PATH", missing)

    told = edit("a.json", **{"$schema": "s.yaml"}, mode="turbo")

    assert "a.json was not checked" in told
    assert missing in told
    assert "Failed to load schema" not in told


@pytest.mark.parametrize(
    ("name", "text"),
    [
        ("s.json", '{"properties": {"day": {"enum": ["2024-01-02"]},},} // days'),
        ("s.yaml", "properties: {day: {enum: [2024-01-02]}}\n"),
        ("s.toml", "[properties.day]\nenum = [2024-01-02]\n"),
    ],
)
def test_check_when_a_schema_is_in_another_format_then_its_dates_are_text(
    tmp_path: Path, edit: Callable[..., str], name: str, text: str
) -> None:
    (tmp_path / name).write_text(text, "utf-8")

    assert edit("a.json", **{"$schema": name}, day="2024-01-02") == ""
    told = edit("a.json", **{"$schema": name}, day="2024-01-03")
    assert "'2024-01-03' is not one of ['2024-01-02']" in told


@pytest.mark.skipif(sys.platform == "win32", reason="Windows has no named pipes")
@pytest.mark.e2e
def test_check_when_the_schema_is_a_pipe_then_does_not_wait_for_it(
    tmp_path: Path, edit: Callable[..., str]
) -> None:
    pipe = tmp_path / "s.json"
    os.mkfifo(pipe)
    # An open writer that sends nothing: a reader waits until it closes
    writer = os.open(pipe, os.O_RDWR)
    closer = threading.Timer(20, os.close, [writer])
    closer.start()

    told = edit("a.json", **{"$schema": pipe.as_uri()}, mode="turbo")

    assert "a.json was not checked" in told
    assert closer.is_alive()
    closer.cancel()
    os.close(writer)


def test_check_when_the_reason_holds_the_whole_schema_then_cuts_it(
    web: Web, edit: Callable[..., str]
) -> None:
    unused = {f"unused{number}": {"type": "string"} for number in range(200)}
    web.change(IMPLIED, {"$ref": "#/$defs/missing", "$defs": unused})

    told = edit("app.json", mode="fast")

    assert "app.json was not fully checked" in told
    assert len(told) < 1000


def test_check_when_a_missing_catalog_was_replaced_elsewhere_then_forgets_it(
    tmp_path: Path, web: Web, edit: Callable[..., str]
) -> None:
    settings = SchemaManager(cache_dir=web.cache)
    settings.add_custom_catalog("team", str(tmp_path / "gone.json"))
    assert "gone.json" in edit("other.json", a=1)

    (tmp_path / "team.json").write_text('{"schemas": []}', "utf-8")
    settings.add_custom_catalog("team", str(tmp_path / "team.json"))

    assert not edit("other2.json", a=1)


@pytest.mark.parametrize(
    ("name", "text"),
    [
        ("app.yaml", ""),
        ("app.yaml", "a: 1\na: 2\n"),
        ("log.jsonl", ""),
        ("log.jsonl", "{"),
    ],
)
def test_check_when_there_is_nothing_to_compare_then_does_not_blame_the_schema(
    tmp_path: Path, web: Web, name: str, text: str
) -> None:
    web.change(SCHEMA_STORE_CATALOG_URL, None)
    (tmp_path / name).write_text(text, "utf-8")
    commit(tmp_path)

    assert "schema" not in hook.check_changed_files(str(tmp_path), name)


def test_check_when_the_search_worked_and_no_schema_fits_then_says_nothing(
    edit: Callable[..., str],
) -> None:
    assert not edit("other.json", a=1)


@pytest.mark.parametrize(
    "text", ["# $schema: none\na: 1\n", "", "a: 1\na: 2\n"], ids=["off", "empty", "bad"]
)
def test_check_when_a_list_would_not_help_the_file_then_says_nothing(
    tmp_path: Path, web: Web, edit: Callable[..., str], text: str
) -> None:
    path = tmp_path / "a.yaml"
    path.write_text(text, "utf-8")
    commit(tmp_path)
    web.change(SCHEMA_STORE_CATALOG_URL, None)

    assert "was not checked" in edit("app.json", mode="turbo")

    path.write_text(f"{text}# changed\n", "utf-8")

    assert hook.check_changed_files(str(tmp_path), "a.yaml") == "{}"
