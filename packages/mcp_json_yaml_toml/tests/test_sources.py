"""Tests for the files that have the address of a schema, by `sources` or by their `$id`."""

from __future__ import annotations

import json
import os
import shutil
from typing import TYPE_CHECKING, Any
from urllib.parse import quote

import httpx
import pytest
from fastmcp.exceptions import ToolError
from pydantic_core import to_jsonable_python

from mcp_json_yaml_toml.check import check_files
from mcp_json_yaml_toml.schemas.git_files import copy_name
from mcp_json_yaml_toml.server import data_schema
from mcp_json_yaml_toml.tests.search import breaks, find_schemas
from mcp_json_yaml_toml.tests.test_git_files import (
    HOST,
    SECRET,
    SETTINGS,
    SIDE_FILE,
    SLOW_ANSWER,
    associate,
    catalog,
    entry,
    find,
    hook_report,
    id_is,
    start_host,
    start_manager,
    validate,
)
from mcp_json_yaml_toml.tests.test_schema_choice import write
from mcp_json_yaml_toml.tools.data import data

if TYPE_CHECKING:
    from pathlib import Path

    from pytest_mock import MockerFixture

    from mcp_json_yaml_toml.schemas import SchemaManager
    from mcp_json_yaml_toml.tests.test_git_files import GitHost

COMPANY = "https://schemas.example.com/"
START = f"{COMPANY}product/contracts/"
ADDRESS = f"{START}order.json"
ORDER = entry("Order", ADDRESS, "data/orders/*")
PRODUCT = f"git+{HOST}/product.git"
PEOPLE = f"git+{HOST}/people.git"
NO_SUCH_FILE = "and there is no such file"


