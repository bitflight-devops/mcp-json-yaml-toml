"""Tests for schemas that a project uses from other Git repositories."""

from __future__ import annotations

import contextlib
import json
import os
import re
import shlex
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import TYPE_CHECKING, Any

import httpx
import portalocker
import pytest
from fastmcp.exceptions import ToolError
from pydantic_core import to_jsonable_python

from mcp_json_yaml_toml.check import check_files
from mcp_json_yaml_toml.schemas import SchemaManager, git_files
from mcp_json_yaml_toml.schemas.git_files import (
    GitFiles,
    copy_name,
    replace_damaged,
    run_git,
)
from mcp_json_yaml_toml.schemas.manager import download_path
from mcp_json_yaml_toml.schemas.models import UnusableSchemaError
from mcp_json_yaml_toml.schemas.own_files import read_address
from mcp_json_yaml_toml.server import data_schema
from mcp_json_yaml_toml.tests.mcp_protocol_client import server_command
from mcp_json_yaml_toml.tests.search import breaks, find_schemas
from mcp_json_yaml_toml.tests.test_change_check import commit, git, patch
from mcp_json_yaml_toml.tests.test_e2e_check import run
from mcp_json_yaml_toml.tests.test_schema_choice import write
from mcp_json_yaml_toml.tools.data import data
from mcp_json_yaml_toml.tools.hook import check_changed_files

if TYPE_CHECKING:
    from collections.abc import Callable, Sequence

    from pytest_mock import MockerFixture

# Folders on this computer stand for the repositories of this host
HOST = "https://git.example.com"
HOUR = 60 * 60
SECRET = "hunter2"

SETTINGS = """
[user]
name = t
email = t@example.org
[commit]
gpgsign = false
[maintenance]
auto = false
[init]
defaultBranch = main
[uploadpack]
allowFilter = true
"""

# For the end of SETTINGS. A repository needs two answers for its catalog
NO_ANSWER = 'packObjectsHook = "sleep 5 #"'
SLOW_ANSWER = 'packObjectsHook = "sleep 0.6;"'


def entry(name: str, url: str, *patterns: str) -> dict[str, Any]:
    return {"name": name, "url": url, "fileMatch": patterns}


def catalog(*entries: dict[str, Any]) -> str:
    return json.dumps({"schemas": entries})


def extends(*catalogs: str | dict[str, Any]) -> str:
    return json.dumps({"extends": catalogs})


def id_is(value_type: str) -> str:
    return json.dumps({"properties": {"id": {"type": value_type}}})


SIDE_FILE = ".schemas/config.json"

ORDERS = {
    ".schemas/catalog.json": catalog(
        entry("Order", "../contracts/order.schema.json", "data/orders/*")
    ),
    "contracts/order.schema.json": id_is("string"),
}


class GitHost:
    """The repositories of HOST."""

    def __init__(self, folder: Path) -> None:
        self.repositories = folder / "host"
        self.work = folder / "work"
        self.settings = folder / "gitconfig"
        self.log = folder / "git.log"

    def answer_from(self, address: str, monkeypatch: pytest.MonkeyPatch) -> None:
        """Let Git use another address for HOST, and keep it from other settings."""
        named = {
            f"url.{address}.insteadOf": f"{HOST}/",
            # Some people set this, and then Git refuses a folder that it finds itself
            "safe.bareRepository": "explicit",
        }
        monkeypatch.setenv("GIT_CONFIG_COUNT", str(len(named)))
        for n, (key, value) in enumerate(named.items()):
            monkeypatch.setenv(f"GIT_CONFIG_KEY_{n}", key)
            monkeypatch.setenv(f"GIT_CONFIG_VALUE_{n}", value)

    def publish(self, name: str, files: dict[str, str], *tags: str) -> str:
        """Commit files to a repository, move tags to the commit, and return its id."""
        repository = self.repositories / f"{name}.git"
        work = self.work / name
        for path, content in files.items():
            write(work / path, content)
        if not repository.is_dir():
            git(self.work, "init", "-q", "--bare", str(repository))
        place = (f"--git-dir={repository}", f"--work-tree={work}")
        git(work, *place, "add", "-A")
        git(work, *place, "commit", "-qm", "x", "--allow-empty")
        for tag in tags:
            git(work, *place, "tag", "-f", tag)
        return git(work, *place, "rev-parse", "HEAD")

    def rename(self, name: str, new: str) -> None:
        (self.repositories / f"{name}.git").rename(self.repositories / f"{new}.git")

    def was_asked_for(self, name: str) -> int:
        """Count the times that Git started to send something from a repository."""
        log = self.log.read_text("utf-8") if self.log.exists() else ""
        return sum(
            "upload-pack" in line and f"{name}.git" in line and "run_command" in line
            for line in log.splitlines()
        )


def start_host(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> GitHost:
    """Let Git find the repositories of HOST in a folder."""
    host = GitHost(tmp_path)
    for folder in (host.repositories, host.work):
        folder.mkdir()
    write(host.settings, SETTINGS)
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(host.settings))
    monkeypatch.setenv("GIT_ALLOW_PROTOCOL", "file")
    host.answer_from(f"{host.repositories.as_uri()}/", monkeypatch)
    monkeypatch.setenv("GIT_TRACE", str(host.log))
    return host


@pytest.fixture(autouse=True)
def host(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> GitHost:
    return start_host(tmp_path, monkeypatch)


def start_manager(tmp_path: Path, mocker: MockerFixture) -> SchemaManager:
    """Use an empty cache of Git files, and a list of public schemas without any."""
    manager = SchemaManager(cache_dir=tmp_path / "cache")
    write(manager.catalog_path, catalog())
    for user in ("check", "tools.data", "tools.schema", "tools.hook"):
        mocker.patch(f"mcp_json_yaml_toml.{user}.schema_manager", manager)
    return manager


@pytest.fixture(autouse=True)
def manager(tmp_path: Path, extensions: Path, mocker: MockerFixture) -> SchemaManager:
    return start_manager(tmp_path, mocker)


@pytest.fixture
def wait(monkeypatch: pytest.MonkeyPatch) -> Callable[[float], None]:
    """Move the clocks forward."""
    clocks = {name: getattr(time, name) for name in ("time", "monotonic")}
    waited = 0.0

    def move(seconds: float) -> None:
        nonlocal waited
        waited += seconds
        for name, clock in clocks.items():
            monkeypatch.setattr(time, name, lambda clock=clock: clock() + waited)

    return move


@pytest.fixture
def shop(tmp_path: Path) -> Path:
    """Make a project with a file that breaks the schema of ORDERS."""
    shop = tmp_path / "shop"
    write(shop / "data/orders/a.json", '{"id": 7}')
    return shop


def associate(project: Path, *entries: dict[str, Any]) -> None:
    write(project / ".schemas/catalog.json", catalog(*entries))


def extend(project: Path, *catalogs: str | dict[str, Any]) -> None:
    write(project / SIDE_FILE, extends(*catalogs))


def name_in_entries(project: Path, *repositories: str) -> None:
    path = "contracts/order.schema.json"
    associate(project, *(entry("Order", f"{r}:{path}", "**") for r in repositories))


def validate(project: Path, name: str = "data/orders/a.json") -> dict[str, Any]:
    return data_schema("validate", str(project / name))


def hook_report(project: Path, name: str = "data/orders/a.json") -> str:
    result: dict[str, Any] = json.loads(check_changed_files(str(project), name))
    return result["hookSpecificOutput"]["additionalContext"] if result else ""


def test_file_when_its_schema_is_two_repositories_away_then_each_check_names_the_commit(
    host: GitHost, shop: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    commit = host.publish("orders", ORDERS, "v1")
    orders = {"catalog": f"git+{HOST}/orders.git#v1", "files": ["data/orders/**"]}
    product = host.publish("product", {SIDE_FILE: extends(orders)}, "v4")
    extend(shop, f"git+{HOST}/product.git#v4")
    url = f"git+{HOST}/orders.git#{commit}:contracts/order.schema.json"

    validated = validate(shop)
    exit_code = check_files([str(shop / "data/orders/a.json")])
    passed_on = data_schema(
        "validate",
        str(shop / "data/orders/a.json"),
        schema_url=validated["schema_info"]["url"],
    )

    assert validated["schema_info"] == {
        "name": "Order",
        "url": url,
        "source": "shared",
        "implied": False,
        "named_by": f"git+{HOST}/orders.git#{commit}:.schemas/catalog.json",
        "extended_by": f"git+{HOST}/product.git#{product}:{SIDE_FILE}",
        "pattern": "data/orders/*",
        "follows": "v1",
    }
    assert exit_code == 1
    printed = capsys.readouterr().out
    for text in (printed, hook_report(shop)):
        assert f"breaks its schema ({url}): {breaks('string')}" in text
    assert passed_on["schema_message"] == breaks("string")


def in_the_call(shop: Path, url: str) -> dict[str, Any]:
    return data_schema("validate", str(shop / "data/orders/a.json"), schema_url=url)


def in_the_file(shop: Path, url: str) -> dict[str, Any]:
    write(shop / "data/orders/a.json", json.dumps({"$schema": url, "id": 7}))
    return validate(shop)


def by_the_user(shop: Path, url: str) -> dict[str, Any]:
    data_schema("associate", str(shop / "data/orders/a.json"), schema_url=url)
    return validate(shop)


def in_an_added_catalog(shop: Path, url: str) -> dict[str, Any]:
    added = write(shop / "mine.json", catalog(entry("Order", url, "a.json")))
    data_schema("add_catalog", name="mine", uri=added)
    return validate(shop)


@pytest.mark.parametrize(
    "choose", [in_the_call, in_the_file, by_the_user, in_an_added_catalog]
)
def test_schema_when_a_git_address_names_it_anywhere_then_the_url_has_the_commit(
    host: GitHost, shop: Path, choose: Callable[[Path, str], dict[str, Any]]
) -> None:
    commit = host.publish("orders", ORDERS)
    path = "contracts/order.schema.json"

    result = choose(shop, f"git+{HOST}/orders.git#main:{path}")

    assert result["schema_info"]["url"] == f"git+{HOST}/orders.git#{commit}:{path}"
    assert result["schema_info"]["follows"] == "main"
    assert result["schema_message"] == breaks("string")


@pytest.mark.parametrize(
    ("version", "follows"), [("#v1", "v1"), ("", "HEAD"), ("#ID", None)]
)
def test_schema_info_when_a_shared_catalog_has_the_schema_then_says_what_it_follows(
    host: GitHost, shop: Path, version: str, follows: str | None
) -> None:
    commit = host.publish("orders", ORDERS, "v1")
    address = f"git+{HOST}/orders.git{version.replace('ID', commit)}"
    extend(shop, address)

    info = validate(shop)["schema_info"]

    assert f"#{commit}:" in info["url"]
    assert info.get("follows") == follows


def test_schema_when_names_have_marks_of_an_address_then_escapes_lead_to_it(
    host: GitHost, shop: Path
) -> None:
    commit = host.publish("orders", {"contracts/größe #1.json": id_is("string")})
    host.publish("orders", {}, "fix/#12")
    git(host.repositories / "orders.git", "--git-dir=.", "tag", "-f", "fix/#12", commit)
    path = "contracts/gr%C3%B6%C3%9Fe%20%231.json"

    result = in_the_call(shop, f"git+{HOST}/orders.git#fix/%2312:{path}")

    assert result["schema_info"]["url"] == f"git+{HOST}/orders.git#{commit}:{path}"
    assert in_the_call(shop, result["schema_info"]["url"])["schema_check"] == "invalid"


def test_schema_when_the_catalog_beside_it_names_it_then_its_name_makes_no_catalog(
    host: GitHost, shop: Path
) -> None:
    order = entry("Order", "../contracts/catalog.json", "data/orders/*")
    files = {".schemas/catalog.json": catalog(order)}
    host.publish("orders", {**files, "contracts/catalog.json": id_is("string")})
    extend(shop, f"git+{HOST}/orders.git")

    assert validate(shop)["schema_message"] == breaks("string")


def test_schema_when_a_shared_catalog_names_a_web_address_then_it_is_downloaded(
    host: GitHost, shop: Path, mocker: MockerFixture
) -> None:
    order = entry("Order", "https://schemas.example.com/order.json", "data/orders/*")
    host.publish("orders", {".schemas/catalog.json": catalog(order)})
    extend(shop, f"git+{HOST}/orders.git")
    mocker.patch(
        "httpx.HTTPTransport.handle_request",
        side_effect=lambda _: httpx.Response(200, text=id_is("string")),
    )

    assert validate(shop)["schema_message"] == breaks("string")


def test_schema_when_it_is_written_in_yaml_then_it_is_read_as_yaml(
    host: GitHost, shop: Path
) -> None:
    host.publish("orders", {"order.yaml": "properties:\n  id:\n    type: string\n"})

    result = in_the_call(shop, f"git+{HOST}/orders.git#main:order.yaml")

    assert result["schema_message"] == breaks("string")


def test_file_when_the_project_has_a_schema_for_it_then_no_repository_is_asked(
    host: GitHost, shop: Path
) -> None:
    write(shop / ".schemas/own.json", id_is("boolean"))
    host.publish("orders", ORDERS)
    associate(shop, entry("Own", "own.json", "**"))
    extend(shop, f"git+{HOST}/orders.git")

    assert validate(shop)["schema_message"] == breaks("boolean")
    assert not host.was_asked_for("orders")


def test_file_when_an_outer_folder_has_a_schema_for_it_then_the_nearer_catalog_counts(
    host: GitHost, shop: Path
) -> None:
    write(shop.parent / ".schemas/outer.json", id_is("boolean"))
    associate(shop.parent, entry("Outer", "outer.json", "**"))
    extend(shop, f"git+{HOST}/orders.git")

    unreadable = validate(shop)
    host.publish("invoices", ORDERS)
    extend(shop, f"git+{HOST}/invoices.git")
    readable = validate(shop)

    assert unreadable["schema_check"] == "not checked"
    assert f"git+{HOST}/orders.git#HEAD:" in unreadable["schema_message"]
    assert readable["schema_message"] == breaks("string")


def test_file_when_repositories_name_each_other_then_the_search_ends(
    host: GitHost, shop: Path, manager: SchemaManager
) -> None:
    host.publish("orders", {SIDE_FILE: extends(f"git+{HOST}/product.git")})
    host.publish("product", {SIDE_FILE: extends(f"git+{HOST}/orders.git")})
    extend(shop, f"git+{HOST}/product.git")

    assert find_schemas(manager, shop / "data/orders/a.json").schemas == []


def test_file_when_two_versions_fit_then_the_nearer_one_counts_or_both_are_named(
    host: GitHost, shop: Path
) -> None:
    old = host.publish("orders", ORDERS, "v1")
    new = host.publish("orders", {"contracts/order.schema.json": id_is("null")}, "v2")
    first, second = (f"git+{HOST}/orders.git#{tag}" for tag in ("v1", "v2"))
    host.publish("product", {SIDE_FILE: extends(second)})
    extend(shop, first, f"git+{HOST}/product.git")
    nearer = validate(shop)
    extend(shop, first, second)

    both = validate(shop)

    assert nearer["schema_message"] == breaks("string")
    assert both["schema_check"] == "not checked"
    for text in (both["schema_message"], hook_report(shop)):
        assert "2 schemas fit this file equally" in text
        assert f'action="find", file_path="{shop / "data/orders/a.json"}"' in text
        for version in (old, new):
            assert f"{HOST}/orders.git#{version}:contracts/order.schema.json" in text


@pytest.mark.parametrize("name", [extend, name_in_entries])
def test_file_when_two_refs_lead_to_the_same_commit_then_its_schema_counts_once(
    host: GitHost, shop: Path, name: Callable[..., None]
) -> None:
    host.publish("orders", ORDERS, "v1")
    name(shop, *(f"git+{HOST}/orders.git#{ref}" for ref in ("v1", "main")))

    assert validate(shop)["schema_check"] == "invalid"


def test_file_when_repositories_are_for_other_files_then_only_its_own_are_asked(
    host: GitHost, shop: Path
) -> None:
    host.publish("orders", ORDERS)
    host.publish("billing", ORDERS)
    product = extends(
        {"catalog": f"git+{HOST}/orders.git", "files": ["data/orders/**"]},
        {"catalog": f"git+{HOST}/billing.git", "files": ["data/invoices/**"]},
    )
    host.publish("product", {SIDE_FILE: product})
    extend(shop, f"git+{HOST}/product.git")

    validate(shop)

    assert host.was_asked_for("product")
    assert host.was_asked_for("orders")
    assert not host.was_asked_for("billing")


def test_file_when_a_tag_moves_then_the_new_commit_counts_after_an_hour(
    host: GitHost, shop: Path, wait: Callable[[float], None]
) -> None:
    host.publish("orders", ORDERS, "v1")
    extend(shop, f"git+{HOST}/orders.git#v1")
    write(shop / "data/refunds/a.json", '{"id": 7}')
    first = validate(shop)
    asked = host.was_asked_for("orders")
    entries = [
        entry("Order", "../contracts/order.schema.json", "data/orders/*"),
        entry("Refund", "../contracts/refund.schema.json", "data/refunds/*"),
    ]
    host.publish(
        "orders",
        {
            ".schemas/catalog.json": catalog(*entries),
            "contracts/order.schema.json": id_is("null"),
            "contracts/refund.schema.json": id_is("array"),
        },
        "v1",
    )

    wait(HOUR - 60)
    before = validate(shop)
    asked_before = host.was_asked_for("orders")
    wait(120)
    after = validate(shop)

    assert before == first
    assert asked_before == asked
    assert after["schema_message"] == breaks("null")
    refund = validate(shop, "data/refunds/a.json")
    assert refund["schema_message"] == breaks("array")


def test_file_when_an_address_has_a_full_commit_id_then_it_is_never_refreshed(
    host: GitHost, shop: Path, wait: Callable[[float], None]
) -> None:
    commit = host.publish("orders", ORDERS)
    host.publish("orders", {"contracts/order.schema.json": id_is("null")})
    extend(shop, f"git+{HOST}/orders.git#{commit}")
    first = validate(shop)
    host.rename("orders", "gone")
    wait(100 * HOUR)

    assert validate(shop) == first
    assert first["schema_message"] == breaks("string")


UNUSABLE = {
    "no-such-ref": ("orders.git#v9", "couldn't find remote ref v9"),
    "no-such-repository": ("none.git", "does not appear to be a git repository"),
    "no-catalog": ("bare.git", "there is no such file"),
    "no-catalog-in-a-folder": ("orders.git#v1:contracts", "there is no such file"),
    "no-second-catalog": ("side.git#HEAD:.schemas/a.json", "there is no such file"),
    "a-folder": ("orders.git#v1:folder.json", "it is a folder"),
    "a-link": ("orders.git#v1:link.json", "it is a symbolic link"),
    "a-broken-catalog": (
        "broken.git",
        "not a catalog in the format of SchemaStore.org",
    ),
    "a-part": ("orders.git#v1:a.json#/$defs/id", "it names a part of a schema"),
    "a-path-outside": ("orders.git#v1:../a.json", "a file inside the repository"),
    "an-absolute-path": ("orders.git#v1:/etc/a.json", "a file inside the repository"),
    "an-escaped-path": ("orders.git#v1:%2E%2E/a.json", "a file inside the repository"),
    "a-path-outside-of-its-catalog": ("outside.git", "a file inside the repository"),
    "a-line-break": ("orders.git#v1:a%0Ab.json", "it is not an address in the form"),
}


@pytest.mark.parametrize(("place", "reason"), UNUSABLE.values(), ids=UNUSABLE)
def test_file_when_an_address_does_not_lead_to_its_schema_then_each_check_says_why(
    host: GitHost,
    shop: Path,
    capsys: pytest.CaptureFixture[str],
    place: str,
    reason: str,
) -> None:
    (host.work / "orders").mkdir()
    (host.work / "orders/link.json").symlink_to("contracts/order.schema.json")
    host.publish("orders", {**ORDERS, "folder.json/a": ""}, "v1")
    host.publish("bare", {"README": ""})
    host.publish("side", {SIDE_FILE: extends()})
    host.publish("broken", {".schemas/catalog.json": '{"schemas": ['})
    outside = entry("Order", "../../a.json", "**")
    host.publish("outside", {".schemas/catalog.json": catalog(outside)})
    extend(shop, f"git+{HOST}/{place}")

    validated = validate(shop)
    exit_code = check_files([str(shop / "data/orders/a.json")])

    assert validated["schema_check"] == "not checked"
    assert exit_code == 0
    read = data(str(shop / "data/orders/a.json"), "id")
    assert reason in to_jsonable_python(read)["schema_info"]["problem"]
    name = place.partition("#")[0]
    for text in (
        validated["schema_message"],
        hook_report(shop),
        capsys.readouterr().out,
    ):
        assert f"git+{HOST}/{name}#" in text
        assert reason in text


@pytest.mark.parametrize(
    "address",
    [
        "http://git.example.com/orders.git",
        "git@git.example.com:team/orders.git",
        "git://git.example.com/orders.git",
        "orders.git",
    ],
)
def test_file_when_an_address_has_another_scheme_then_the_way_to_write_it_is_named(
    shop: Path, address: str
) -> None:
    associate(shop, entry("Order", f"git+{address}", "**"))

    result = validate(shop)

    assert result["schema_check"] == "not checked"
    assert f"(git+{address}, " in result["schema_message"]
    assert "ssh://git@host/team/repository.git" in result["schema_message"]


@pytest.mark.parametrize(
    "login",
    [
        f"dev:{SECRET}",
        f":{SECRET}",
        f"dev:{SECRET}/{SECRET}",
        f"dev:{SECRET}#{SECRET}",
        f"[:{SECRET}",
        SECRET,
        f"{SECRET}:x-oauth-basic",
    ],
)
@pytest.mark.parametrize("name", [extend, name_in_entries])
def test_address_when_it_holds_a_login_then_no_message_repeats_it(
    shop: Path,
    capsys: pytest.CaptureFixture[str],
    login: str,
    name: Callable[[Path, str], None],
) -> None:
    url = f"git+https://{login}@git.example.com/orders.git#v1"
    name(shop, url)
    path = str(shop / "data/orders/a.json")

    validated = data_schema("validate", path)
    check_files([path])
    with pytest.raises(UnusableSchemaError) as refused:
        data_schema("associate", path, schema_url=url)

    assert validated["schema_check"] == "not checked"
    assert "@git.example.com/orders.git" in validated["schema_message"]
    texts = (
        str(validated),
        hook_report(shop),
        capsys.readouterr().out,
        str(refused.value),
        str(data_schema("list")),
    )
    assert not [text for text in texts if SECRET in text]


@pytest.mark.parametrize(
    ("address", "shown"),
    [
        (f"/orders.git?private_token={SECRET}", "git.example.com/orders.git?..."),
        (f"/orders.git?private_token=a@{SECRET}", "git.example.com/orders.git?..."),
        (f":8443/orders.git?private_token=a@{SECRET}", "...@..."),
        (f"/orders.git?private_token=a:b@{SECRET}", "...@..."),
    ],
)
@pytest.mark.parametrize("name", [extend, name_in_entries])
def test_address_when_it_has_a_query_then_it_is_refused_and_hidden(
    shop: Path, name: Callable[[Path, str], None], address: str, shown: str
) -> None:
    name(shop, f"git+{HOST}{address}#v1")

    validated = validate(shop)
    texts = (str(validated), hook_report(shop), str(data_schema("list")))

    assert validated["schema_check"] == "not checked"
    assert f"(git+https://{shown}" in validated["schema_message"]
    assert "a part that starts with a question mark" in validated["schema_message"]
    assert not [text for text in texts if SECRET in text]


def test_address_when_a_token_in_its_query_has_a_hash_mark_then_all_of_it_is_hidden(
    shop: Path,
) -> None:
    extend(shop, f"git+{HOST}/orders.git?private_token=a#{SECRET}#v1")

    validated = validate(shop)

    assert f"(git+{HOST}/orders.git?..., named by" in validated["schema_message"]
    assert SECRET not in str(validated)


def test_address_when_it_holds_a_token_and_its_tag_has_the_same_mark_then_it_is_hidden(
    shop: Path,
) -> None:
    url = f"git+https://{SECRET}@git.example.com/orders.git#schemas@1.2.0"
    extend(shop, url)

    validated = str(validate(shop))

    assert "the address holds a login" in validated
    assert SECRET not in validated


def test_git_error_when_the_settings_add_a_login_to_the_address_then_it_is_left_out(
    host: GitHost, shop: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Git refuses this one before it connects, and quotes it
    host.answer_from(f"https://dev:%0a{SECRET}@git.example.com/", monkeypatch)
    monkeypatch.setenv("GIT_ALLOW_PROTOCOL", "https")
    extend(shop, f"git+{HOST}/orders.git")

    message = validate(shop)["schema_message"]

    assert "fatal: credential url cannot be parsed: https://git.example.com/" in message
    assert SECRET not in message


class LoginNeeded(BaseHTTPRequestHandler):
    """Answers each request like a private repository."""

    def do_GET(self) -> None:
        self.send_response(401)
        self.send_header("WWW-Authenticate", 'Basic realm="Git"')
        self.end_headers()


@pytest.mark.e2e
@pytest.mark.parametrize(
    ("variable", "asks"), [("SSH_ASKPASS", False), ("GIT_ASKPASS", True)]
)
def test_git_when_a_login_is_missing_then_it_opens_no_window(
    host: GitHost,
    shop: Path,
    monkeypatch: pytest.MonkeyPatch,
    variable: str,
    asks: bool,
) -> None:
    window = Path(
        write(shop / "window.sh", f"#!/bin/sh\ntouch '{shop.as_posix()}/asked'\n")
    )
    window.chmod(0o755)
    monkeypatch.delenv("GIT_ASKPASS", raising=False)
    monkeypatch.setenv(variable, str(window))
    monkeypatch.setenv("GIT_ALLOW_PROTOCOL", "http")
    monkeypatch.setenv("no_proxy", "127.0.0.1")
    extend(shop, f"git+{HOST}/orders.git")
    with ThreadingHTTPServer(("127.0.0.1", 0), LoginNeeded) as server:
        threading.Thread(target=server.serve_forever, daemon=True).start()
        host.answer_from(f"http://127.0.0.1:{server.server_port}/", monkeypatch)

        message = validate(shop)["schema_message"]
        server.shutdown()

    assert "fatal: " in message
    assert (shop / "asked").exists() is asks


def test_git_when_nothing_else_is_set_then_only_https_and_ssh_are_allowed(
    host: GitHost, shop: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    host.publish("orders", ORDERS)
    extend(shop, f"git+{HOST}/orders.git")
    monkeypatch.delenv("GIT_ALLOW_PROTOCOL")

    assert "transport 'file' not allowed" in validate(shop)["schema_message"]


@pytest.mark.parametrize(
    "address",
    [
        f"git+{HOST}/orders.git#--upload-pack=touch MARK;",
        "git+--upload-pack=touch MARK;",
        "git+ext::sh -c touch% MARK",
    ],
)
def test_address_when_it_holds_a_command_then_the_command_does_not_run(
    host: GitHost, shop: Path, monkeypatch: pytest.MonkeyPatch, address: str
) -> None:
    host.publish("orders", ORDERS)
    monkeypatch.setenv("GIT_ALLOW_PROTOCOL", "file:ext")
    mark = shop / "mark"
    associate(shop, entry("Order", address.replace("MARK", str(mark)), "**"))

    result = validate(shop)

    assert result["schema_check"] == "not checked"
    assert not mark.exists()


@pytest.mark.e2e
def test_git_when_it_is_a_batch_file_then_it_is_not_started(
    shop: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    program = Path(write(shop / "git.cmd", f"#!/bin/sh\ntouch {shop / 'mark'}\n"))
    program.chmod(0o755)
    monkeypatch.setattr(
        "mcp_json_yaml_toml.schemas.git_files.find_program", lambda _: str(program)
    )
    extend(shop, f"git+{HOST}/orders.git#v1&calc")

    message = validate(shop)["schema_message"]

    assert f"Git is a batch file here ({program})" in message
    assert not (shop / "mark").exists()


def test_git_when_it_leaves_a_program_that_still_prints_then_its_reason_is_whole(
    shop: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    left = "(i=0; while [ $i -lt 20000 ]; do echo late; i=$((i+1)); done) >&2 &\n" * 4
    lines = f"echo 'fatal: the reason' >&2\n{left}sleep 0.05\nexit 128\n"
    program = Path(write(shop / "git.sh", f"#!/bin/sh\n{lines}"))
    program.chmod(0o755)
    monkeypatch.setattr(
        "mcp_json_yaml_toml.schemas.git_files.find_program", lambda _: str(program)
    )
    # One time, the two can miss each other by luck
    for version in range(12):
        associate(shop, entry("Orders", f"git+{HOST}/a.git#v{version}:a.json", "**"))

        assert "fatal: the reason" in validate(shop)["schema_message"]


SSH = """#!/bin/sh
[ "$1" = -G ] && exit 0
for command; do :; done
{answer}
"""


def test_repository_when_it_is_reached_by_ssh_then_the_users_ssh_command_is_used(
    host: GitHost, shop: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    host.publish("orders", ORDERS)
    monkeypatch.delenv("GIT_ALLOW_PROTOCOL")
    answer = f'cd "{host.repositories}"; exec git upload-pack orders.git'
    ssh = Path(write(shop / "ssh.sh", SSH.format(answer=answer)))
    ssh.chmod(0o755)
    monkeypatch.setenv("GIT_SSH_COMMAND", str(ssh))
    url = "git+ssh://git@git.example.com/team/orders.git"
    extend(shop, url)
    found = validate(shop)
    write(ssh, SSH.format(answer="echo 'Permission denied (publickey).' >&2; exit 255"))
    extend(shop, f"{url}#v1")

    refused = validate(shop)

    assert found["schema_message"] == breaks("string")
    assert (
        "Permission denied (publickey).; fatal: Could not" in refused["schema_message"]
    )


@pytest.mark.parametrize(
    ("name", "content", "result"),
    [
        ("data/orders/a.json", '{"id": 7}', "invalid"),
        ("data/orders/b.json", '{"id": "7"}', "valid"),
        ("data/returns/a.json", '{"id": 7}', "not checked"),
    ],
)
def test_refresh_when_it_fails_then_no_reader_says_anything_of_it(
    host: GitHost,
    shop: Path,
    wait: Callable[[float], None],
    capsys: pytest.CaptureFixture[str],
    name: str,
    content: str,
    result: str,
) -> None:
    host.publish("orders", ORDERS, "v1")
    host.publish("product", {SIDE_FILE: extends(f"git+{HOST}/orders.git#v1")}, "v4")
    extend(shop, f"git+{HOST}/product.git#v4")
    file = str(shop / name)

    def ask_all() -> dict[str, Any]:
        # The check after an edit tells an error once, until the file was right again
        write(shop / name, "{}")
        hook_report(shop, name)
        write(shop / name, content)
        return {
            "after an edit": hook_report(shop, name),
            "validate": validate(shop, name),
            "check": (check_files([file]), capsys.readouterr().out),
            "find": data_schema("find", file),
            "schema": data(file, data_type="schema"),
            "outline": data(file),
        }

    before = ask_all()
    order = entry("Order", "../contracts/order.schema.json", "data/**")
    changed = {
        ".schemas/catalog.json": catalog(order),
        "contracts/order.schema.json": id_is("boolean"),
    }
    host.publish("orders", changed, "v1")
    host.repositories.rename(shop / "gone")
    wait(HOUR)
    failed = ask_all()
    (shop / "gone").rename(host.repositories)
    within_a_minute = ask_all()
    wait(61)
    refreshed = ask_all()

    assert before["validate"]["schema_check"] == result
    assert failed == before
    assert within_a_minute == before
    assert [reader for reader in before if refreshed[reader] == before[reader]] == []


def test_refresh_when_the_first_of_two_repositories_fails_then_the_second_one_is_new(
    host: GitHost, shop: Path, wait: Callable[[float], None]
) -> None:
    host.publish("orders", ORDERS, "v1")
    product = extends(f"git+{HOST}/orders.git#v1")
    old = host.publish("product", {SIDE_FILE: product}, "v4")
    extend(shop, f"git+{HOST}/product.git#v4")
    validate(shop)
    host.publish("product", {SIDE_FILE: extends()}, "v4")
    new = host.publish("orders", {"contracts/order.schema.json": id_is("null")}, "v1")
    host.rename("product", "gone")
    wait(HOUR)

    result = validate(shop)
    host.rename("gone", "product")
    within_a_minute = validate(shop)
    wait(61)

    assert result["schema_message"] == breaks("null")
    assert f"product.git#{old}:" in result["schema_info"]["extended_by"]
    assert f"orders.git#{new}:" in result["schema_info"]["url"]
    assert within_a_minute == result
    assert validate(shop)["schemas_found"] == 0


def test_hook_when_a_schema_is_implied_then_names_what_implies_it_and_an_unknown_key(
    shop: Path, manager: SchemaManager
) -> None:
    place = write(shop / SIDE_FILE, '{"future": true}')
    public = Path(write(shop / "public.json", id_is("string"))).as_uri()
    write(manager.catalog_path, catalog(entry("Public", public, "a.json")))
    path = shop / "data/orders/a.json"

    told = hook_report(shop)

    assert told.startswith(f"{path}: breaks its implied schema: {breaks('string')}\n")
    assert f"The file {path} associated schema Public is implied by" in told
    assert f"{NO_EFFECT}{place}: $.future." in told


def test_refresh_when_it_fails_and_the_saved_commit_lacks_the_file_then_says_which_it_is(
    host: GitHost, shop: Path, wait: Callable[[float], None]
) -> None:
    saved = host.publish("orders", ORDERS, "v1")
    refund = f"git+{HOST}/orders.git#v1:contracts/refund.schema.json"
    associate(shop, entry("Refund", refund, "**"))
    before = validate(shop)
    host.publish("orders", {"contracts/refund.schema.json": id_is("string")}, "v1")
    host.rename("orders", "gone")
    wait(HOUR)

    after = validate(shop)
    told = hook_report(shop)

    assert after == before
    place = f"#{saved}:contracts/refund.schema.json"
    for text in (after["schema_message"], told):
        assert f"{place}, named by {shop / '.schemas/catalog.json'}): the" in text
        assert "the commit has no such" in text


@pytest.mark.parametrize(("names_tag", "wanted"), [(True, "null"), (False, "string")])
def test_association_when_the_owner_moves_a_tag_then_only_one_with_its_name_follows(
    host: GitHost,
    shop: Path,
    wait: Callable[[float], None],
    names_tag: bool,
    wanted: str,
) -> None:
    path = "contracts/order.schema.json"
    commit = host.publish("orders", ORDERS, "v1")
    url = f"git+{HOST}/orders.git#{'v1' if names_tag else commit}:{path}"
    data_schema("associate", str(shop / "data/orders/a.json"), schema_url=url)
    validate(shop)
    host.publish("orders", {path: id_is("null")}, "v1")
    wait(HOUR)

    result = validate(shop)

    assert result["schema_message"] == breaks(wanted)


def test_refresh_when_it_fails_and_two_schemas_fit_then_the_saved_commit_is_named(
    host: GitHost, shop: Path, wait: Callable[[float], None]
) -> None:
    saved = host.publish("orders", ORDERS)
    billing = host.publish("billing", ORDERS)
    extend(shop, f"git+{HOST}/orders.git", f"git+{HOST}/billing.git")
    validate(shop)
    host.publish("orders", {".schemas/catalog.json": catalog()})
    host.rename("orders", "gone")
    wait(HOUR)

    result = validate(shop)
    told = hook_report(shop)

    assert result["schemas_found"] == 2
    for text in (result["schema_message"], told):
        assert "2 schemas fit this file equally" in text
        assert f"orders.git#{saved}:" in text
        assert f"billing.git#{billing}:" in text


@pytest.mark.parametrize(
    ("schema", "state"),
    [
        ("[", "The schema cannot be used. "),
        ('{"$ref": "other.json"}', "The file was not fully checked: "),
        (
            '{"properties": {"id": {"type": "string"}, "by": {"$ref": "other.json"}}}',
            ".id is 7, and the schema takes a string.",
        ),
    ],
)
def test_refresh_when_it_fails_and_the_saved_schema_cannot_be_used_then_says_why(
    host: GitHost, shop: Path, wait: Callable[[float], None], schema: str, state: str
) -> None:
    saved = host.publish("orders", {**ORDERS, "contracts/order.schema.json": schema})
    extend(shop, f"git+{HOST}/orders.git")
    write(shop / "data/orders/a.json", '{"id": 7, "by": "x"}')
    validate(shop)
    host.publish("orders", {"contracts/order.schema.json": id_is("integer")})
    host.rename("orders", "gone")
    wait(HOUR)

    told = hook_report(shop)

    assert state in told
    assert f"orders.git#{saved}:contracts/order.schema.json" in told


def test_fetch_when_it_failed_then_the_next_try_is_a_minute_later(
    host: GitHost, shop: Path, wait: Callable[[float], None]
) -> None:
    extend(shop, f"git+{HOST}/orders.git")
    first = validate(shop)
    host.publish("orders", ORDERS)

    within_a_minute = validate(shop)
    wait(61)

    assert "does not appear to be a git repository" in first["schema_message"]
    assert within_a_minute == first
    assert validate(shop)["schema_check"] == "invalid"


@pytest.mark.parametrize(
    ("seconds", "reason"), [(0, "no time left"), (1, "the Git server took too long")]
)
def test_fetch_when_it_had_little_time_then_the_next_check_tries_again(
    host: GitHost,
    shop: Path,
    monkeypatch: pytest.MonkeyPatch,
    seconds: float,
    reason: str,
) -> None:
    host.publish("orders", ORDERS)
    extend(shop, f"git+{HOST}/orders.git")
    write(host.settings, f"{SETTINGS}{NO_ANSWER}")
    with monkeypatch.context() as patch:
        patch.setattr("mcp_json_yaml_toml.schemas.manager.FETCH_SECONDS", seconds)
        first = validate(shop)
    write(host.settings, SETTINGS)

    assert reason in first["schema_message"]
    assert validate(shop)["schema_check"] == "invalid"


@pytest.mark.parametrize(
    ("seconds", "then"), [(6.5, breaks("string")), (2, "the Git server took too long")]
)
def test_fetch_when_it_took_too_long_then_a_check_with_more_than_twice_the_time_tries_again(
    host: GitHost,
    shop: Path,
    monkeypatch: pytest.MonkeyPatch,
    seconds: float,
    then: str,
) -> None:
    host.publish("orders", ORDERS)
    extend(shop, f"git+{HOST}/orders.git")
    write(host.settings, f"{SETTINGS}{NO_ANSWER}")
    # The fetch gets what is left of this, and a slow computer needs some before it
    monkeypatch.setattr("mcp_json_yaml_toml.tools.hook.QUICK_FETCH_SECONDS", 2)
    monkeypatch.setattr("mcp_json_yaml_toml.schemas.manager.FETCH_SECONDS", seconds)

    after_edit = hook_report(shop)
    write(host.settings, SETTINGS)
    result = validate(shop)

    assert "the Git server took too long" in after_edit
    assert "validate asks again at once" in after_edit
    assert then in result["schema_message"]


def test_fetch_when_it_took_too_long_then_no_reply_cuts_the_message(
    host: GitHost,
    shop: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    # The longest address in docs/schema-choice.md. A reply about the side file cuts what
    # it says about an address if both are too long together
    address = f"git+{HOST}/orders.git#v2:contracts/order.schema.json"
    host.publish("orders", ORDERS, "v2")
    write(host.settings, f"{SETTINGS}{NO_ANSWER}")
    monkeypatch.setattr("mcp_json_yaml_toml.tools.hook.QUICK_FETCH_SECONDS", 1)
    monkeypatch.setattr("mcp_json_yaml_toml.schemas.manager.FETCH_SECONDS", 1)
    extend(shop, address)

    validated = validate(shop, SIDE_FILE)["schema_message"]
    after_edit = hook_report(shop, SIDE_FILE)
    check_files([str(shop / SIDE_FILE)])

    for reply in (validated, after_edit, capsys.readouterr().out):
        assert f"{address}: the Git server took too long" in reply
        assert "[...]" not in reply


def test_refresh_when_the_server_hangs_then_it_takes_less_time_than_a_first_fetch(
    host: GitHost,
    shop: Path,
    monkeypatch: pytest.MonkeyPatch,
    wait: Callable[[float], None],
) -> None:
    saved = host.publish("orders", ORDERS)
    extend(shop, f"git+{HOST}/orders.git")
    validate(shop)
    wait(HOUR)
    write(host.settings, f"{SETTINGS}{NO_ANSWER}")
    host.publish("orders", {"contracts/order.schema.json": id_is("null")})
    monkeypatch.setattr("mcp_json_yaml_toml.schemas.git_files.QUICK_FETCH_SECONDS", 1)
    started = time.monotonic()

    result = validate(shop)

    assert time.monotonic() - started < 4
    assert result["schema_message"] == breaks("string")
    assert f"orders.git#{saved}:" in result["schema_info"]["url"]


def test_refresh_when_a_first_fetch_before_it_was_slow_then_it_has_its_own_time(
    host: GitHost,
    shop: Path,
    monkeypatch: pytest.MonkeyPatch,
    wait: Callable[[float], None],
) -> None:
    host.publish("orders", ORDERS)
    extend(shop, f"git+{HOST}/orders.git")
    validate(shop)
    new = host.publish("orders", {"README.md": "A new commit"})
    host.publish("product", {SIDE_FILE: extends(f"git+{HOST}/orders.git")}, "v5")
    extend(shop, f"git+{HOST}/product.git#v5")
    wait(HOUR)
    slow = 'packObjectsHook = "case $PWD in *product*) sleep 1.2;; esac;"'
    write(host.settings, f"{SETTINGS}{slow}")
    monkeypatch.setattr("mcp_json_yaml_toml.schemas.git_files.QUICK_FETCH_SECONDS", 2)

    result = validate(shop)

    assert f"orders.git#{new}:" in result["schema_info"]["url"]


def test_refresh_when_a_download_before_it_was_slow_then_it_has_its_own_time(
    host: GitHost,
    shop: Path,
    tmp_path: Path,
    wait: Callable[[float], None],
    mocker: MockerFixture,
) -> None:
    def hang(_: httpx.Request) -> httpx.Response:
        wait(9)
        raise httpx.ConnectTimeout("too slow")

    host.publish("orders", ORDERS)
    order = f"git+{HOST}/orders.git#main:contracts/order.schema.json"
    own = write(tmp_path / "own.json", catalog(entry("Order", order, "**")))
    data_schema("add_catalog", name="own", uri=Path(own).as_uri())
    validate(shop)
    mocker.patch("httpx.HTTPTransport.handle_request", side_effect=hang)
    data_schema("add_catalog", name="slow", uri="https://slow.example.com/catalog.json")
    host.publish("orders", {"contracts/order.schema.json": id_is("null")})
    wait(HOUR)

    assert validate(shop)["schema_message"] == breaks("null")


def test_refresh_when_one_repository_hangs_then_the_next_ones_get_no_time(
    host: GitHost,
    shop: Path,
    monkeypatch: pytest.MonkeyPatch,
    wait: Callable[[float], None],
) -> None:
    saved = host.publish("orders", ORDERS)
    host.publish("product", {SIDE_FILE: extends(f"git+{HOST}/orders.git")})
    extend(shop, f"git+{HOST}/product.git")
    validate(shop)
    wait(HOUR)
    hangs = 'packObjectsHook = "case $PWD in *product*) sleep 5;; esac;"'
    write(host.settings, f"{SETTINGS}{hangs}")
    host.publish("product", {"README.md": "A new commit, so that the server sends one"})
    host.publish("orders", {"contracts/order.schema.json": id_is("null")})
    monkeypatch.setattr("mcp_json_yaml_toml.schemas.git_files.QUICK_FETCH_SECONDS", 2)

    result = validate(shop)

    assert result["schema_message"] == breaks("string")
    assert f"orders.git#{saved}:" in result["schema_info"]["url"]


def test_outline_when_the_server_hangs_then_it_comes_soon(
    host: GitHost, shop: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    host.publish("orders", ORDERS)
    extend(shop, f"git+{HOST}/orders.git")
    write(host.settings, f"{SETTINGS}{NO_ANSWER}")
    monkeypatch.setattr(
        "mcp_json_yaml_toml.services.get_operations.QUICK_FETCH_SECONDS", 1
    )
    file = str(shop / "data/orders/a.json")
    started = time.monotonic()

    without_a_copy = to_jsonable_python(data(file))

    assert time.monotonic() - started < 4
    assert without_a_copy["result"]
    assert "took too long" in without_a_copy["schema_info"]["problem"]


def test_copy_when_the_clock_was_ahead_then_the_server_is_asked_again(
    host: GitHost, shop: Path, wait: Callable[[float], None]
) -> None:
    host.publish("orders", ORDERS)
    extend(shop, f"git+{HOST}/orders.git")
    wait(30 * 24 * HOUR)
    validate(shop)
    host.publish("orders", {"contracts/order.schema.json": id_is("boolean")})
    wait(-30 * 24 * HOUR)

    asked_again = validate(shop)
    host.publish("orders", {"contracts/order.schema.json": id_is("null")})

    assert asked_again["schema_message"] == breaks("boolean")
    assert validate(shop) == asked_again


def test_refresh_when_this_computer_cannot_keep_it_then_the_saved_commit_counts(
    host: GitHost,
    shop: Path,
    wait: Callable[[float], None],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    saved = host.publish("orders", ORDERS)
    extend(shop, f"git+{HOST}/orders.git")
    validate(shop)
    host.publish("orders", {"contracts/order.schema.json": id_is("null")})
    wait(HOUR)

    def refuse(*_: object) -> str:
        raise PermissionError(13, "Permission denied")

    monkeypatch.setattr("mcp_json_yaml_toml.schemas.git_files.fetch", refuse)

    result = validate(shop)

    assert result["schema_message"] == breaks("string")
    assert f"orders.git#{saved}:" in result["schema_info"]["url"]


def test_fetch_when_this_computer_cannot_keep_it_then_says_why(
    host: GitHost, shop: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    host.publish("orders", ORDERS)
    extend(shop, f"git+{HOST}/orders.git")

    def refuse(*_: object) -> str:
        raise PermissionError(13, "Permission denied")

    monkeypatch.setattr("mcp_json_yaml_toml.schemas.git_files.fetch", refuse)

    message = validate(shop)["schema_message"]

    assert "this computer could not fetch or keep it: [Errno 13]" in message


TWO_SCHEMAS = {
    ".schemas/catalog.json": catalog(
        entry("Order", "../order.json", "data/orders/a.json"),
        entry("Return", "../return.json", "data/orders/b.json"),
    ),
    "order.json": id_is("string"),
    "return.json": id_is("boolean"),
}


@pytest.mark.parametrize("wanted", ["boolean", "null"])
def test_refresh_when_it_works_then_the_schemas_of_other_files_are_there_too(
    host: GitHost, shop: Path, wait: Callable[[float], None], wanted: str
) -> None:
    host.publish("orders", TWO_SCHEMAS)
    extend(shop, f"git+{HOST}/orders.git")
    write(shop / "data/orders/b.json", '{"id": 7}')
    validate(shop)
    validate(shop, "data/orders/b.json")
    changed = {"order.json": id_is("array"), "return.json": id_is(wanted)}
    new = host.publish("orders", changed)
    wait(HOUR)
    asked = host.was_asked_for("orders")
    validate(shop)
    # For the commit, and for the files that are new in it
    assert host.was_asked_for("orders") == asked + 2
    host.rename("orders", "gone")

    result = validate(shop, "data/orders/b.json")

    assert result["schema_message"] == breaks(wanted)
    assert new in result["schema_info"]["url"]


def let_it_send_once(host: GitHost, folder: Path) -> Path:
    """Let HOST send one pack and then no more. The file that it makes says that it did."""
    sent = folder / "sent"
    once = Path(
        write(
            folder / "once.sh",
            f"#!/bin/sh\ntest ! -e '{sent}' && touch '{sent}' && exec \"$@\"\n",
        )
    )
    once.chmod(0o755)
    write(host.settings, f"{SETTINGS}packObjectsHook = {once}")
    return sent


def test_refresh_when_it_ends_before_the_files_are_there_then_the_old_commit_counts(
    host: GitHost, shop: Path, wait: Callable[[float], None]
) -> None:
    old = host.publish("orders", ORDERS)
    extend(shop, f"git+{HOST}/orders.git")
    validate(shop)
    new = host.publish("orders", {"contracts/order.schema.json": id_is("boolean")})
    sent = let_it_send_once(host, shop)
    wait(HOUR)

    result = validate(shop)
    later = validate(shop)
    write(host.settings, SETTINGS)
    wait(61)

    assert sent.exists()
    assert result["schema_message"] == breaks("string")
    assert later == result
    assert old in result["schema_info"]["url"]
    assert new in validate(shop)["schema_info"]["url"]


@pytest.mark.parametrize(
    ("added", "others_checked"),
    [(".schemas/other.json", 0), (".schemas/other.json", 1), (SIDE_FILE, 0)],
)
def test_refresh_when_it_ends_before_an_added_file_is_there_then_the_old_commit_counts(
    host: GitHost,
    shop: Path,
    wait: Callable[[float], None],
    added: str,
    others_checked: int,
) -> None:
    address = "https://schemas.example.com/order.json"
    files = {
        ".schemas/catalog.json": catalog(entry("Order", address, "data/orders/*")),
        ".schemas/order.json": json.dumps(
            {"$id": address} | json.loads(id_is("string"))
        ),
    }
    old = host.publish("orders", files)
    extend(shop, f"git+{HOST}/orders.git")
    validate(shop)
    write(shop / "other.json", "{}")
    for _ in range(others_checked):
        old = host.publish("orders", {})
        wait(HOUR)
        validate(shop, "other.json")
    new = host.publish("orders", {added: '{"extends": []}'})
    sent = let_it_send_once(host, shop)
    wait(HOUR)

    result = validate(shop)
    write(host.settings, SETTINGS)
    wait(61)

    assert sent.exists()
    assert result["schema_message"] == breaks("string")
    assert old in result["schema_info"]["file"]
    assert new in validate(shop)["schema_info"]["file"]


@pytest.mark.parametrize(("minutes", "then"), [(50, "boolean"), (60, "string")])
def test_refresh_when_the_server_is_slow_then_the_next_check_goes_on_with_it(
    host: GitHost,
    shop: Path,
    monkeypatch: pytest.MonkeyPatch,
    wait: Callable[[float], None],
    minutes: int,
    then: str,
) -> None:
    host.publish("orders", ORDERS)
    extend(shop, f"git+{HOST}/orders.git")
    validate(shop)
    host.publish("orders", {"contracts/order.schema.json": id_is("boolean")})
    wait(HOUR)
    # Time for one of the two answers that a new commit takes
    write(host.settings, f'{SETTINGS}packObjectsHook = "sleep 1.2;"')
    monkeypatch.setattr("mcp_json_yaml_toml.schemas.manager.FETCH_SECONDS", 2)

    first = validate(shop)
    host.publish("orders", {"contracts/order.schema.json": id_is("null")})
    wait(minutes * 60)
    second = validate(shop)
    write(host.settings, SETTINGS)
    wait(11 * 60)
    third = validate(shop)

    for result, wanted in ((first, "string"), (second, then), (third, "null")):
        assert result["schema_message"] == breaks(wanted)


def test_refresh_when_the_server_hangs_then_the_old_commit_counts_without_a_catalog(
    host: GitHost,
    shop: Path,
    monkeypatch: pytest.MonkeyPatch,
    wait: Callable[[float], None],
) -> None:
    """A file that a commit does not have is not in the cache, so Git looks for it."""
    orders = host.publish("orders", ORDERS)
    side_file = extends(f"git+{HOST}/orders.git")
    product = host.publish("product", {SIDE_FILE: side_file})
    extend(shop, f"git+{HOST}/product.git")
    validate(shop)
    wait(HOUR)
    write(host.settings, f"{SETTINGS}{NO_ANSWER}")
    host.publish("product", {"README.md": "A new commit, so that the server sends one"})
    host.publish("orders", {"contracts/order.schema.json": id_is("null")})
    monkeypatch.setattr("mcp_json_yaml_toml.schemas.manager.FETCH_SECONDS", 1)

    result = validate(shop)

    assert result["schema_message"] == breaks("string")
    assert f"orders.git#{orders}:" in result["schema_info"]["url"]
    assert f"product.git#{product}:" in result["schema_info"]["extended_by"]


def test_refresh_when_the_time_is_too_short_for_all_files_then_checks_share_them(
    host: GitHost,
    shop: Path,
    monkeypatch: pytest.MonkeyPatch,
    wait: Callable[[float], None],
) -> None:
    host.publish("orders", TWO_SCHEMAS)
    extend(shop, f"git+{HOST}/orders.git")
    write(shop / "data/orders/b.json", '{"id": 7}')
    validate(shop)
    validate(shop, "data/orders/b.json")
    new = {path: f"{content} " for path, content in TWO_SCHEMAS.items()}
    host.publish("orders", new | {"order.json": id_is("null")})
    wait(HOUR)
    slow = shop / "slow.sh"
    lines = f"'{slow}'.$$"
    write(
        slow,
        f"#!/bin/sh\ncat > {lines}\nfor id in $(grep -oE '^[0-9a-f]+' {lines})\n"
        f'do sleep 0.6\ndone\nexec "$@" < {lines}\n',
    )
    slow.chmod(0o755)
    write(host.settings, f"{SETTINGS}packObjectsHook = {slow}")
    monkeypatch.setattr("mcp_json_yaml_toml.schemas.manager.FETCH_SECONDS", 1.6)
    monkeypatch.setattr("mcp_json_yaml_toml.schemas.git_files.FILES_TOGETHER", 1)

    messages = []
    for _ in range(6):
        messages.append(validate(shop)["schema_message"])
        wait(61)  # Otherwise a stall of the server would fail the checks after it too

    assert messages[0] == breaks("string")
    assert messages[-1] == breaks("null")


def test_refresh_when_a_fetch_of_files_takes_all_of_the_time_then_they_are_kept(
    host: GitHost,
    shop: Path,
    monkeypatch: pytest.MonkeyPatch,
    wait: Callable[[float], None],
) -> None:
    def run_slowly(*args: Any, **options: Any) -> subprocess.CompletedProcess[bytes]:
        done = run_git(*args, **options)
        if "fetch" in args and options["objects"]:
            wait(40)
        return done

    host.publish("orders", TWO_SCHEMAS)
    extend(shop, f"git+{HOST}/orders.git")
    write(shop / "data/orders/b.json", '{"id": 7}')
    for name in ("data/orders/a.json", "data/orders/b.json"):
        validate(shop, name)
    changed = {"order.json": id_is("null"), "return.json": id_is("array")}
    host.publish("orders", changed)
    wait(2 * HOUR)
    monkeypatch.setattr("mcp_json_yaml_toml.schemas.git_files.run_git", run_slowly)

    result = validate(shop, "data/orders/b.json")

    assert result["schema_message"] == breaks("array")


def test_refresh_when_an_unfinished_one_lost_a_part_then_it_starts_again(
    host: GitHost,
    shop: Path,
    manager: SchemaManager,
    monkeypatch: pytest.MonkeyPatch,
    wait: Callable[[float], None],
) -> None:
    host.publish("orders", ORDERS)
    extend(shop, f"git+{HOST}/orders.git")
    validate(shop)
    new = host.publish("orders", {"contracts/order.schema.json": id_is("boolean")})
    wait(HOUR)
    write(host.settings, f'{SETTINGS}packObjectsHook = "sleep 1.2;"')
    with monkeypatch.context() as patch:
        patch.setattr("mcp_json_yaml_toml.schemas.manager.FETCH_SECONDS", 2)
        assert validate(shop)["schema_message"] == breaks("string")
    write(host.settings, SETTINGS)
    [damaged] = manager.git_files.cache.glob(f"*/{new}.git/HEAD")
    damaged.unlink()

    result = validate(shop)

    assert result["schema_message"] == breaks("boolean")


def test_cache_when_the_power_is_cut_then_no_file_in_it_is_empty(
    host: GitHost, shop: Path, manager: SchemaManager, monkeypatch: pytest.MonkeyPatch
) -> None:
    on_the_disk = set()
    fsync = os.fsync

    def note_and_sync(file: Any) -> None:
        on_the_disk.add(os.fstat(file.fileno()).st_ino)
        fsync(file)

    monkeypatch.setattr(os, "fsync", note_and_sync)
    host.publish("orders", ORDERS)
    extend(shop, f"git+{HOST}/orders.git")

    validate(shop)

    [folder] = manager.git_files.cache.glob("*")
    files = [path for path in folder.rglob("*") if path.is_file()]
    # Git writes the files in objects/pack to the disk by itself
    ours = {path for path in files if path.parent.name != "pack"}
    assert {"HEAD", "config"} < {path.name for path in ours}
    assert {path for path in ours if path.stat().st_ino not in on_the_disk} == set()


def test_cache_when_files_are_fetched_later_then_the_folder_that_others_read_has_one_pack(
    host: GitHost, shop: Path, manager: SchemaManager, wait: Callable[[float], None]
) -> None:
    first = host.publish("orders", TWO_SCHEMAS)
    extend(shop, f"git+{HOST}/orders.git")
    write(shop / "data/orders/b.json", '{"id": 7}')
    for name in ("data/orders/a.json", "data/orders/b.json"):
        validate(shop, name)
    changed = {"order.json": id_is("null"), "return.json": id_is("array")}
    second = host.publish("orders", changed)
    wait(2 * HOUR)

    result = validate(shop, "data/orders/b.json")

    assert result["schema_message"] == breaks("array")
    # On Windows, Git fails if it has to write a pack that another Git is reading
    packs = manager.git_files.cache.glob("*/*.git/objects/pack/*.pack")
    folders = sorted(pack.parents[2].name for pack in packs)
    assert folders == sorted([f"{first}.git", f"{second}.git"])


@pytest.mark.parametrize("pinned", [True, False])
def test_copy_when_a_part_of_it_is_gone_then_it_is_fetched_again(
    host: GitHost, shop: Path, manager: SchemaManager, pinned: bool
) -> None:
    commit = host.publish("orders", TWO_SCHEMAS)
    ref = f"#{commit}" if pinned else ""
    extend(shop, f"git+{HOST}/orders.git{ref}")
    write(shop / "data/orders/b.json", '{"id": 7}')
    validate(shop)
    [damaged] = manager.git_files.cache.glob("*/*.git/HEAD")
    damaged.unlink()

    result = validate(shop, "data/orders/b.json")

    assert result["schema_message"] == breaks("boolean")


def test_git_error_when_nothing_answers_then_it_is_the_same_at_each_try(
    host: GitHost, shop: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("GIT_ALLOW_PROTOCOL", "https")
    monkeypatch.setenv("NO_PROXY", "127.0.0.1")
    monkeypatch.setenv("no_proxy", "127.0.0.1")
    with socket.create_server(("127.0.0.1", 0)) as listener:
        port = listener.getsockname()[1]
    host.answer_from(f"https://127.0.0.1:{port}/", monkeypatch)
    extend(shop, f"git+{HOST}/orders.git")

    message = validate(shop)["schema_message"]

    # curl says "after 21 ms" here, and the time differs
    assert re.search(
        rf"Failed to connect to 127.0.0.1 port {port}\b(?! after)", message
    )


def test_hook_when_there_are_many_errors_then_the_note_about_an_unknown_key_is_not_cut(
    host: GitHost, shop: Path
) -> None:
    keys = [f"{n}{'x' * 300}" for n in range(30)]
    texts = {key: {"type": "string"} for key in keys}
    schema = json.dumps({"properties": texts})
    host.publish("orders", {**ORDERS, "contracts/order.schema.json": schema})
    content = {"extends": [f"git+{HOST}/orders.git"], "future": True}
    place = write(shop / SIDE_FILE, json.dumps(content))
    write(shop / "data/orders/a.json", json.dumps(dict.fromkeys(keys, 1)))

    told = hook_report(shop)

    assert "more faults are not listed.\n" in told
    assert f"{NO_EFFECT}{place}: $.future." in told


def test_find_when_an_added_catalog_names_an_address_with_a_login_then_it_is_hidden(
    shop: Path,
) -> None:
    url = f"git+https://{SECRET}@git.example.com/orders.git#v1:order.json"
    own = write(shop / "own.json", catalog(entry("Order of Acme", url)))
    data_schema("add_catalog", name="own", uri=Path(own).as_uri())

    [found] = data_schema("find", schema_name="order of acme")["schemas"]

    assert found["url"] == "git+https://...@git.example.com/orders.git#v1:order.json"


def test_replacement_when_another_process_was_faster_then_its_folder_stays(
    host: GitHost, shop: Path, manager: SchemaManager
) -> None:
    commit = host.publish("orders", ORDERS)
    extend(shop, f"git+{HOST}/orders.git")
    validate(shop)
    [whole] = manager.git_files.cache.glob("*/*.git")
    write(shop / "mine/new.git/HEAD", "mine")

    replace_damaged(whole.parent, commit, shop / "mine/new.git", time.monotonic() + 60)

    assert (whole / "HEAD").read_text("utf-8") != "mine"


def test_copy_when_a_part_of_it_is_gone_on_a_drive_without_locks_then_it_is_replaced(
    host: GitHost, shop: Path, manager: SchemaManager, mocker: MockerFixture
) -> None:
    host.publish("orders", TWO_SCHEMAS)
    extend(shop, f"git+{HOST}/orders.git")
    write(shop / "data/orders/b.json", '{"id": 7}')
    validate(shop)
    [damaged] = manager.git_files.cache.glob("*/*.git/HEAD")
    damaged.unlink()
    no_locks = portalocker.LockException("No locks available")
    mocker.patch("portalocker.Lock.acquire", side_effect=no_locks)

    result = validate(shop, "data/orders/b.json")

    assert result["schema_message"] == breaks("boolean")


@pytest.mark.e2e
def test_copy_when_another_process_replaces_it_then_this_one_waits_and_uses_it(
    host: GitHost, shop: Path, manager: SchemaManager, tmp_path: Path
) -> None:
    host.publish("orders", TWO_SCHEMAS)
    extend(shop, f"git+{HOST}/orders.git")
    write(shop / "data/orders/b.json", '{"id": 7}')
    validate(shop)
    [head] = manager.git_files.cache.glob("*/*.git/HEAD")
    place = head.parent
    replacement = Path(shutil.copytree(place, tmp_path / "replacement.git"))
    write(replacement / "mark", "")
    head.unlink()

    with ThreadPoolExecutor(1) as this_one:
        with portalocker.Lock(place.with_suffix(".lock")):
            waiting = this_one.submit(validate, shop, "data/orders/b.json")
            with pytest.raises(TimeoutError):
                waiting.result(timeout=2)
            place.rename(tmp_path / "damaged.git")
            replacement.rename(place)
        result = waiting.result()

    assert result["schema_message"] == breaks("boolean")
    assert (place / "mark").exists()


def test_refresh_when_a_later_one_finishes_first_then_its_commit_stays(
    host: GitHost,
    shop: Path,
    manager: SchemaManager,
    monkeypatch: pytest.MonkeyPatch,
    wait: Callable[[float], None],
) -> None:
    host.publish("orders", ORDERS)
    extend(shop, f"git+{HOST}/orders.git")
    validate(shop)
    host.publish("orders", {"contracts/order.schema.json": id_is("boolean")})
    wait(HOUR)
    get_files = git_files.keep_files_of
    messages = []

    def get_files_slowly(*args: Any) -> None:
        monkeypatch.setattr(git_files, "keep_files_of", get_files)
        host.publish("orders", {"contracts/order.schema.json": id_is("null")})
        # The other one asked before this one wrote down its answer
        [unfinished] = manager.git_files.cache.glob("*/*.next")
        unfinished.unlink()
        messages.append(validate(shop)["schema_message"])
        get_files(*args)

    monkeypatch.setattr(git_files, "keep_files_of", get_files_slowly)

    messages += [validate(shop)["schema_message"] for _ in range(2)]

    assert messages == [breaks("null")] * 3


def test_cache_when_git_fetched_into_it_then_no_cleanup_of_git_runs_there(
    host: GitHost, shop: Path
) -> None:
    host.publish("orders", ORDERS)
    extend(shop, f"git+{HOST}/orders.git")
    write(host.settings, f"{SETTINGS}\n[maintenance]\nauto = true\n")

    validate(shop)

    log = host.log.read_text("utf-8")
    assert "fetch --quiet" in log
    assert "git maintenance" not in log


def test_file_when_an_address_has_the_id_of_a_tag_then_it_is_fetched_once(
    host: GitHost, shop: Path, wait: Callable[[float], None]
) -> None:
    host.publish("orders", ORDERS)
    place = f"--git-dir={host.repositories / 'orders.git'}"
    git(shop, place, "tag", "-am", "x", "v1")
    tag = git(shop, place, "rev-parse", "v1")
    extend(shop, f"git+{HOST}/orders.git#{tag}")
    first = validate(shop)
    host.rename("orders", "gone")
    wait(HOUR)

    later = validate(shop)

    assert first["schema_message"] == breaks("string")
    assert later == first


def test_hook_when_many_repositories_have_long_unknown_keys_then_the_error_is_not_cut(
    host: GitHost, shop: Path
) -> None:
    names = [f"{n:02}-{'component' * 20}" for n in range(13)]
    content = {"extends": [f"git+{HOST}/orders.git"], "key" * 200: 1}
    for name in names:
        host.publish(name, {SIDE_FILE: json.dumps(content)})
    host.publish("orders", ORDERS)
    extend(shop, *(f"git+{HOST}/{name}.git" for name in reversed(names)))
    validate(shop)

    told = hook_report(shop)

    assert f"{NO_EFFECT}git+{HOST}/00-" in told
    assert "; and 10 more." in told
    assert f"{shop / 'data/orders/a.json'}: breaks its schema (" in told
    assert breaks("string") in told


def test_copy_when_a_part_of_it_is_gone_offline_then_the_files_read_before_count(
    host: GitHost, shop: Path, manager: SchemaManager
) -> None:
    host.publish("orders", TWO_SCHEMAS)
    extend(shop, f"git+{HOST}/orders.git")
    write(shop / "data/orders/b.json", '{"id": 7}')
    validate(shop)
    [damaged] = manager.git_files.cache.glob("*/*.git/HEAD")
    damaged.unlink()
    host.rename("orders", "gone")

    never_read = validate(shop, "data/orders/b.json")

    assert "does not appear to be a git repository" in never_read["schema_message"]
    assert validate(shop)["schema_message"] == breaks("string")


def test_refresh_when_a_part_of_the_new_commit_is_gone_then_it_is_fetched_again(
    host: GitHost, shop: Path, manager: SchemaManager, wait: Callable[[float], None]
) -> None:
    host.publish("orders", ORDERS)
    extend(shop, f"git+{HOST}/orders.git")
    validate(shop)
    path = "contracts/order.schema.json"
    new = host.publish("orders", {path: id_is("boolean")})
    in_the_call(shop, f"git+{HOST}/orders.git#{new}:{path}")
    [damaged] = manager.git_files.cache.glob(f"*/{new}.git/HEAD")
    damaged.unlink()
    wait(HOUR)

    result = validate(shop)

    assert result["schema_message"] == breaks("boolean")


@pytest.mark.parametrize("protocol", [0, 2])
@pytest.mark.parametrize("own", ["sha1", "sha256"])
@pytest.mark.parametrize("form", ["sha1", "sha256"])
def test_repository_when_its_ids_have_another_form_than_new_ones_here_then_it_works(
    host: GitHost,
    shop: Path,
    monkeypatch: pytest.MonkeyPatch,
    form: str,
    own: str,
    protocol: int,
) -> None:
    by_id = "allowAnySHA1InWant = true"
    write(host.settings, f"{SETTINGS}{by_id}\n[protocol]\nversion = {protocol}\n")
    monkeypatch.setenv("GIT_DEFAULT_HASH", form)
    host.publish("orders", ORDERS)
    extend(shop, f"git+{HOST}/orders.git")
    monkeypatch.setenv("GIT_DEFAULT_HASH", own)

    assert validate(shop)["schema_message"] == breaks("string")


def test_catalog_when_it_is_shared_then_it_cannot_lead_to_a_file_on_this_computer(
    host: GitHost, shop: Path
) -> None:
    own = Path(write(shop / "own.schema.json", id_is("string"))).as_uri()
    host.publish("orders", {".schemas/catalog.json": catalog(entry("O", own, "**"))})
    extend(shop, f"git+{HOST}/orders.git")

    message = validate(shop)["schema_message"]

    assert f"({own}, named by git+{HOST}/orders.git#" in message
    assert "): a catalog in another repository names a file on this" in message


WEB_ADDRESS = "https://schemas.example.com/order.json"


@pytest.fixture
def offline(mocker: MockerFixture) -> None:
    """Let each download fail."""
    mocker.patch(
        "httpx.HTTPTransport.handle_request", side_effect=httpx.ConnectError("gone")
    )


@pytest.mark.usefixtures("offline")
@pytest.mark.parametrize(
    "url",
    [
        WEB_ADDRESS,
        "file:///home/me/order.json",
        "git+http://git.example.com/orders.git#v1:order.json",
        f"git+{HOST}/none.git#v1:order.json",
        f"git+{HOST}/none.git#v1",
    ],
)
def test_entry_when_its_address_cannot_be_used_then_each_check_names_its_catalog(
    host: GitHost, shop: Path, capsys: pytest.CaptureFixture[str], url: str
) -> None:
    order = catalog(entry("Order", url, "**"))
    commit = host.publish("product", {".schemas/catalog.json": order})
    extend(shop, f"git+{HOST}/product.git")
    path = str(shop / "data/orders/a.json")

    validated = validate(shop)
    check_files([path])

    named_by = f"git+{HOST}/product.git#{commit}:.schemas/catalog.json"
    read = to_jsonable_python(data(path, "id"))
    for schema_info in (validated["schema_info"], read["schema_info"]):
        assert schema_info["named_by"] == named_by
    for text in (
        validated["schema_message"],
        data(path, data_type="schema")["message"],
        capsys.readouterr().out,
        hook_report(shop),
    ):
        assert f"({url}" in text
        assert f", named by {named_by})" in text


@pytest.mark.usefixtures("offline")
def test_entry_when_its_catalog_is_two_repositories_away_then_only_it_is_named(
    host: GitHost, shop: Path
) -> None:
    order = catalog(entry("Order", WEB_ADDRESS, "**"))
    commit = host.publish("orders", {".schemas/catalog.json": order})
    host.publish("product", {SIDE_FILE: extends(f"git+{HOST}/orders.git")})
    extend(shop, f"git+{HOST}/product.git")

    message = validate(shop)["schema_message"]

    named_by = f"git+{HOST}/orders.git#{commit}:.schemas/catalog.json"
    assert f"({WEB_ADDRESS}, named by {named_by})" in message


@pytest.mark.parametrize("faulty", [".schemas/catalog.json", SIDE_FILE])
def test_catalog_when_the_fault_is_its_own_then_the_one_that_led_to_it_is_named_too(
    host: GitHost, shop: Path, faulty: str
) -> None:
    faulty_commit = host.publish("orders", {faulty: "{"})
    product = extends(f"git+{HOST}/orders.git")
    commit = host.publish("product", {SIDE_FILE: product})
    extend(shop, f"git+{HOST}/product.git")

    message = validate(shop)["schema_message"]

    url = f"git+{HOST}/orders.git#{faulty_commit}:{faulty}"
    named_by = f"git+{HOST}/product.git#{commit}:{SIDE_FILE}"
    assert f"({url}, named by {named_by})" in message


def test_file_when_a_shared_catalog_names_two_schemas_for_it_then_it_is_named(
    host: GitHost, shop: Path
) -> None:
    urls = [WEB_ADDRESS, "https://schemas.example.com/bill.json"]
    product = catalog(*(entry("Order", url, "**") for url in urls))
    commit = host.publish("product", {".schemas/catalog.json": product})
    extend(shop, f"git+{HOST}/product.git")

    named_by = f"git+{HOST}/product.git#{commit}:.schemas/catalog.json"
    for text in (validate(shop)["schema_message"], hook_report(shop)):
        for url in urls:
            assert f"({url}, named by {named_by})" in text


def test_file_when_many_shared_schemas_fit_then_the_hook_still_says_how_to_choose(
    host: GitHost, shop: Path
) -> None:
    names = [f"component-{n}" for n in range(20)]
    for name in names:
        host.publish(name, ORDERS)
    extend(shop, *(f"git+{HOST}/{name}.git" for name in names))

    text = hook_report(shop)

    assert "20 schemas fit this file equally" in text
    assert (
        f'data_schema action="find", file_path="{shop / "data/orders/a.json"}"' in text
    )


@pytest.mark.usefixtures("offline")
@pytest.mark.parametrize("url", [WEB_ADDRESS, f"git+{HOST}/none.git#v1"])
def test_entry_when_it_is_in_the_projects_own_catalog_then_its_path_is_named(
    shop: Path, url: str
) -> None:
    associate(shop, entry("Order", url, "**"))

    validated = validate(shop)

    own_catalog = str(shop / ".schemas/catalog.json")
    assert f"({url}" in validated["schema_message"]
    assert f", named by {own_catalog})" in validated["schema_message"]
    assert validated["schema_info"]["source"] == "project"
    assert validated["schema_info"]["named_by"] == own_catalog


def test_lookup_when_each_repository_is_slow_then_all_share_the_time(
    host: GitHost, shop: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    host.publish("orders", ORDERS)
    host.publish("product", {SIDE_FILE: extends(f"git+{HOST}/orders.git")})
    extend(shop, f"git+{HOST}/product.git")
    write(host.settings, f"{SETTINGS}{SLOW_ANSWER}")
    monkeypatch.setattr("mcp_json_yaml_toml.schemas.manager.FETCH_SECONDS", 1.5)
    started = time.monotonic()

    result = validate(shop)

    assert result["schema_check"] == "not checked"
    # Without a limit, it takes five answers
    assert time.monotonic() - started < 5 * 0.6


def test_edit_when_it_changes_several_files_then_their_repositories_share_the_time(
    host: GitHost, shop: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    names = ("orders", "billing")
    for name in names:
        host.publish(name, ORDERS)
        write(shop / f"{name}.json", "{}")
    extend(
        shop,
        *({"catalog": f"git+{HOST}/{n}.git", "files": [f"{n}.json"]} for n in names),
    )
    write(host.settings, f"{SETTINGS}{NO_ANSWER}")
    monkeypatch.setattr("mcp_json_yaml_toml.tools.hook.QUICK_FETCH_SECONDS", 1.5)
    started = time.monotonic()

    told = check_changed_files(str(shop), command=patch(*(f"{n}.json" for n in names)))

    assert time.monotonic() - started < 4
    assert told.count("took too long") == len(names)


def test_repositories_when_they_are_at_the_same_distance_then_git_asks_them_together(
    host: GitHost, shop: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    names = ("orders", "billing", "stock")
    other = catalog(entry("Other", "other.json", "other.json"))
    for name in names:
        host.publish(name, {".schemas/catalog.json": other})
    extend(shop, *(f"git+{HOST}/{name}.git" for name in names))
    write(host.settings, f"{SETTINGS}{SLOW_ANSWER}")
    monkeypatch.setattr("mcp_json_yaml_toml.schemas.manager.FETCH_SECONDS", 3)

    result = validate(shop)

    assert "No schema" in result["schema_message"]


def test_cache_when_it_cannot_be_written_then_the_copies_last_for_the_session(
    host: GitHost, shop: Path, manager: SchemaManager
) -> None:
    write(manager.cache_dir / "git", "a file, where a folder has to be")
    host.publish("orders", ORDERS)
    extend(shop, f"git+{HOST}/orders.git")

    first = validate(shop)
    asked = host.was_asked_for("orders")

    assert first["schema_message"] == breaks("string")
    assert validate(shop) == first
    assert host.was_asked_for("orders") == asked


def test_cache_when_it_can_only_be_read_then_its_copies_count(
    host: GitHost, shop: Path, manager: SchemaManager, monkeypatch: pytest.MonkeyPatch
) -> None:
    host.publish("orders", ORDERS)
    extend(shop, f"git+{HOST}/orders.git")
    first = validate(shop)
    host.rename("orders", "gone")
    make_folder = tempfile.TemporaryDirectory
    cache = manager.git_files.cache

    def refuse_the_cache(**options: Any) -> tempfile.TemporaryDirectory[str]:
        if options.get("dir") == cache:
            raise PermissionError(30, "Read-only file system")
        return make_folder(**options)

    monkeypatch.setattr(tempfile, "TemporaryDirectory", refuse_the_cache)
    manager.git_files = GitFiles(cache)

    result = validate(shop)

    assert result["schema_message"] == first["schema_message"]
    assert not Path(result["schema_file"]).is_relative_to(cache)


def test_git_when_a_hook_names_the_users_repository_then_nothing_is_written_to_it(
    host: GitHost, shop: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    host.publish("orders", ORDERS)
    extend(shop, f"git+{HOST}/orders.git")
    commit(shop)
    own = shop / ".git"
    before = {path: path.read_bytes() for path in own.rglob("*") if path.is_file()}
    places = {
        "GIT_DIR": own,
        "GIT_COMMON_DIR": own,
        "GIT_WORK_TREE": shop,
        "GIT_INDEX_FILE": own / "index",
        "GIT_OBJECT_DIRECTORY": own / "objects",
        "GIT_SHALLOW_FILE": own / "shallow",
    }
    for name, place in places.items():
        monkeypatch.setenv(name, str(place))

    result = validate(shop)

    assert result["schema_message"] == breaks("string")
    assert before == {
        path: path.read_bytes() for path in own.rglob("*") if path.is_file()
    }


ADDRESS_FORMS = (
    "'git+https://host/team/repository.git#version, "
    "git+ssh://git@host/team/repository.git#version, or a path from the folder of this "
    "file, such as ../contracts' was expected"
)


# Two catalogs for the same file, in a folder of its own and beside that of the project
PARTS = {
    "my lib/.schemas/catalog.json": catalog(
        entry("Order", "../order.json", "data/orders/*")
    ),
    "my lib/order.json": id_is("string"),
    ".schemas/shared.json": catalog(
        entry("Order", "../my%20lib/order.json", "data/orders/*")
    ),
}


@pytest.mark.e2e
@pytest.mark.parametrize(
    ("named", "place"),
    [
        ("../my%20lib", "my lib/.schemas/catalog.json"),
        ("../my lib/", "my lib/.schemas/catalog.json"),
        ("shared.json", ".schemas/shared.json"),
    ],
)
def test_file_when_the_side_file_names_a_path_then_the_catalog_there_counts(
    shop: Path, named: str, place: str
) -> None:
    for name, content in PARTS.items():
        write(shop / name, content)
    extend(shop, named)

    result = validate(shop)

    assert result["schema_message"] == breaks("string")
    assert result["schema_info"]["named_by"] == str(shop / place)


@pytest.mark.parametrize(
    "named",
    [
        "../my%20lib",
        "shared.json",
        f"git+{HOST}/parts.git#v1:my%20lib",
        f"git+{HOST}/parts.git#v1:my%20lib/",
        f"git+{HOST}/parts.git#v1:.schemas/shared.json",
    ],
)
def test_file_when_a_shared_side_file_names_a_path_then_it_stays_in_the_commit(
    host: GitHost, shop: Path, named: str
) -> None:
    commit = host.publish("parts", {**PARTS, SIDE_FILE: extends(named)}, "v1")
    host.publish("parts", {"my lib/order.json": id_is("boolean")})
    extend(shop, f"git+{HOST}/parts.git#v1")

    result = validate(shop)

    assert result["schema_message"] == breaks("string")
    url = f"git+{HOST}/parts.git#{commit}:my%20lib/order.json"
    assert result["schema_info"]["url"] == url


@pytest.mark.e2e
def test_side_file_when_a_path_leaves_the_repository_then_the_reply_names_both(
    shop: Path,
) -> None:
    for name, content in PARTS.items():
        write(shop.parent / name, content)
    extend(shop, "../../my%20lib")
    without_a_repository = validate(shop)
    (shop / ".git").mkdir()

    result = validate(shop)

    assert without_a_repository["schema_check"] == "invalid"
    assert result["schema_check"] == "not checked"
    named = f"(../../my%20lib, named by {shop / SIDE_FILE}): "
    place = shop.parent / "my lib/.schemas/catalog.json"
    reason = f"it leads out of the repository {shop}, to {place}. "
    assert f"{named}{reason}" in result["schema_message"]
    # A long path is cut there
    assert f"{named}it leads out of the repository" in hook_report(shop)


def test_shared_side_file_when_a_path_leaves_the_repository_then_it_is_refused(
    host: GitHost, shop: Path
) -> None:
    host.publish("product", {SIDE_FILE: extends("../../my%20lib")})
    extend(shop, f"git+{HOST}/product.git")

    message = validate(shop)["schema_message"]

    assert "its path does not lead to a file inside the repository" in message


@pytest.mark.parametrize("place", [".schemas/shared.json", "contracts/catalog.json"])
def test_catalog_when_extends_names_another_file_then_no_side_file_there_counts(
    host: GitHost, shop: Path, place: str
) -> None:
    files = {
        place: catalog(),
        SIDE_FILE: extends(f"git+{HOST}/billing.git"),
        "contracts/config.json": extends(f"git+{HOST}/billing.git"),
    }
    host.publish("orders", files, "v1")
    extend(shop, f"git+{HOST}/orders.git#v1:{place}")

    assert "No schema matches" in validate(shop)["schema_message"]
    assert not host.was_asked_for("billing")


def test_file_when_files_are_in_two_places_then_it_has_to_fit_both(
    host: GitHost, shop: Path
) -> None:
    order = entry("Order", "order.json", "**")
    schema = {".schemas/order.json": id_is("string")}
    host.publish("orders", {".schemas/catalog.json": catalog(order), **schema})
    orders = f"git+{HOST}/orders.git"
    product = extends(
        {"catalog": orders, "files": ["**/a.json"]},
        {"catalog": orders, "files": ["**/c.json"]},
    )
    host.publish("product", {SIDE_FILE: product})
    extend(shop, {"catalog": f"git+{HOST}/product.git", "files": ["data/orders/*"]})
    names = [
        f"data/{folder}/{name}.json"
        for folder in ("orders", "returns")
        for name in "abc"
    ]
    for name in names:
        write(shop / name, '{"id": 7}')

    checked = [
        name for name in names if validate(shop, name)["schema_check"] == "invalid"
    ]

    assert checked == ["data/orders/a.json", "data/orders/c.json"]


@pytest.mark.parametrize(
    ("content", "reason"),
    [
        ("{extends: []}", "it cannot be read as JSON: Expecting property name"),
        (extends(f"git+{HOST}/orders.git", "orders.git#v2"), ADDRESS_FORMS),
    ],
)
def test_side_file_when_it_is_broken_then_own_entries_count_and_no_other_file_is_checked(
    host: GitHost, shop: Path, content: str, reason: str
) -> None:
    host.publish("orders", ORDERS)
    write(shop / ".schemas/own.json", id_is("boolean"))
    associate(shop, entry("Own", "own.json", "own.json"))
    write(shop / "own.json", '{"id": 7}')
    side_file = Path(write(shop / SIDE_FILE, content))

    other = validate(shop)

    own = validate(shop, "own.json")
    assert own["schema_message"] == breaks("boolean")
    assert other["schema_check"] == "not checked"
    for text in (other["schema_message"], hook_report(shop)):
        assert (
            "could not be used or looked up: the side file, which says what else counts "
            f"({side_file.as_uri()}): "
        ) in text
        assert reason in text


NO_EFFECT = "Keys that this server does not know have no effect: "


@pytest.mark.parametrize("is_shared", [False, True])
def test_side_file_when_it_has_an_unknown_key_then_the_rest_counts_and_each_reply_names_it(
    host: GitHost, shop: Path, capsys: pytest.CaptureFixture[str], is_shared: bool
) -> None:
    host.publish("orders", ORDERS)
    orders = {"catalog": f"git+{HOST}/orders.git", "file": ["data/returns/**"]}
    content = json.dumps({
        "future": True,
        "source": [],
        "extends": [f"git+{HOST}/orders.git", orders],
    })
    place = write(shop / SIDE_FILE, content)
    if is_shared:
        commit = host.publish("product", {SIDE_FILE: content})
        extend(shop, f"git+{HOST}/product.git")
        place = f"git+{HOST}/product.git#{commit}:{SIDE_FILE}"
    path = str(shop / "data/orders/a.json")
    fine = write(shop / "data/orders/fine.json", '{"id": "7"}')

    result = validate(shop)
    shown = data(path, data_type="schema")
    exit_code = check_files([fine, fine])

    keys = "$.extends[1].file, $.future, $.source"
    assert result["schema_message"] == breaks("string")
    assert result["unknown_keys"] == {place: keys}
    for text in (shown["message"], hook_report(shop), capsys.readouterr().out):
        assert text.count(f"{NO_EFFECT}{place}: {keys}") == 1
    assert exit_code == 0
    assert not hook_report(shop, "data/orders/fine.json")


def test_side_file_when_an_unknown_key_holds_a_login_then_it_is_hidden(
    shop: Path,
) -> None:
    write(shop / SIDE_FILE, json.dumps({f"git+https://dev:{SECRET}@a.example": []}))

    [keys] = validate(shop)["unknown_keys"].values()

    assert keys == "$.git+https://...@a.example"


def test_side_file_when_it_has_many_mistakes_then_the_hook_names_some_and_counts_the_rest(
    shop: Path,
) -> None:
    content = {f"key{n}": n for n in range(10, 40)}
    wrong = {"explicitOnly": [{"x" * 900: n} for n in range(30)]}
    write(shop / SIDE_FILE, json.dumps(content | wrong))

    told = hook_report(shop, SIDE_FILE)

    assert told.count(" is not of type 'string'\n") == 10
    assert "\n  and 20 more\n" in told
    assert told.endswith(f"\n  {NO_EFFECT}$.key10; $.key11; $.key12; and 27 more")


@pytest.mark.parametrize("version", ["", "#v2", "#v2:"])
def test_schema_when_its_address_has_no_path_then_it_is_refused(
    shop: Path, version: str
) -> None:
    address = f"git+{HOST}/orders.git{version}"
    associate(shop, entry("Orders", address, "**"))
    file = str(shop / "data/orders/a.json")

    message = validate(shop)["schema_message"]

    named_by = shop / ".schemas/catalog.json"
    assert f"({address}, named by {named_by}): it is not an address in the" in message
    with pytest.raises(UnusableSchemaError, match="#version:path"):
        data_schema("associate", file, schema_url=address)


def test_entry_when_it_names_a_catalog_then_it_is_used_as_a_schema(
    host: GitHost, shop: Path
) -> None:
    commit = host.publish("orders", ORDERS)
    address = f"git+{HOST}/orders.git#main:.schemas/catalog.json"
    associate(shop, entry("Orders", address, "**"))

    message = validate(shop)["schema_message"]

    assert f"orders.git#{commit}:.schemas/catalog.json, named by " in message
    assert "It has no rule that a file could break." in message


def test_side_files_when_their_repositories_are_slow_then_they_are_read_together(
    host: GitHost, shop: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    names = [f"component-{n}" for n in range(5)]
    for name in names:
        host.publish(name, {".schemas/catalog.json": catalog(), SIDE_FILE: extends()})
    extend(shop, *(f"git+{HOST}/{name}.git" for name in names))
    write(host.settings, f"{SETTINGS}{SLOW_ANSWER}")
    monkeypatch.setattr("mcp_json_yaml_toml.schemas.manager.FETCH_SECONDS", 3.6)

    result = validate(shop)

    assert "No schema" in result["schema_message"]


def test_side_file_when_a_key_is_unknown_then_the_hook_names_it(shop: Path) -> None:
    write(shop / SIDE_FILE, '{"extend": []}')

    assert f"{NO_EFFECT}$.extend" in hook_report(shop, SIDE_FILE)


@pytest.mark.parametrize(
    "named",
    [
        "https://git.example.com/schemas/catalog.json",
        f"https://dev:{SECRET}@git.example.com/orders.git",
        f"dev:{SECRET}@git.example.com:orders.git",
        "git@git.example.com:orders.git",
        "git+http://git.example.com/orders.git",
        "orders.git#v2",
        "file:///home/me/orders",
        "/home/me/orders",
        "C:\\orders",
        "..\\orders",
        "",
        5,
    ],
)
def test_side_file_when_an_address_has_another_form_then_each_check_says_which_it_takes(
    shop: Path, capsys: pytest.CaptureFixture[str], named: object
) -> None:
    extends = ["../orders", named, {"catalog": named}]
    path = write(shop / SIDE_FILE, json.dumps({"extends": extends}))

    validated = validate(shop, SIDE_FILE)
    exit_code = check_files([path])

    assert validated["schema_check"] == "invalid"
    assert exit_code == 1
    for text in (
        validated["schema_message"],
        hook_report(shop, SIDE_FILE),
        capsys.readouterr().out,
    ):
        assert f"$.extends[1]: {ADDRESS_FORMS}" in text
        assert f"$.extends[2].catalog: {ADDRESS_FORMS}" in text
        assert SECRET not in text


SECRET_ADDRESS = f"git+https://{SECRET}@git.example.com/orders.git"


@pytest.mark.parametrize(
    "content",
    [
        [SECRET_ADDRESS],
        {"extends": SECRET_ADDRESS},
        {"extends": {SECRET_ADDRESS: ["data/**"]}},
    ],
)
def test_side_file_when_it_has_no_list_of_catalogs_then_one_is_shown_and_no_login(
    shop: Path, content: object
) -> None:
    write(shop / SIDE_FILE, json.dumps(content))

    message = validate(shop, SIDE_FILE)["schema_message"]

    assert "['git+https://host/team/repository.git#version']" in message
    assert SECRET not in message


@pytest.mark.parametrize(
    "content",
    [
        {SECRET_ADDRESS: []},
        {"root": SECRET_ADDRESS},
        {"explicitOnly": [f"{SECRET_ADDRESS}/"]},
    ],
)
def test_side_file_when_a_login_is_where_none_can_be_then_no_check_of_it_repeats_it(
    shop: Path, capsys: pytest.CaptureFixture[str], content: object
) -> None:
    text = json.dumps(content)
    path = write(shop / SIDE_FILE, f"{text[:-1]}, {text[1:]}")

    check_files([path])

    for said in (
        json.dumps(validate(shop, SIDE_FILE)),
        hook_report(shop, SIDE_FILE),
        capsys.readouterr().out,
    ):
        assert "//...@git.example.com/orders.git" in said
        assert SECRET not in said


@pytest.mark.parametrize(
    ("content", "why"),
    [
        (
            '{"extends": []}\n{"root": true}\n',
            "Line 2 has another JSON value after the first one",
        ),
        ('{"extends": [], "since": 1e400}', "Number is too large for a 64-bit float"),
        (r'{"extends": ["\ud800"]}', "surrogates not allowed"),
    ],
)
def test_side_file_when_the_server_cannot_read_it_then_it_is_broken_and_hides_no_file(
    shop: Path, capsys: pytest.CaptureFixture[str], content: str, why: str
) -> None:
    path = write(shop / SIDE_FILE, content)
    after = write(shop / "after.json", "{")

    validated = validate(shop, SIDE_FILE)
    exit_code = check_files([path, after])

    assert not validated["parses"]
    assert why in validated["parse_error"]
    assert why in hook_report(shop, SIDE_FILE)
    of_side_file, of_next, counted = capsys.readouterr().out.splitlines()
    assert why in of_side_file
    assert of_next.startswith(f"{after}: Line 1 cannot be read")
    assert counted == "2 files: 2 cannot be parsed."
    assert exit_code == 1


def test_hook_when_an_edit_brings_another_fault_into_a_side_file_then_reports_it(
    shop: Path,
) -> None:
    told = []
    for content in ("{}", '{"extends": 5}', '{"root": 5}', '{"root": 5 }'):
        write(shop / SIDE_FILE, content)
        told.append(hook_report(shop, SIDE_FILE))

    clean, first, other, same = told
    assert not clean
    assert "config.json: breaks its schema (" in first
    assert "config.json: breaks its schema (" in other
    assert "config.json: still breaks its schema. The first fault: " in same


def test_side_file_when_an_entry_fits_every_config_json_then_its_own_schema_counts(
    shop: Path,
) -> None:
    write(shop / ".schemas/own.json", id_is("string"))
    associate(shop, entry("Own", "own.json", "**/config.json"))
    content = {"$schema": (shop / ".schemas/own.json").as_uri(), "extend": []}
    write(shop / SIDE_FILE, json.dumps(content))
    data_schema("associate", str(shop / SIDE_FILE), schema_url="own.json")

    validated = validate(shop, SIDE_FILE)

    assert validated["schema_message"] == f"{NO_EFFECT}$.extend"
    assert not validated["schema_info"]["implied"]
    shown = to_jsonable_python(data(str(shop / SIDE_FILE), data_type="schema"))
    assert "extends" in shown["schema"]["properties"]


@pytest.mark.parametrize(
    ("named", "shown", "reason"),
    [
        (f"git+{HOST}/orders.git#v44", f"git+{HOST}/orders.git#v44:", "ref v44"),
        (f"git+{HOST}/orders.git#v4:parts", "parts/.schemas/catalog.json", "no such"),
        ("../lib", "/lib/.schemas/catalog.json", "no such file"),
    ],
)
def test_side_file_when_a_catalog_in_it_cannot_be_read_then_each_check_of_it_says_so(
    host: GitHost,
    shop: Path,
    capsys: pytest.CaptureFixture[str],
    named: str,
    shown: str,
    reason: str,
) -> None:
    host.publish("orders", ORDERS, "v4")
    good = {"catalog": f"git+{HOST}/orders.git#v4", "files": ["data/orders/**"]}
    extend(shop, good)
    before = validate(shop, SIDE_FILE), hook_report(shop, SIDE_FILE)
    extend(shop, good, named)

    validated = validate(shop, SIDE_FILE)
    exit_code = check_files([str(shop / SIDE_FILE)])

    assert (before[0]["schema_check"], before[1]) == ("valid", "")
    assert validated["schema_check"] == "not checked"
    assert exit_code == 0
    printed = capsys.readouterr().out
    assert "1 file: 1 not checked." in printed
    for text in validated["schema_message"], hook_report(shop, SIDE_FILE), printed:
        assert shown in text
        assert reason in text
        assert "#v4:.schemas" not in text


def test_side_file_when_the_saved_commit_has_a_broken_catalog_then_the_hook_names_it(
    host: GitHost, shop: Path, wait: Callable[[float], None]
) -> None:
    saved = host.publish("orders", {".schemas/catalog.json": "{"})
    extend(shop, f"git+{HOST}/orders.git")
    validate(shop)
    host.publish("orders", ORDERS)
    host.rename("orders", "gone")
    wait(HOUR)

    told = hook_report(shop, SIDE_FILE)

    assert "not a catalog in the format of SchemaStore.org" in told
    assert f"orders.git#{saved}:.schemas/catalog.json" in told


def test_side_file_when_it_is_only_read_then_no_repository_is_asked(
    host: GitHost, shop: Path
) -> None:
    host.publish("orders", ORDERS)
    file = write(shop / SIDE_FILE, extends(f"git+{HOST}/orders.git"))

    data(file)
    data(file, data_type="schema")

    assert host.was_asked_for("orders") == 0


def test_side_file_when_it_has_two_mistakes_then_both_are_named(shop: Path) -> None:
    write(shop / SIDE_FILE, '{"extend": [], "extends": ["../lib"]}')

    validated = validate(shop, SIDE_FILE)

    assert validated["schema_check"] == "invalid"
    for text in validated["schema_message"], hook_report(shop, SIDE_FILE):
        assert f"{NO_EFFECT}$.extend" in text
        assert "/lib/.schemas/catalog.json: there is no such file" in text


def test_check_when_many_files_need_a_catalog_then_its_problem_is_told_once(
    host: GitHost, shop: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    host.publish("orders", ORDERS)
    extend(shop, f"git+{HOST}/orders.git#v44")
    files = [write(shop / f"data/orders/{name}.json", "{}") for name in "abc"]

    check_files(files)

    printed = capsys.readouterr().out
    assert printed.count("ref v44") == 1
    assert printed.count(f"not checked, for the same reason as {files[0]}") == 2
    assert "3 files: 3 not checked." in printed


@pytest.mark.parametrize("name", ["config.json", "schemas/config.json"])
def test_config_json_when_it_is_in_another_folder_then_it_has_no_schema(
    shop: Path, name: str
) -> None:
    write(shop / name, '{"extend": []}')

    assert "No schema matches" in validate(shop, name)["schema_message"]


# ``check`` with time for a slow computer
PATIENT_CHECK = """
import sys
from mcp_json_yaml_toml.check import check_files
from mcp_json_yaml_toml.schemas import manager

manager.FETCH_SECONDS = 60
sys.exit(check_files(sys.argv[2:]))
"""


def start_check(
    project: Path, home: Path, *before: str, command: Sequence[str] = (), **env: str
) -> subprocess.Popen[str]:
    """Start the command ``check`` as a person or a commit hook does."""
    folders = {"HOME": str(home), "USERPROFILE": str(home)}
    return subprocess.Popen(
        [*before, *(command or server_command()), "check", "data/orders/a.json"],
        cwd=project,
        env=os.environ | folders | env,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        encoding="utf-8",
    )


def lose_a_part_of_a_commit(home: Path) -> None:
    """Break the only commit in the cache, and delete the files that were read from it."""
    [lost] = home.rglob("schemas/git/*/*.git/HEAD")
    lost.unlink()
    shutil.rmtree(lost.parent.with_suffix(""))


@pytest.mark.e2e
def test_commit_when_check_is_the_hook_in_a_linked_worktree_then_it_stays_the_same(
    host: GitHost, home: Path, shop: Path
) -> None:
    host.publish("orders", ORDERS)
    extend(shop, f"git+{HOST}/orders.git")
    commit(shop)
    linked = shop.parent / "linked"
    git(shop, "worktree", "add", "-q", str(linked))
    command = shlex.join([*server_command(), "check", "data/orders/a.json"])
    hook = shop / ".git/hooks/pre-commit"
    write(hook, f"#!/bin/sh\nexec {command}\n")
    hook.chmod(0o755)
    write(linked / "data/orders/a.json", '{"id": "8"}')
    settings_before = git(linked, "config", "--local", "--list")

    folders = {"HOME": str(home), "USERPROFILE": str(home)}
    done = run(linked, "git", "commit", "-qam", "y", **folders)

    assert "1 file: 1 valid." in done.stdout + done.stderr
    changed = git(linked, "show", "--name-only", "--format=", "HEAD")
    assert changed == "data/orders/a.json"
    assert git(linked, "status", "--porcelain") == ""
    assert git(linked, "config", "--local", "--list") == settings_before


# Windows opens a file like this while it moves the file into place
HOLD = """
param([string[]] $Files)
$held = $Files | ForEach-Object { [IO.File]::Open($_, 'Open', 'Read', 'None') }
'held'
Start-Sleep -Milliseconds 500
$held | ForEach-Object { $_.Close() }
"""


@pytest.mark.e2e
@pytest.mark.skipif(os.name != "nt", reason="Only Windows refuses to open such a file")
@pytest.mark.parametrize(
    ("path", "content"),
    [
        (".schemas/catalog.json", '{"id": 7}'),
        ("contracts/order.schema.json", '{"id": 7}'),
        (".schemas/other.json", '{"$schema": "urn:example:order", "id": 7}'),
    ],
)
def test_copy_when_another_process_is_moving_it_into_place_then_the_check_waits(
    host: GitHost, shop: Path, manager: SchemaManager, path: str, content: str
) -> None:
    write(shop / "data/orders/a.json", content)
    own = json.dumps({"$id": "urn:example:order"} | json.loads(id_is("string")))
    commit = host.publish("orders", ORDERS | {".schemas/other.json": own})
    extend(shop, f"git+{HOST}/orders.git")
    first = validate(shop)
    read_address.cache_clear()
    [copy] = manager.git_files.cache.glob(f"*/{commit}/{copy_name(path)}")
    script = write(shop / "hold.ps1", HOLD)
    shell = ("powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", script)

    with subprocess.Popen([*shell, str(copy)], stdout=subprocess.PIPE) as holder:
        assert holder.stdout
        assert holder.stdout.readline().strip() == b"held"
        second = validate(shop)

    assert first["schema_message"] == breaks("string")
    assert second == first


@pytest.mark.e2e
@pytest.mark.parametrize("damaged", [False, True])
def test_check_when_many_start_without_a_copy_then_all_get_the_same_answer(
    host: GitHost, home: Path, shop: Path, damaged: bool
) -> None:
    host.publish("orders", ORDERS)
    extend(shop, f"git+{HOST}/orders.git")
    if damaged:
        start_check(shop, home).communicate(timeout=120)
        lose_a_part_of_a_commit(home)
    # Then all of them fetch before the first one has finished
    write(host.settings, f"{SETTINGS}{SLOW_ANSWER}")

    patient = [sys.executable, "-c", PATIENT_CHECK]
    started = [start_check(shop, home, command=patient) for _ in range(6)]
    printed = [process.communicate(timeout=120)[0] for process in started]

    assert breaks("string") in printed[0]
    assert set(printed) == {printed[0]}


@pytest.mark.e2e
def test_check_when_an_earlier_one_was_killed_while_it_fetched_then_it_works(
    host: GitHost, home: Path, shop: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Not through uv, because then only uv would be killed
    programs = os.environ.get("MCP_SERVER_DIR", str(Path(sys.executable).parent))
    monkeypatch.setenv("MCP_SERVER_DIR", programs)
    host.publish("orders", ORDERS)
    extend(shop, f"git+{HOST}/orders.git")
    write(host.settings, f"{SETTINGS}{NO_ANSWER}")
    killed = start_check(shop, home)
    deadline = time.monotonic() + 60
    while "sleep 5" not in (host.log.read_text("utf-8") if host.log.exists() else ""):
        assert time.monotonic() < deadline, "the fetch did not start"
        time.sleep(0.05)
    killed.kill()
    killed.communicate()
    write(host.settings, SETTINGS)

    printed, _ = start_check(shop, home).communicate(timeout=120)

    assert breaks("string") in printed


@pytest.mark.e2e
def test_check_when_the_cache_lost_a_part_of_a_commit_then_it_is_fetched_again(
    host: GitHost, home: Path, shop: Path
) -> None:
    host.publish("orders", ORDERS)
    extend(shop, f"git+{HOST}/orders.git")
    first, _ = start_check(shop, home).communicate(timeout=120)
    lose_a_part_of_a_commit(home)

    printed, _ = start_check(shop, home).communicate(timeout=120)

    assert breaks("string") in printed
    assert printed == first


@pytest.mark.e2e
def test_check_when_the_files_of_git_have_long_paths_then_it_works(
    host: GitHost, shop: Path
) -> None:
    host.publish("orders", ORDERS)
    extend(shop, f"git+{HOST}/orders.git")
    # Not tmp_path, which can be too long: on Windows, Git refuses a repository in a folder
    # with a path of more than 220 characters
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
        home = Path(folder, "x" * (104 - len(folder)))
        home.mkdir()

        printed, _ = start_check(shop, home).communicate(timeout=120)

        longest = max(len(str(path)) for path in home.rglob("*"))
    assert breaks("string") in printed
    assert longest > 260


@pytest.mark.e2e
def test_check_when_a_server_never_answers_then_it_ends_in_time(
    host: GitHost, shop: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("GIT_ALLOW_PROTOCOL", "http")
    monkeypatch.setenv("NO_PROXY", "127.0.0.1")
    monkeypatch.setenv("no_proxy", "127.0.0.1")
    monkeypatch.setattr("mcp_json_yaml_toml.schemas.manager.FETCH_SECONDS", 3)
    # Then the request ends only if it is stopped
    monkeypatch.setenv("GIT_HTTP_LOW_SPEED_TIME", "60")
    ended = threading.Event()

    def keep_open(listener: socket.socket) -> None:
        connection, _ = listener.accept()
        # The connection can be reset when Git is stopped
        with connection, contextlib.suppress(OSError):
            while connection.recv(1000):
                pass
        ended.set()

    with socket.create_server(("127.0.0.1", 0)) as listener:
        port = listener.getsockname()[1]
        host.answer_from(f"http://127.0.0.1:{port}/", monkeypatch)
        extend(shop, f"git+{HOST}/orders.git")
        threading.Thread(target=keep_open, args=(listener,), daemon=True).start()
        started = time.monotonic()

        message = validate(shop)["schema_message"]

        assert time.monotonic() - started < 10
        assert "the Git server took too long" in message
        assert ended.wait(10), "the request goes on"


@pytest.mark.e2e
def test_check_when_ssh_takes_too_long_then_it_is_stopped_too(
    shop: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    signs = tmp_path / "signs"
    waiting = f'n=0; while [ $n -lt 100 ]; do n=$((n+1)); echo >>"{signs.as_posix()}"; sleep 0.2; done'
    ssh = Path(write(shop / "ssh.sh", SSH.format(answer=waiting)))
    ssh.chmod(0o755)
    monkeypatch.setenv("GIT_SSH_COMMAND", ssh.as_posix())
    monkeypatch.setenv("GIT_ALLOW_PROTOCOL", "ssh")
    monkeypatch.setattr("mcp_json_yaml_toml.schemas.manager.FETCH_SECONDS", 5)
    extend(shop, "git+ssh://git@git.example.com/o.git")

    message = validate(shop)["schema_message"]

    assert "the Git server took too long" in message
    time.sleep(0.5)
    signs_of_life = signs.stat().st_size
    time.sleep(1)
    assert signs.stat().st_size == signs_of_life, "SSH goes on"


@pytest.mark.e2e
@pytest.mark.skipif(os.name == "nt", reason="Windows has no terminal of this kind")
def test_check_when_ssh_would_ask_on_the_terminal_then_it_finds_none(
    home: Path, shop: Path
) -> None:
    question = (
        "if (exec </dev/tty) 2>/dev/null; then echo asked >&2; "
        "else echo 'no terminal' >&2; fi; exit 255"
    )
    ssh = Path(write(shop / "ssh.sh", SSH.format(answer=question)))
    ssh.chmod(0o755)
    extend(shop, "git+ssh://git@git.example.com/o.git")
    in_terminal = (sys.executable, "-c", "import pty, sys; pty.spawn(sys.argv[1:])")
    env = {"GIT_SSH_COMMAND": str(ssh), "GIT_ALLOW_PROTOCOL": "ssh"}

    printed, _ = start_check(shop, home, *in_terminal, **env).communicate(timeout=120)

    assert "no terminal; fatal: " in printed


BILLING = {
    ".schemas/catalog.json": catalog(entry("Bill", "bill.json", "data/bills/*")),
    ".schemas/bill.json": id_is("string"),
}


def find(project: Path, words: str | None = None) -> dict[str, Any]:
    path = str(project / "data/orders/a.json")
    return data_schema("find", path, schema_name=words)


def extend_two(host: GitHost, shop: Path) -> str:
    """Let a project extend ORDERS for its file, and BILLING for others."""
    commit = host.publish("orders", ORDERS, "v1")
    extend(
        shop,
        {"catalog": f"git+{HOST}/orders.git#v1", "files": ["data/orders/**"]},
        {"catalog": f"git+{HOST}/billing.git", "files": ["data/bills/**"]},
    )
    return commit


def test_find_when_repositories_have_other_schemas_then_only_a_search_asks_them(
    host: GitHost, shop: Path
) -> None:
    commit = extend_two(host, shop)
    billing = host.publish("billing", BILLING)

    listed = find(shop)
    asked_for_the_list = host.was_asked_for("billing")
    searched = find(shop, "bill")

    [order] = listed["schemas"]
    assert order["used"]
    assert order["url"] == f"git+{HOST}/orders.git#{commit}:contracts/order.schema.json"
    assert (order["source"], order["follows"]) == ("shared", "v1")
    for reply in (listed, data_schema("find", str(shop))):
        assert "write the text of follows" in reply["next"]["version"]
    assert asked_for_the_list == 0
    [bill] = searched["schemas"]
    at_commit = f"git+{HOST}/billing.git#{billing}:.schemas"
    assert bill["url"] == f"{at_commit}/bill.json"
    assert bill["named_by"] == f"{at_commit}/catalog.json"
    assert bill["follows"] == "HEAD"


def test_find_when_a_side_file_has_an_unknown_key_then_the_reply_names_it(
    shop: Path,
) -> None:
    place = write(shop / SIDE_FILE, '{"future": true}')

    assert find(shop)["unknown_keys"] == {place: "$.future"}


def test_find_when_the_file_is_the_side_file_then_no_step_gives_it_another_schema(
    shop: Path,
) -> None:
    file = write(shop / SIDE_FILE, "{}")

    found = data_schema("find", file)

    [schema] = found["schemas"]
    assert (schema["source"], schema["used"]) == ("server", True)
    assert found["next"].keys() == {"view", "check"}


def test_schema_info_when_a_shared_side_file_pins_the_catalog_then_says_where(
    host: GitHost, shop: Path
) -> None:
    orders = host.publish("orders", ORDERS)
    pinned = extends(f"git+{HOST}/orders.git#{orders}")
    product = host.publish("product", {SIDE_FILE: pinned}, "v4")
    extend(shop, f"git+{HOST}/product.git#v4")

    info = validate(shop)["schema_info"]

    assert info["named_by"] == f"git+{HOST}/orders.git#{orders}:.schemas/catalog.json"
    assert info["extended_by"] == f"git+{HOST}/product.git#{product}:{SIDE_FILE}"
    assert "follows" not in info


def test_find_when_an_entry_names_a_schema_by_its_tag_then_a_folder_lists_the_tag(
    host: GitHost, shop: Path
) -> None:
    host.publish("orders", ORDERS, "v1")
    address = f"git+{HOST}/orders.git#v1:contracts/order.schema.json"
    associate(shop, entry("Order", address, "data/orders/*"))

    [order] = data_schema("find", str(shop))["schemas"]

    assert order["url"] == address
    assert not host.was_asked_for("orders")


def test_search_when_a_repository_does_not_answer_then_the_others_are_searched(
    host: GitHost, shop: Path
) -> None:
    extend_two(host, shop)

    found = find(shop, "order")

    assert [schema["name"] for schema in found["schemas"]] == ["Order"]
    named_by = shop / SIDE_FILE
    assert (
        f"git+{HOST}/billing.git#HEAD:.schemas/catalog.json, named by {named_by}: "
        in found["not_searched"]
    )


def test_find_when_a_needed_repository_does_not_answer_then_no_schema_is_used(
    host: GitHost, shop: Path, manager: SchemaManager
) -> None:
    write(manager.catalog_path, catalog(entry("Public", WEB_ADDRESS, "a.json")))
    extend(shop, f"git+{HOST}/orders.git")

    found = find(shop)

    address = f"git+{HOST}/orders.git#HEAD:.schemas/catalog.json"
    assert f"has no schema until {address} can be read" in found["message"]
    [public] = found["schemas"]
    assert public["name"] == "Public"
    assert "used" not in public


def test_find_when_a_refresh_fails_then_lists_the_schema_of_the_saved_commit(
    host: GitHost, shop: Path, wait: Callable[[float], None]
) -> None:
    saved = extend_two(host, shop)
    find(shop)
    host.publish("orders", {".schemas/catalog.json": catalog()}, "v1")
    host.rename("orders", "gone")
    wait(HOUR)

    [order] = find(shop)["schemas"]

    assert order["used"]
    assert f"orders.git#{saved}:" in order["url"]


def test_find_when_other_repositories_use_up_the_time_then_the_used_schema_was_read(
    host: GitHost, shop: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    commit = host.publish("orders", ORDERS)
    host.publish("slow", BILLING)
    path = "contracts/order.schema.json"
    in_file = f"git+{HOST}/orders.git#main:{path}"
    write(shop / "data/orders/a.json", json.dumps({"$schema": in_file}))
    extend(shop, f"git+{HOST}/slow.git")
    slow = 'packObjectsHook = "case $PWD in *slow*) sleep 5;; esac;"'
    write(host.settings, f"{SETTINGS}{slow}")
    monkeypatch.setattr("mcp_json_yaml_toml.schemas.survey.FETCH_SECONDS", 2)

    found = find(shop)

    [used] = found["schemas"]
    assert used["url"] == f"git+{HOST}/orders.git#{commit}:{path}"
    assert "problem" not in used
    assert f"git+{HOST}/slow.git" in found["not_searched"]


def test_find_when_two_catalogs_name_one_file_then_it_is_listed_once(
    host: GitHost, shop: Path
) -> None:
    commit = extend_two(host, shop)
    address = f"git+{HOST}/orders.git#{commit}:contracts/order.schema.json"
    added = write(shop / "added.json", catalog(entry("Added", address, "a.json")))
    data_schema("add_catalog", name="added", uri=added)

    found = find(shop)

    assert [schema["name"] for schema in found["schemas"]] == ["Order"]


def test_associate_when_a_shared_schema_is_named_then_it_follows_new_versions(
    host: GitHost, shop: Path
) -> None:
    extend_two(host, shop)
    host.publish("billing", BILLING, "v3")
    address = f"git+{HOST}/billing.git#v3"
    extend(shop, {"catalog": address, "files": ["data/bills/**"]})
    path = str(shop / "data/orders/a.json")

    saved = data_schema("associate", path, schema_name="Bill")

    assert saved["schema_url"] == f"{address}:.schemas/bill.json"
    assert "not_searched" not in saved
    assert validate(shop)["schema_info"]["follows"] == "v3"


def test_associate_when_a_repository_does_not_answer_then_says_that_it_was_not_searched(
    host: GitHost, shop: Path
) -> None:
    extend_two(host, shop)
    name = "data/other.json"

    saved = data_schema("associate", write(shop / name, "{}"), schema_name="Order")

    assert f"git+{HOST}/billing.git#HEAD:" in saved["not_searched"]
    assert validate(shop, name)["schema_info"]["source"] == "user"


@pytest.mark.parametrize("pin", [in_the_file, by_the_user])
def test_associate_when_the_file_is_pinned_to_a_commit_then_the_name_still_follows(
    host: GitHost, shop: Path, pin: Callable[[Path, str], dict[str, Any]]
) -> None:
    commit = extend_two(host, shop)
    path = "contracts/order.schema.json"
    pin(shop, f"git+{HOST}/orders.git#{commit}:{path}")

    file = str(shop / "data/orders/a.json")
    saved = data_schema("associate", file, schema_name="Order")

    assert saved["schema_url"] == f"git+{HOST}/orders.git#v1:{path}"


def test_find_when_the_user_assigned_a_shared_schema_then_the_project_is_its_source(
    host: GitHost, shop: Path
) -> None:
    extend_two(host, shop)
    path = str(shop / "data/orders/a.json")
    data_schema("associate", path, schema_name="Order")

    found = find(shop)

    [order] = found["schemas"]
    assert order["used"]
    assert order["source"] == validate(shop)["schema_info"]["source"] == "shared"


def test_find_when_two_side_files_name_a_silent_repository_then_says_why_none_is_used(
    shop: Path,
) -> None:
    for folder in (shop, shop / "data"):
        extend(folder, f"git+{HOST}/orders.git")

    found = find(shop)

    address = f"git+{HOST}/orders.git#HEAD:.schemas/catalog.json"
    assert f"has no schema until {address} can be read" in found["message"]


def test_associate_when_a_repository_was_never_read_then_the_name_works_without_it(
    host: GitHost, shop: Path
) -> None:
    url = f"git+{HOST}/orders.git#v1:contracts/order.schema.json"
    host.publish("orders", ORDERS, "v1")
    associate(shop, entry("Order", url, "x.json"))

    saved = data_schema(
        "associate", str(shop / "data/orders/a.json"), schema_name="Order"
    )

    assert saved["schema_url"] == url
    assert host.was_asked_for("orders") == 0
    assert validate(shop)["schema_message"] == breaks("string")


def test_associate_when_two_catalogs_name_the_same_version_then_it_is_one_schema(
    host: GitHost, shop: Path
) -> None:
    extend_two(host, shop)
    host.publish("billing", BILLING)
    url = f"git+{HOST}/orders.git#v1:contracts/order.schema.json"
    associate(shop, entry("Order", url, "x.json"))

    found = find(shop, "order")["schemas"]
    saved = data_schema(
        "associate", str(shop / "data/orders/a.json"), schema_name="Order"
    )

    assert [row["name"] for row in found] == ["Order"]
    assert saved["schema_url"] == url


def test_associate_when_two_catalogs_name_two_versions_then_the_refusal_names_both(
    host: GitHost, shop: Path
) -> None:
    extend_two(host, shop)
    host.publish("billing", BILLING)
    url = f"git+{HOST}/orders.git#{{}}:contracts/order.schema.json"
    associate(shop, entry("Order", url.format("v2"), "x.json"))

    with pytest.raises(ToolError) as refused:
        data_schema("associate", str(shop / "data/orders/a.json"), schema_name="Order")

    assert url.format("v1") in str(refused.value)
    assert url.format("v2") in str(refused.value)


def test_find_when_two_of_the_equal_entries_lead_to_one_commit_then_all_are_counted(
    host: GitHost, shop: Path
) -> None:
    host.publish("orders", ORDERS, "v1")
    orders = f"git+{HOST}/orders.git"
    path = "contracts/order.schema.json"
    associate(
        shop,
        entry("By tag", f"{orders}#v1:{path}", "**"),
        entry("By branch", f"{orders}#main:{path}", "**"),
        entry("Another", "another.json", "**"),
    )

    found = find(shop)

    names = [row["name"] for row in found["schemas"]]
    assert names[:3] == ["By tag", "By branch", "Another"]
    assert "The first 3 schemas fit the file equally" in found["message"]


def test_find_when_a_schema_is_shared_then_a_step_says_where_an_edit_counts_for_all(
    host: GitHost, shop: Path
) -> None:
    host.publish("orders", ORDERS)
    before = find(shop)["next"]
    extend(shop, f"git+{HOST}/orders.git")

    steps = find(shop)["next"]

    assert steps.keys() - before.keys() == {
        "list",
        "assign_for_all_projects",
        "version",
    }


def test_followed_name_when_it_has_marks_then_it_can_be_written_into_the_address(
    host: GitHost, shop: Path
) -> None:
    host.publish("orders", ORDERS, "fix/#12")
    extend(shop, f"git+{HOST}/orders.git#fix/%2312")
    found = validate(shop)["schema_info"]

    source, _, place = found["url"].partition("#")
    address = f"{source}#{found['follows']}:{place.partition(':')[2]}"
    path = str(shop / "data/orders/a.json")
    followed = data_schema("validate", path, schema_url=address)["schema_info"]
    saved = data_schema("associate", path, schema_name="Order")["schema_url"]

    assert "problem" not in followed
    assert saved == address


def test_search_when_a_shared_schema_is_outside_its_repository_then_says_so(
    host: GitHost, shop: Path
) -> None:
    content = catalog(entry("Order", "../../order.json", "x.json"))
    host.publish("orders", {".schemas/catalog.json": content})
    extend(shop, f"git+{HOST}/orders.git")

    [found] = find(shop, "order")["schemas"]

    assert "does not lead to a file inside the repository" in found["problem"]


def test_associate_when_the_named_schema_must_not_be_used_then_nothing_is_saved(
    host: GitHost, shop: Path
) -> None:
    own = Path(write(shop / "own.schema.json", id_is("string"))).as_uri()
    host.publish("orders", {".schemas/catalog.json": catalog(entry("O", own, "**"))})
    extend(shop, {"catalog": f"git+{HOST}/orders.git", "files": ["data/bills/**"]})

    with pytest.raises(ToolError, match=r"'O' cannot be used .* names a file on this"):
        data_schema("associate", str(shop / "data/orders/a.json"), schema_name="O")

    assert validate(shop)["schemas_found"] == 0


def test_associate_when_a_shared_catalog_has_the_same_file_then_the_projects_counts(
    host: GitHost, shop: Path
) -> None:
    own = Path(write(shop / "own.schema.json", id_is("string"))).as_uri()
    host.publish(
        "orders", {".schemas/catalog.json": catalog(entry("O", own, "x.json"))}
    )
    extend(shop, f"git+{HOST}/orders.git")
    associate(shop, entry("O", own, "x.json"))

    saved = data_schema("associate", str(shop / "data/orders/a.json"), schema_name="O")

    assert saved["schema_url"] == own


def test_find_when_a_named_catalog_is_missing_in_the_top_folder_then_others_count(
    shop: Path,
) -> None:
    missing = Path(shop.anchor) / "no-such-catalog.json"
    extend(shop, os.path.relpath(missing, shop / ".schemas").replace(os.sep, "/"))
    associate(shop, entry("Own", "https://example.com/own.json", "**"))

    [found] = find(shop)["schemas"]

    assert (found["name"], found["used"]) == ("Own", True)


@pytest.mark.parametrize("file", ["README.md", "shared", "shared/own.json"])
def test_check_when_a_catalog_for_other_files_is_missing_then_a_web_schema_still_counts(
    shop: Path, manager: SchemaManager, file: str
) -> None:
    """Its path can be a mistake, so a schema in its folder does not count either."""
    extend(shop, {"catalog": "../shared/catalog.json", "files": ["x/**"]})
    url = "https://example.com/own.json"
    write(shop / file, json.dumps({"$id": url}))
    write(download_path(manager.cache_dir, url), id_is("string"))
    associate(shop, entry("Own", url, "data/**"))

    assert validate(shop)["schema_check"] == "invalid"


@pytest.mark.parametrize("refs", [("v1", "main"), ("main", "v1")])
def test_file_when_two_refs_lead_to_one_commit_then_it_follows_the_first(
    host: GitHost, shop: Path, refs: tuple[str, str]
) -> None:
    host.publish("orders", ORDERS, "v1")
    orders = f"git+{HOST}/orders.git"
    extend(shop, *(f"{orders}#{ref}" for ref in refs))
    by_catalog = validate(shop)["schema_info"]
    path = "contracts/order.schema.json"
    associate(shop, *(entry(ref, f"{orders}#{ref}:{path}", "**") for ref in refs))
    by_entry = validate(shop)["schema_info"]

    assert [by_catalog["follows"], by_entry["follows"]] == [refs[0], refs[0]]
    assert by_entry["name"] == refs[0]
    [searched] = find(shop, "order")["schemas"]
    assert (searched["used"], searched["follows"]) == (True, refs[0])


@pytest.mark.parametrize(
    "files",
    [
        ORDERS,
        {
            SIDE_FILE: extends("../more/catalog.json"),
            "more/catalog.json": ORDERS[".schemas/catalog.json"],
            "contracts/order.schema.json": id_is("string"),
        },
    ],
    ids=["own-catalog", "catalog-that-it-extends"],
)
def test_associate_when_two_refs_lead_to_one_commit_then_the_refusal_names_both(
    host: GitHost, shop: Path, files: dict[str, str]
) -> None:
    host.publish("orders", files, "v1")
    orders = f"git+{HOST}/orders.git"
    places = {"v1": "data/**", "main": "other/**"}
    extend(
        shop, *({"catalog": f"{orders}#{r}", "files": [f]} for r, f in places.items())
    )

    with pytest.raises(ToolError) as refused:
        data_schema("associate", str(shop / "data/orders/a.json"), schema_name="Order")

    for ref in places:
        assert f"{orders}#{ref}:contracts/order.schema.json" in str(refused.value)