@pytest.fixture(autouse=True)
def host(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> GitHost:
    return start_host(tmp_path, monkeypatch)


@pytest.fixture(autouse=True)
def manager(tmp_path: Path, extensions: Path, mocker: MockerFixture) -> SchemaManager:
    return start_manager(tmp_path, mocker)


@pytest.fixture(autouse=True)
def web(mocker: MockerFixture) -> dict[str, str]:
    """Let the web have only the schemas that a test puts here."""
    web: dict[str, str] = {}

    def answer(request: httpx.Request) -> httpx.Response:
        text = web.get(str(request.url))
        return httpx.Response(200, text=text) if text else httpx.Response(404)

    mocker.patch("httpx.HTTPTransport.handle_request", side_effect=answer)
    return web


@pytest.fixture
def shop(tmp_path: Path) -> Path:
    """Make a repository with a file that breaks the schema of an order."""
    shop = tmp_path / "shop"
    (shop / ".git").mkdir(parents=True)
    write(shop / "data/orders/a.json", '{"id": 7}')
    return shop


def side_file(
    sources: dict[str, str] | None = None, *extends: str | dict[str, Any]
) -> str:
    return json.dumps({"sources": sources or {}, "extends": extends})


def add_source(
    project: Path, folder: str = "../contracts/", start: str = START
) -> None:
    write(project / SIDE_FILE, side_file({start: folder}))


def publish(
    host: GitHost, name: str = "product", *, start: str = START, file: str = "order"
) -> str:
    """Publish a repository with an entry, its source, and its schema."""
    files = {
        ".schemas/catalog.json": catalog(
            entry(file.title(), f"{start}{file}.json", f"data/{file}s/*")
        ),
        SIDE_FILE: side_file({start: "../contracts/"}),
        f"contracts/{file}.json": id_is("string"),
    }
    return host.publish(name, files)


def name_in_file(project: Path, address: str = ADDRESS) -> None:
    content = json.dumps({"$schema": address, "id": 7})
    write(project / "data/orders/a.json", content)


def all_checks(
    project: Path, capsys: pytest.CaptureFixture[str], name: str = "data/orders/a.json"
) -> tuple[str, str, str]:
    """Get what validate, the check after an edit, and the command say about a file."""
    capsys.readouterr()
    check_files([str(project / name)])
    printed = capsys.readouterr().out
    message = validate(project, name).get("schema_message", "")
    return message, hook_report(project, name), printed


@pytest.mark.parametrize("named_in", ["call", "file", "catalog"])
@pytest.mark.parametrize("is_shared", [False, True])
def test_source_when_it_has_the_file_then_every_caller_uses_it(
    host: GitHost,
    shop: Path,
    capsys: pytest.CaptureFixture[str],
    is_shared: bool,
    named_in: str,
) -> None:
    file = str(shop / "contracts/order.json")
    if is_shared:
        commit = publish(host)
        write(shop / SIDE_FILE, side_file(None, PRODUCT))
        file = f"{PRODUCT}#{commit}:contracts/order.json"
    else:
        write(shop / "contracts/order.json", id_is("string"))
        associate(shop, ORDER)
        add_source(shop)
    if named_in == "file":
        name_in_file(shop)
    path = str(shop / "data/orders/a.json")
    address = ADDRESS if named_in == "call" else None

    checked = data_schema("validate", path, schema_url=address)
    shown = to_jsonable_python(data(path, data_type="schema", schema_url=address))
    exit_code = check_files([path])

    assert checked["schema_message"] == breaks("string")
    assert (checked["schema_info"]["url"], checked["schema_info"]["file"]) == (
        ADDRESS,
        file,
    )
    assert shown["schema"] == json.loads(id_is("string"))
    assert exit_code == 1
    start = f"breaks its schema ({ADDRESS}, in {file}): "
    assert f"{start}{breaks('string')}" in capsys.readouterr().out
    assert f"{start}$.id: 7 is not of type 'string'" in hook_report(shop)
    write(shop / "data/orders/a.json", '{"id": "7"}')
    assert not hook_report(shop)


def test_source_when_its_file_is_missing_then_neither_id_nor_web_takes_its_place(
    shop: Path, web: dict[str, str], capsys: pytest.CaptureFixture[str]
) -> None:
    wrong = id_is("integer")
    web[ADDRESS] = wrong
    write(
        shop / ".schemas/order.json", json.dumps({"$id": ADDRESS} | json.loads(wrong))
    )
    write(shop / "more/product/contracts/order.json", wrong)
    sources = {START: "../contracts/", COMPANY: "../more/"}
    write(shop / SIDE_FILE, side_file(sources))
    associate(shop, ORDER)

    texts = all_checks(shop, capsys)

    named_by = shop / ".schemas/catalog.json"
    file = shop / "contracts/order.json"
    why = (
        f"Order ({ADDRESS}, named by {named_by}): sources in {shop / SIDE_FILE} leads "
        f"to {file}, {NO_SUCH_FILE}"
    )
    assert texts[0].startswith(
        f"A schema for this file could not be used or looked up: {why}. The file is not "
        "checked until that is corrected, or until it has another schema.\n"
    )
    assert "1 file: 1 not checked." in texts[2]
    assert str(shop / SIDE_FILE) in texts[1]
    assert NO_SUCH_FILE.removeprefix("and there ") in texts[1]


def test_source_when_it_is_missing_in_a_shared_repository_then_its_commit_is_named(
    host: GitHost, shop: Path, web: dict[str, str]
) -> None:
    web[ADDRESS] = id_is("integer")
    files = {
        ".schemas/catalog.json": catalog(ORDER),
        SIDE_FILE: side_file({START: "../contract/"}),
    }
    commit = host.publish("product", files)
    write(shop / SIDE_FILE, side_file(None, PRODUCT))

    message = validate(shop)["schema_message"]

    assert (
        f"sources in {PRODUCT}#{commit}:{SIDE_FILE} leads to contract/order.json in that "
        f"commit, {NO_SUCH_FILE}. The file is not checked"
    ) in message


@pytest.mark.parametrize(
    ("names", "has"), [(["product"], "has"), (["product", "people"], "have")]
)
def test_source_when_it_is_missing_and_shared_catalogs_have_it_then_they_are_named(
    host: GitHost, shop: Path, names: list[str], has: str
) -> None:
    commits = {f"git+{HOST}/{name}.git": publish(host, name) for name in names}
    write(shop / SIDE_FILE, side_file({COMPANY: "../contracts/"}, *commits))

    message = validate(shop)["schema_message"]

    path = shop / "contracts/product/contracts/order.json"
    files = [
        f"{address}#{commits[address]}:contracts/order.json" for address in commits
    ]
    assert (
        f"leads to {path}, {NO_SUCH_FILE}. Further away, {' and '.join(files)} {has} "
        "this address. The file is not checked"
    ) in message


@pytest.mark.parametrize(
    "start", ["http://localhost:4873/@acme/schemas/", "http://[::1]:8080/schemas/"]
)
def test_source_when_its_start_has_a_port_then_it_fits(
    shop: Path, web: dict[str, str], start: str
) -> None:
    web[f"{start}order.json"] = id_is("integer")
    write(shop / "contracts/order.json", id_is("string"))
    add_source(shop, start=start)
    name_in_file(shop, f"{start}order.json")

    assert validate(shop)["schema_message"] == breaks("string")


def test_source_when_another_part_starts_alike_then_it_does_not_fit(
    shop: Path, web: dict[str, str]
) -> None:
    other = f"{COMPANY}product/contracts-old/order.json"
    web[other] = id_is("string")
    add_source(shop, start=START.rstrip("/"))

    name_in_file(shop, other)

    assert validate(shop)["schema_message"] == breaks("string")


@pytest.mark.e2e
@pytest.mark.parametrize(
    "rest",
    [
        "../secret.json",
        "%2e%2E/secret.json",
        "..%2fsecret.json",
        "..%5csecret.json",
        "more/../../secret.json",
        "more%2f..%2f..%2fsecret.json",
        "order%00.json",
        "C:/secret.json",
        "c%3Asecret.json",
    ],
)
def test_source_when_an_address_leaves_its_folder_then_not_checked(
    shop: Path, rest: str
) -> None:
    write(shop / "secret.json", id_is("string"))
    write(shop / "contracts/more/order.json", id_is("string"))
    add_source(shop)
    name_in_file(shop, f"{START}{rest}")

    checked = validate(shop)

    assert checked["schema_check"] == "not checked"
    assert (
        f"sources in {shop / SIDE_FILE} cannot be used for it: after {START}, the "
        "address can lead out of the folder ../contracts/"
    ) in checked["schema_message"]


@pytest.mark.e2e
def test_source_when_an_address_goes_on_with_a_full_path_then_it_stays_in_the_folder(
    shop: Path, tmp_path: Path
) -> None:
    write(tmp_path / "secret.json", id_is("string"))
    add_source(shop)
    full_path = (tmp_path / "secret.json").as_posix()
    name_in_file(shop, START + full_path.removeprefix(tmp_path.drive))

    checked = validate(shop)

    assert checked["schema_check"] == "not checked"
    assert f"leads to {shop / 'contracts'}" in checked["schema_message"]


@pytest.mark.parametrize("is_reversed", [False, True])
def test_source_when_two_starts_fit_then_the_longest_counts(
    shop: Path, is_reversed: bool
) -> None:
    write(shop / "more/product/contracts/order.json", id_is("integer"))
    write(shop / "contracts/order.json", id_is("string"))
    sources = [(COMPANY, "../more/"), (START, "../contracts/")]
    write(shop / SIDE_FILE, side_file(dict(sources[:: -1 if is_reversed else 1])))
    name_in_file(shop)

    assert validate(shop)["schema_message"] == breaks("string")


@pytest.mark.parametrize(
    ("start", "address"),
    [
        ("HTTP://Schemas.Example.com/product/contracts", f"{ADDRESS}#"),
        (START, "http://SCHEMAS.example.com/product/contracts/order.json"),
        (START, f"{START}/order%2Ejson"),
    ],
)
def test_source_when_the_same_address_is_written_in_another_way_then_it_fits(
    shop: Path, start: str, address: str
) -> None:
    write(shop / "contracts/order.json", id_is("string"))
    add_source(shop, start=start)
    name_in_file(shop, address)

    assert validate(shop)["schema_message"] == breaks("string")


@pytest.mark.parametrize("is_shared", [False, True])
def test_source_when_a_name_has_to_be_escaped_then_its_file_is_used(
    host: GitHost, shop: Path, is_shared: bool
) -> None:
    file = "my order #1%20.json"
    files = {
        f"my contracts/{file}": id_is("string"),
        SIDE_FILE: side_file({START: "../my contracts"}),
    }
    if is_shared:
        host.publish("product", files)
        files = {SIDE_FILE: side_file(None, PRODUCT)}
    for name, content in files.items():
        write(shop / name, content)
    name_in_file(shop, START + quote(file))

    assert validate(shop)["schema_message"] == breaks("string")


def test_source_when_an_address_has_a_query_then_not_checked(
    shop: Path, web: dict[str, str]
) -> None:
    web[f"{ADDRESS}?v=2"] = id_is("integer")
    write(shop / "contracts/order.json", id_is("string"))
    add_source(shop)
    name_in_file(shop, f"{ADDRESS}?v=2")

    checked = validate(shop)

    assert checked["schema_check"] == "not checked"
    assert (
        "cannot be used for it: what follows the ? can name a version, and a folder has "
        "only one"
    ) in checked["schema_message"]


def test_source_when_a_shared_side_file_has_it_then_its_folder_is_in_the_same_commit(
    host: GitHost, shop: Path
) -> None:
    commit = publish(host)
    write(shop / SIDE_FILE, side_file(None, f"{PRODUCT}#main"))
    write(shop / "contracts/order.json", id_is("integer"))
    write(shop / "data/other.json", "{}")
    validate(shop, "data/other.json")
    host.publish("product", {"contracts/order.json": id_is("boolean")})

    checked = validate(shop)

    assert checked["schema_message"] == breaks("string")
    file = f"{PRODUCT}#{commit}:contracts/order.json"
    assert checked["schema_info"]["file"] == file


def test_source_when_repositories_share_a_start_then_each_finds_its_own(
    host: GitHost, shop: Path
) -> None:
    publish(host, "product", start=COMPANY)
    publish(host, "people", start=COMPANY, file="person")
    write(shop / SIDE_FILE, side_file(None, PRODUCT, PEOPLE))
    write(shop / "data/persons/b.json", '{"id": 7}')

    messages = [
        validate(shop, name)["schema_message"]
        for name in ("data/orders/a.json", "data/persons/b.json")
    ]

    assert messages == [breaks("string"), breaks("string")]


def test_source_when_two_catalogs_have_the_address_then_both_are_named(
    host: GitHost, shop: Path
) -> None:
    files = [
        f"{address}#{publish(host, name)}:contracts/order.json"
        for name, address in (("product", PRODUCT), ("people", PEOPLE))
    ]
    write(shop / SIDE_FILE, side_file(None, PRODUCT, PEOPLE))

    checked = validate(shop)

    assert checked["schema_check"] == "not checked"
    assert (
        "two catalogs at the same distance have this address: "
        f"{files[0]} and {files[1]}. The file is not checked"
    ) in checked["schema_message"]


@pytest.mark.parametrize(
    ("files", "is_asked"), [("data/returns/**", False), ("data/orders/**", True)]
)
def test_source_when_extends_has_other_files_then_its_repository_is_not_asked(
    host: GitHost, shop: Path, web: dict[str, str], files: str, is_asked: bool
) -> None:
    web[ADDRESS] = id_is("string")
    publish(host)
    extended = {"catalog": PRODUCT, "files": [files]}
    write(shop / SIDE_FILE, side_file(None, extended))
    name_in_file(shop)

    checked = validate(shop)

    assert checked["schema_message"] == breaks("string")
    assert bool(host.was_asked_for("product")) == is_asked
    assert ("file" in checked["schema_info"]) == is_asked


@pytest.mark.parametrize(
    ("files", "is_used"), [("data/returns/**", False), ("data/orders/**", True)]
)
def test_address_when_extends_has_other_files_then_schemas_beside_that_catalog_do_not_count(
    shop: Path, web: dict[str, str], files: str, is_used: bool
) -> None:
    web[ADDRESS] = id_is("string")
    own = json.dumps({"$id": ADDRESS} | json.loads(id_is("boolean")))
    write(shop / "parts/.schemas/catalog.json", catalog())
    write(shop / "parts/.schemas/order.json", own)
    extended = {"catalog": "../parts", "files": [files]}
    write(shop / SIDE_FILE, side_file(None, extended))
    name_in_file(shop)

    message = validate(shop)["schema_message"]

    assert message == (breaks("boolean") if is_used else breaks("string"))


def test_source_when_a_folder_further_up_has_one_too_then_the_closest_counts(
    shop: Path,
) -> None:
    write(shop / "contracts/order.json", id_is("integer"))
    add_source(shop)
    write(shop / "data/contracts/order.json", id_is("string"))
    add_source(shop / "data")
    name_in_file(shop)

    assert validate(shop)["schema_message"] == breaks("string")


def test_source_when_it_is_beside_another_catalog_then_it_counts_for_that_one(
    host: GitHost, shop: Path
) -> None:
    other = entry("Other", "other.json", "data/orders/*")
    files = {
        ".schemas/public.json": catalog(ORDER),
        ".schemas/catalog.json": catalog(other),
        SIDE_FILE: side_file({START: "../contracts/"}, PEOPLE),
        "contracts/order.json": id_is("string"),
    }
    host.publish("product", files)
    write(shop / SIDE_FILE, side_file(None, f"{PRODUCT}#main:.schemas/public.json"))
    write(shop / "data/other.json", "{}")

    assert validate(shop)["schema_message"] == breaks("string")
    assert validate(shop, "data/other.json")["schemas_found"] == 0
    assert not host.was_asked_for("people")


def test_source_when_no_folder_has_the_address_then_says_where_it_looked(
    host: GitHost, shop: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    order = entry("Order", f"{COMPANY}oder.json", "data/orders/*")
    files = {
        ".schemas/catalog.json": catalog(),
        ".schemas/order.json": with_id(f"{COMPANY}order.json", "string"),
    }
    repositories = [
        f"{address}#{host.publish(name, files)}:.schemas"
        for name, address in (("product", PRODUCT), ("people", PEOPLE))
    ]
    associate(shop, order)
    write(shop / SIDE_FILE, side_file(None, PRODUCT, PEOPLE))

    message, told, printed = all_checks(shop, capsys)

    for text in message, printed:
        assert (
            "No source and no readable JSON file has this address in "
            f"{', '.join([str(shop / '.schemas'), *repositories])}."
        ) in text
    for text in message, told, printed:
        assert "the server answered HTTP 404" in text
        assert repositories[-1] in text


URN = "urn:example:product:order"
OWN_ORDER = ".schemas/order.json"


def with_id(address: str, value_type: str) -> str:
    return json.dumps({"$id": address} | json.loads(id_is(value_type)))


def standard_form(address: str = ADDRESS) -> dict[str, str]:
    """Get the files of a repository whose schema is found by its $id."""
    return {
        ".schemas/catalog.json": catalog(entry("Order", address, "data/orders/*")),
        OWN_ORDER: with_id(address, "string"),
    }


def inode(file: Path) -> int:
    """Get what changes if a file is written again, as the cache does it."""
    return file.stat().st_ino


def read_only_catalogs(shop: Path) -> None:
    """Let the cache have the shared catalogs, and not the schemas beside them."""
    write(shop / "data/other.json", "{}")
    validate(shop, "data/other.json")


@pytest.mark.parametrize("named_in", ["call", "file", "catalog"])
@pytest.mark.parametrize("address", [ADDRESS, URN])
def test_shared_schema_when_its_id_is_the_address_then_both_repositories_get_the_same_answer(
    host: GitHost,
    shop: Path,
    web: dict[str, str],
    capsys: pytest.CaptureFixture[str],
    address: str,
    named_in: str,
) -> None:
    web[address] = id_is("integer")
    # An older version has the same address, and comes first in the order of the names
    files = standard_form(address) | {".schemas/old.json": with_id(address, "boolean")}
    commit = host.publish("product", files)
    product = host.work / "product"
    (product / ".git").mkdir()
    write(shop / SIDE_FILE, side_file(None, PRODUCT))
    content = {"$schema": address, "id": 7} if named_in == "file" else {"id": 7}
    places = {
        product: str(product / OWN_ORDER),
        shop: f"{PRODUCT}#{commit}:{OWN_ORDER}",
    }

    for project, place in places.items():
        path = write(project / "data/orders/a.json", json.dumps(content))
        called = data_schema(
            "validate", path, schema_url=address if named_in == "call" else None
        )
        exit_code = check_files([path])

        assert called["schema_check"] == "invalid"
        assert called["schema_message"] == breaks("string")
        assert called["schema_info"]["file"] == place
        assert exit_code == 1
        start = f"breaks its schema ({address}, in {place}): "
        assert f"{start}{breaks('string')}" in capsys.readouterr().out
        assert f"{start}$.id: 7 is not of type 'string'" in hook_report(project)


@pytest.mark.parametrize("broken", ["order", "template"])
def test_shared_schema_when_a_file_is_broken_then_only_its_name_is_not_checked(
    host: GitHost, shop: Path, web: dict[str, str], broken: str
) -> None:
    web[ADDRESS] = id_is("string")
    files = {".schemas/catalog.json": catalog(), f".schemas/{broken}.json": '{"$id": '}
    commit = host.publish("product", files)
    write(shop / SIDE_FILE, side_file(None, PRODUCT))
    name_in_file(shop)

    message = validate(shop)["schema_message"]

    if broken == "template":
        assert message == breaks("string")
    else:
        assert f"{PRODUCT}#{commit}:{OWN_ORDER} cannot be read (" in message
        assert "), and could be this schema. The file is not checked" in message


@pytest.mark.parametrize("name", ["catalog", "config"])
def test_shared_schema_when_a_file_of_the_catalog_is_broken_then_it_could_not_be_the_schema(
    host: GitHost, shop: Path, name: str
) -> None:
    address = f"urn:example:{name}"
    files = {".schemas/catalog.json": catalog(), SIDE_FILE: side_file()}
    files |= {f".schemas/{name}.json": "{", OWN_ORDER: with_id(address, "string")}
    host.publish("product", files)
    write(shop / SIDE_FILE, side_file(None, PRODUCT))
    name_in_file(shop, address)

    assert validate(shop)["schema_message"] == breaks("string")


def test_shared_schema_when_it_is_a_link_then_only_its_name_is_not_checked(
    host: GitHost, shop: Path, web: dict[str, str]
) -> None:
    web[ADDRESS] = web[f"{START}person.json"] = id_is("string")
    link = host.work / "product" / OWN_ORDER
    link.parent.mkdir(parents=True)
    link.symlink_to("../contracts/order.json")
    files = {
        ".schemas/catalog.json": catalog(),
        "contracts/order.json": with_id(ADDRESS, "string"),
    }
    commit = host.publish("product", files)
    write(shop / SIDE_FILE, side_file(None, PRODUCT))

    name_in_file(shop)
    by_name = validate(shop)["schema_message"]
    name_in_file(shop, f"{START}person.json")

    assert (
        f"{PRODUCT}#{commit}:{OWN_ORDER} cannot be read (it is a symbolic link, and "
        "links are not followed), and could be this schema"
    ) in by_name
    assert validate(shop)["schema_message"] == breaks("string")


@pytest.mark.parametrize(
    ("file", "is_used"),
    [
        (".schemas/order.JSONC", True),
        (".schemas/old/order.json", False),
        (".schemas/order.txt", False),
        ("order.json", False),
    ],
)
def test_shared_schema_when_it_is_not_in_the_folder_of_the_catalog_then_the_web_counts(
    host: GitHost, shop: Path, web: dict[str, str], file: str, is_used: bool
) -> None:
    web[ADDRESS] = id_is("string")
    files = {".schemas/catalog.json": catalog(ORDER), file: with_id(ADDRESS, "boolean")}
    host.publish("product", files)
    write(shop / SIDE_FILE, side_file(None, PRODUCT))

    message = validate(shop)["schema_message"]

    assert message == (breaks("boolean") if is_used else breaks("string"))


def test_shared_schema_when_the_catalog_is_in_the_top_folder_then_its_files_count(
    host: GitHost, shop: Path
) -> None:
    typing_error = entry("Person", f"{COMPANY}persn.json", "data/persons/*")
    files = {
        "schemas.json": catalog(ORDER, typing_error),
        "order.json": with_id(ADDRESS, "string"),
    }
    commit = host.publish("product", files)
    write(shop / SIDE_FILE, side_file(None, f"{PRODUCT}#main:schemas.json"))
    write(shop / "data/persons/b.json", "{}")

    checked = validate(shop)
    missing = validate(shop, "data/persons/b.json")["schema_message"]

    assert checked["schema_message"] == breaks("string")
    assert checked["schema_info"]["file"] == f"{PRODUCT}#{commit}:order.json"
    assert f"has this address in {shop / '.schemas'}, {PRODUCT}#{commit}." in missing


def test_shared_folder_when_it_has_many_schemas_then_one_fetch_gets_them(
    host: GitHost, shop: Path, tmp_path: Path, mocker: MockerFixture
) -> None:
    others = {
        f".schemas/{n}.json": with_id(f"{COMPANY}{n}.json", "null") for n in range(40)
    }
    more = {SIDE_FILE: side_file(), ".schemas/empty.json": ""}
    host.publish("product", standard_form() | others | more)
    write(shop / SIDE_FILE, side_file(None, PRODUCT))
    read_only_catalogs(shop)
    asked = host.was_asked_for("product")
    before = host.log.read_text("utf-8")

    first = validate(shop)["schema_message"]
    asked_first = host.was_asked_for("product")
    programs = host.log.read_text("utf-8").removeprefix(before)
    host.rename("product", "gone")
    before = host.log.read_text("utf-8")
    name_in_file(shop, f"{COMPANY}7.json")
    again = validate(shop)
    after = host.log.read_text("utf-8")
    copies = {file: inode(file) for file in (tmp_path / "cache/git").rglob("*.json")}
    start_manager(tmp_path, mocker)
    in_a_new_process = validate(shop)

    assert first == breaks("string")
    assert asked_first == asked + 1
    assert programs.count("built-in: git cat-file") == 1
    assert again["schema_message"] == breaks("null")
    assert in_a_new_process == again
    assert "catalogs_not_read" not in again
    assert after == before
    assert " fetch " not in host.log.read_text("utf-8").removeprefix(before)
    assert copies == {file: inode(file) for file in copies}


def test_shared_folder_when_names_differ_in_bytes_that_are_no_text_then_each_file_counts(
    host: GitHost, shop: Path
) -> None:
    names = {"null": b"r\xe9gle.json", "string": b"r\xe8gle.json"}
    files = {
        f".schemas/{os.fsdecode(name)}": with_id(f"{COMPANY}{kind}.json", kind)
        for kind, name in names.items()
    }
    host.publish("product", standard_form() | files)
    write(shop / SIDE_FILE, side_file(None, PRODUCT))

    for kind in names:
        name_in_file(shop, f"{COMPANY}{kind}.json")
        assert validate(shop)["schema_message"] == breaks(kind)


@pytest.mark.parametrize("address", [ADDRESS, f"{COMPANY}nowhere.json"])
def test_shared_catalog_when_it_was_read_before_then_a_new_process_starts_no_git_program(
    host: GitHost, shop: Path, tmp_path: Path, mocker: MockerFixture, address: str
) -> None:
    host.publish("product", standard_form())
    write(shop / SIDE_FILE, side_file(None, PRODUCT))
    name_in_file(shop, address)
    first = validate(shop)
    started = host.log.read_text("utf-8")
    start_manager(tmp_path, mocker)

    assert validate(shop) == first
    assert host.log.read_text("utf-8") == started


@pytest.mark.parametrize(
    "lost",
    [["*/*.git/HEAD", "*/contents/*", f"*/*/{copy_name(OWN_ORDER)}"], ["*/*/*.list"]],
)
def test_shared_folder_when_the_cache_is_damaged_then_it_is_read_again(
    host: GitHost, shop: Path, manager: SchemaManager, lost: list[str]
) -> None:
    host.publish("product", standard_form())
    write(shop / SIDE_FILE, side_file(None, PRODUCT))
    name_in_file(shop)
    first = validate(shop)
    for file in [file for form in lost for file in manager.git_files.cache.glob(form)]:
        file.unlink()
        if file.suffix == ".list":
            file.touch()

    assert first["schema_message"] == breaks("string")
    assert validate(shop) == first


def test_shared_folder_when_its_list_cannot_be_kept_then_the_check_goes_on(
    host: GitHost, shop: Path, manager: SchemaManager, monkeypatch: pytest.MonkeyPatch
) -> None:
    host.publish("product", standard_form())
    write(shop / SIDE_FILE, side_file(None, PRODUCT))
    name_in_file(shop)
    first = validate(shop)
    for file in manager.git_files.cache.glob("*/*/*"):
        if file.suffix in {".list", ".absent"}:
            file.unlink()

    def refuse(*_: object) -> None:
        raise OSError(28, "No space left on device")

    monkeypatch.setattr("mcp_json_yaml_toml.schemas.git_files.replace_file", refuse)

    assert first["schema_message"] == breaks("string")
    assert validate(shop) == first


def test_shared_schema_when_the_branch_moved_on_then_the_commit_of_the_catalog_counts(
    host: GitHost, shop: Path
) -> None:
    commit = host.publish("product", standard_form())
    write(shop / SIDE_FILE, side_file(None, f"{PRODUCT}#main"))
    read_only_catalogs(shop)
    host.publish("product", {OWN_ORDER: with_id(ADDRESS, "boolean")})

    checked = validate(shop)

    assert checked["schema_message"] == breaks("string")
    assert checked["schema_info"]["file"] == f"{PRODUCT}#{commit}:{OWN_ORDER}"


def test_source_when_another_shared_folder_has_the_address_too_then_nobody_waits_for_it(
    host: GitHost, shop: Path
) -> None:
    commit = publish(host)
    host.publish("people", standard_form() | {OWN_ORDER: with_id(ADDRESS, "boolean")})
    write(shop / SIDE_FILE, side_file(None, PEOPLE, PRODUCT))
    read_only_catalogs(shop)
    host.rename("people", "gone")

    checked = validate(shop)

    assert checked["schema_message"] == breaks("string")
    assert checked["schema_info"]["file"] == f"{PRODUCT}#{commit}:contracts/order.json"
    assert "catalogs_not_read" not in checked


def test_shared_schema_when_two_repositories_have_it_then_both_are_named(
    host: GitHost, shop: Path
) -> None:
    files = [
        f"{address}#{host.publish(name, standard_form())}:{OWN_ORDER}"
        for name, address in (("product", PRODUCT), ("people", PEOPLE))
    ]
    write(shop / SIDE_FILE, side_file(None, PRODUCT, PEOPLE))

    message = validate(shop)["schema_message"]

    assert (
        "two catalogs at the same distance have this address: "
        f"{files[0]} and {files[1]}. The file is not checked"
    ) in message


def test_shared_schema_when_two_catalogs_are_in_its_folder_then_it_counts_once(
    host: GitHost, shop: Path
) -> None:
    host.publish("product", standard_form() | {".schemas/public.json": catalog()})
    public = f"{PRODUCT}#main:.schemas/public.json"
    write(shop / SIDE_FILE, side_file(None, PRODUCT, public))

    assert validate(shop)["schema_message"] == breaks("string")


def test_shared_folders_when_their_repositories_are_slow_then_they_are_read_together(
    host: GitHost, shop: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    names = [f"component-{n}" for n in range(5)]
    for name in names:
        files = {".schemas/own.json": with_id(f"{COMPANY}{name}.json", "string")}
        host.publish(name, {".schemas/catalog.json": catalog(), **files})
    write(shop / SIDE_FILE, side_file(None, *(f"git+{HOST}/{n}.git" for n in names)))
    read_only_catalogs(shop)
    name_in_file(shop, f"{COMPANY}component-4.json")
    write(host.settings, f"{SETTINGS}{SLOW_ANSWER}")
    monkeypatch.setattr("mcp_json_yaml_toml.schemas.manager.FETCH_SECONDS", 2.4)

    assert validate(shop)["schema_message"] == breaks("string")


@pytest.mark.parametrize("is_on_the_web", [True, False])
def test_shared_folder_when_it_cannot_be_read_then_the_web_counts_and_each_reply_says_so(
    host: GitHost,
    shop: Path,
    web: dict[str, str],
    capsys: pytest.CaptureFixture[str],
    is_on_the_web: bool,
) -> None:
    if is_on_the_web:
        web[ADDRESS] = id_is("string")
    commit = host.publish("product", standard_form())
    write(shop / SIDE_FILE, side_file(None, PRODUCT))
    read_only_catalogs(shop)
    host.rename("product", "gone")
    name_in_file(shop)

    message, told, printed = all_checks(shop, capsys)

    folder = f"{PRODUCT}#{commit}:.schemas"
    before = host.log.read_text("utf-8")
    [(place, why)] = validate(shop)["catalogs_not_read"].items()
    assert " fetch " in before
    assert " fetch " not in host.log.read_text("utf-8").removeprefix(before)
    assert place == folder
    assert "does not appear to be a git repository" in why
    for text in told, printed:
        assert f"{NOT_READ}{folder}: " in text
    if is_on_the_web:
        assert message == breaks("string")
    else:
        assert f"has this address in {shop / '.schemas'}." in message


def test_find_when_a_shared_folder_has_the_schema_then_its_row_names_the_file(
    host: GitHost, shop: Path
) -> None:
    commit = host.publish("product", standard_form())
    write(shop / SIDE_FILE, side_file(None, PRODUCT))

    [row] = find(shop)["schemas"]

    assert row["file"] == f"{PRODUCT}#{commit}:{OWN_ORDER}"


def test_find_when_a_shared_folder_cannot_be_read_then_the_reply_names_it(
    host: GitHost, shop: Path
) -> None:
    commit = host.publish("product", standard_form())
    write(shop / SIDE_FILE, side_file(None, PRODUCT))
    read_only_catalogs(shop)
    host.rename("product", "gone")

    found = data_schema("find", str(shop))

    assert [row["url"] for row in found["schemas"]] == [ADDRESS]
    assert list(found["catalogs_not_read"]) == [f"{PRODUCT}#{commit}:.schemas"]


def test_shared_folder_when_the_cache_lost_a_part_of_it_then_it_is_fetched_again(
    host: GitHost, shop: Path, manager: SchemaManager
) -> None:
    host.publish("product", standard_form() | {SIDE_FILE: side_file()})
    write(shop / SIDE_FILE, side_file(None, PRODUCT))
    read_only_catalogs(shop)
    [damaged] = manager.git_files.cache.glob("*/*.git/HEAD")
    damaged.unlink()
    without_the_commit = validate(shop)["schema_message"]
    shutil.rmtree(manager.git_files.cache)

    assert without_the_commit == breaks("string")
    assert validate(shop)["schema_message"] == breaks("string")


NOT_READ = "Places that could have the schema, and could not be read: "


def test_address_when_a_shared_catalog_cannot_be_read_then_the_web_counts_and_says_so(
    shop: Path, web: dict[str, str], capsys: pytest.CaptureFixture[str]
) -> None:
    web[ADDRESS] = id_is("string")
    write(shop / SIDE_FILE, side_file(None, PRODUCT))
    name_in_file(shop)

    message, told, printed = all_checks(shop, capsys)

    assert message == breaks("string")
    assert list(validate(shop)["catalogs_not_read"]) == [
        f"{PRODUCT}#HEAD:.schemas/catalog.json"
    ]
    for text in told, printed:
        assert f"{NOT_READ}{PRODUCT}#HEAD:.schemas/catalog.json: " in text

    valid = json.dumps({"$schema": ADDRESS, "id": "7"})
    write(shop / "data/orders/a.json", valid)
    assert validate(shop)["schema_check"] == "valid"
    assert hook_report(shop) == ""


def test_address_when_the_side_file_cannot_be_read_then_not_checked(
    shop: Path, web: dict[str, str]
) -> None:
    web[ADDRESS] = id_is("string")
    add_source(shop, folder="/contracts/")
    write(shop / "data/own.json", id_is("string"))
    name_in_file(shop)
    write(shop / "data/b.json", json.dumps({"$schema": "own.json", "id": 7}))

    by_address, by_path = validate(shop), validate(shop, "data/b.json")

    assert by_address["schema_check"] == "not checked"
    assert (
        f"{shop / SIDE_FILE} cannot be read ($.sources['{START}']: '../contracts/' was "
        "expected), and its key sources could say where this schema is"
    ) in by_address["schema_message"]
    assert by_path["schema_message"] == breaks("string")


def test_side_file_when_two_starts_are_equal_then_it_is_invalid_and_no_address_counts(
    shop: Path, web: dict[str, str], capsys: pytest.CaptureFixture[str]
) -> None:
    web[ADDRESS] = id_is("string")
    write(shop / "contracts/order.json", id_is("string"))
    starts = START.upper().replace("PRODUCT/CONTRACTS/", "product/contracts"), START
    write(shop / SIDE_FILE, side_file(dict.fromkeys(starts, "../contracts")))
    name_in_file(shop)

    about_data = validate(shop)
    texts = all_checks(shop, capsys, SIDE_FILE)

    why = f"$.sources: {starts[0]!r} and {starts[1]!r} are the same start of an address"
    assert validate(shop, SIDE_FILE)["schema_check"] == "invalid"
    assert check_files([str(shop / SIDE_FILE)]) == 1
    for text in texts:
        assert why in text
    assert about_data["schema_check"] == "not checked"
    assert why in about_data["schema_message"]


@pytest.mark.parametrize(
    "secret", ["me:hunter2@{}", "me:hunter2/3@{}", "hunter2@{}", "{}?key=hunter2"]
)
def test_side_file_when_equal_starts_hold_a_secret_then_no_message_repeats_it(
    shop: Path, capsys: pytest.CaptureFixture[str], secret: str
) -> None:
    write(shop / "contracts/order.json", id_is("string"))
    place = secret.format("schemas.example.com")
    starts = f"https://{place}", f"http://{place}"
    write(shop / SIDE_FILE, side_file(dict.fromkeys(starts, "../contracts")))
    name_in_file(shop)

    texts = all_checks(shop, capsys, SIDE_FILE)

    assert validate(shop, SIDE_FILE)["schema_check"] == "invalid"
    for text in (*texts, *all_checks(shop, capsys)):
        assert "$.sources" in text
        assert "hunter2" not in text


def test_side_file_when_sources_is_a_list_then_only_its_form_is_reported(
    shop: Path,
) -> None:
    starts = [START, START.replace("https", "http")]
    write(shop / SIDE_FILE, json.dumps({"sources": starts}))

    result = validate(shop, SIDE_FILE)

    assert (
        result["schema_message"]
        == f"$.sources: {{{START!r}: '../contracts/'}} was expected"
    )


@pytest.mark.parametrize(
    ("folder", "why"),
    [
        ("../contract/", "there is no folder {0}/contract"),
        ("../contracts/order.json", "there is no folder {0}/contracts/order.json"),
        ("../../other/", "it leads out of the repository {0}, to {1}/other"),
    ],
)
def test_side_file_when_a_source_cannot_work_then_the_edit_is_told(
    shop: Path, capsys: pytest.CaptureFixture[str], folder: str, why: str
) -> None:
    write(shop / "contracts/order.json", id_is("string"))
    write(shop.parent / "other/order.json", id_is("string"))
    add_source(shop)
    before = all_checks(shop, capsys, SIDE_FILE)
    add_source(shop, folder)

    after = all_checks(shop, capsys, SIDE_FILE)

    assert before[:2] == ("", "")
    for text in after:
        assert (
            "names catalogs or folders that could not be read, and a file that needs one "
            f"of them is not checked: {folder.rstrip('/')}/: {why.format(shop, shop.parent)}"
        ) in text


def test_source_when_its_folder_is_outside_then_the_data_file_is_not_checked(
    host: GitHost, shop: Path, web: dict[str, str]
) -> None:
    web[ADDRESS] = id_is("string")
    write(shop.parent / "other/order.json", id_is("string"))
    add_source(shop, "../../other/")
    name_in_file(shop)
    own = validate(shop)["schema_message"]
    commit = host.publish("product", {SIDE_FILE: side_file({START: "../../other/"})})
    write(shop / SIDE_FILE, side_file(None, PRODUCT))

    shared = validate(shop)["schema_message"]

    assert (
        f"sources in {shop / SIDE_FILE} cannot be used for it: it leads out of the "
        f"repository {shop}, to {shop.parent / 'other/order.json'}. The file"
    ) in own
    assert (
        f"sources in {PRODUCT}#{commit}:{SIDE_FILE} cannot be used for it: its path does "
        "not lead to a file inside the repository. The file"
    ) in shared


@pytest.mark.e2e
@pytest.mark.parametrize("is_folder", [False, True])
def test_source_when_a_link_leads_out_of_the_repository_then_both_paths_are_named(
    shop: Path, is_folder: bool
) -> None:
    outside = shop.parent / "other"
    write(outside / "order.json", id_is("string"))
    link = shop / "contracts" / ("" if is_folder else "order.json")
    link.parent.mkdir(exist_ok=True)
    try:
        link.symlink_to(outside / ("" if is_folder else "order.json"), is_folder)
    except OSError:
        pytest.skip("this system does not let the user make links")
    add_source(shop)
    name_in_file(shop)

    checked = validate(shop)
    about_side_file = hook_report(shop, SIDE_FILE)

    assert checked["schema_check"] == "not checked"
    assert (
        f"through a link, {shop / 'contracts/order.json'} leads out of the repository, "
        f"to {outside / 'order.json'}"
    ) in checked["schema_message"]
    assert ("../contracts/: through a link, " in about_side_file) == is_folder


@pytest.mark.e2e
def test_source_when_a_link_stays_in_the_repository_then_it_counts(shop: Path) -> None:
    write(shop / "shared/order.json", id_is("string"))
    try:
        (shop / "contracts").symlink_to(shop / "shared", True)
    except OSError:
        pytest.skip("this system does not let the user make links")
    add_source(shop)
    name_in_file(shop)

    assert validate(shop)["schema_message"] == breaks("string")


@pytest.mark.parametrize("has_file", [True, False])
def test_find_when_a_source_has_an_address_then_its_row_says_so_without_a_fetch(
    host: GitHost, shop: Path, has_file: bool
) -> None:
    commit = publish(host)
    if not has_file:
        (host.work / "product/contracts/order.json").unlink()
        commit = host.publish("product", {})
    write(shop / SIDE_FILE, side_file(None, PRODUCT))
    write(shop / "data/other.json", "{}")
    validate(shop, "data/other.json")
    asked = host.was_asked_for("product")

    [row] = find(shop)["schemas"]

    assert host.was_asked_for("product") == asked
    file = f"{PRODUCT}#{commit}:contracts/order.json"
    assert row.get("file") == (file if has_file else None)
    assert (NO_SUCH_FILE in row.get("problem", "")) != has_file


def test_source_when_the_copy_of_its_commit_is_damaged_then_it_is_fetched_again(
    host: GitHost, shop: Path, manager: SchemaManager
) -> None:
    publish(host)
    write(shop / SIDE_FILE, side_file(None, PRODUCT))
    write(shop / "data/other.json", "{}")
    validate(shop, "data/other.json")
    [damaged] = manager.git_files.cache.glob("*/*.git/HEAD")
    damaged.unlink()

    assert validate(shop)["schema_message"] == breaks("string")


def test_source_when_it_is_in_a_shared_repository_then_the_search_fetches_the_file(
    host: GitHost, shop: Path, manager: SchemaManager
) -> None:
    """A search after an edit has less time than a fetch has later."""
    publish(host)
    write(shop / SIDE_FILE, side_file(None, PRODUCT))

    [schema] = find_schemas(manager, shop / "data/orders/a.json").schemas
    asked = host.was_asked_for("product")
    file = manager.get_schema_path(schema)

    assert json.loads(file.read_bytes()) == json.loads(id_is("string"))
    assert host.was_asked_for("product") == asked


def test_source_when_its_file_was_read_before_then_no_git_program_is_started(
    host: GitHost, shop: Path
) -> None:
    publish(host)
    write(shop / SIDE_FILE, side_file(None, PRODUCT))
    validate(shop)
    started = host.log.read_text("utf-8")

    assert validate(shop)["schema_message"] == breaks("string")
    assert host.log.read_text("utf-8") == started


def test_associate_when_the_schema_of_a_name_has_no_file_then_only_that_file_is_refused(
    host: GitHost, shop: Path
) -> None:
    files = {SIDE_FILE: side_file({START: "../contract/"})}
    host.publish("product", files)
    extended = {"catalog": PRODUCT, "files": ["data/orders/**"]}
    write(shop / SIDE_FILE, side_file(None, extended))
    associate(shop, entry("Order", ADDRESS, "data/more.json"))
    other = write(shop / "data/other.json", "{}")

    saved = data_schema("associate", other, schema_name="Order")
    with pytest.raises(ToolError, match=NO_SUCH_FILE):
        data_schema("associate", str(shop / "data/orders/a.json"), schema_name="Order")

    assert saved["schema_url"] == ADDRESS


@pytest.mark.parametrize(
    "start",
    [
        "urn:example:contracts",
        "schemas.example.com/contracts/",
        f"https://dev:{SECRET}@schemas.example.com/",
        f"{START}?v=1",
        "https:///contracts/",
    ],
)
def test_side_file_when_a_start_has_another_form_then_one_is_shown_and_no_login(
    shop: Path, capsys: pytest.CaptureFixture[str], start: str
) -> None:
    add_source(shop, "/contracts/", start)

    texts = all_checks(shop, capsys, SIDE_FILE)

    for text in texts:
        assert f"$.sources: '{START}' was expected" in text
        assert SECRET not in text
