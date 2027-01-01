"""Tests for what only one computer has: saved schemas, added catalogs, and copies of schemas."""

from __future__ import annotations

import json
import os
import time
from pathlib import Path
from typing import TYPE_CHECKING, Any

import httpx
import pytest
from pydantic_core import to_jsonable_python

from mcp_json_yaml_toml.check import check_files
from mcp_json_yaml_toml.schemas.manager import download_path
from mcp_json_yaml_toml.schemas.scanning import schema_cache_dir
from mcp_json_yaml_toml.server import data_schema
from mcp_json_yaml_toml.tests.test_git_files import (
    SIDE_FILE,
    associate,
    catalog,
    entry,
    extend,
    hook_report,
    id_is,
    start_manager,
    validate,
)
from mcp_json_yaml_toml.tests.test_schema_choice import write
from mcp_json_yaml_toml.tools.data import data

if TYPE_CHECKING:
    from collections.abc import Callable

    from pytest_mock import MockerFixture

    from mcp_json_yaml_toml.schemas import SchemaManager

pytestmark = pytest.mark.integration

NAME = "data/orders/a.json"
BREAKS = "$.id: 7 is not of type"


@pytest.fixture(autouse=True)
def manager(tmp_path: Path, extensions: Path, mocker: MockerFixture) -> SchemaManager:
    return start_manager(tmp_path, mocker)


@pytest.fixture
def shop(tmp_path: Path) -> Path:
    """Make a repository with a file that no schema fits, and schemas for an id."""
    shop = tmp_path / "shop"
    (shop / ".git").mkdir(parents=True)
    write(shop / NAME, '{"id": 7}')
    for value_type in ("string", "boolean", "integer"):
        write(tmp_path / f"{value_type}.json", id_is(value_type))
    return shop


def address(shop: Path, value_type: str) -> str:
    return (shop.parent / f"{value_type}.json").as_uri()


def save(shop: Path, value_type: str = "boolean", name: str = NAME) -> dict[str, Any]:
    """Save a schema for a file of the shop on this computer."""
    url = address(shop, value_type)
    return data_schema("associate", str(shop / name), schema_url=url)


def add(shop: Path, value_type: str = "boolean", name: str = "mine") -> str:
    """Add a catalog of this computer that fits the file of the shop."""
    schema = entry("Mine", address(shop, value_type), "a.json")
    added = write(shop.parent / f"{name}-catalog.json", catalog(schema))
    data_schema("add_catalog", name=name, uri=added)
    return added


def in_the_catalog(shop: Path) -> None:
    associate(shop, entry("Order", address(shop, "string"), "data/orders/*"))


def in_an_extended_catalog(shop: Path) -> None:
    associate(
        shop / "contracts", entry("Order", address(shop, "string"), "data/orders/*")
    )
    extend(shop, "../contracts")


def in_the_file(shop: Path) -> None:
    write(shop / NAME, json.dumps({"$schema": address(shop, "string"), "id": 7}))


def run_check(
    capsys: pytest.CaptureFixture[str], shop: Path, *names: str
) -> tuple[int, str]:
    exit_code = check_files([str(shop / name) for name in names or (NAME,)])
    return exit_code, capsys.readouterr().out


@pytest.mark.parametrize("keep", [save, add])
@pytest.mark.parametrize(
    "choose", [in_the_catalog, in_an_extended_catalog, in_the_file]
)
def test_file_when_the_project_and_this_computer_name_a_schema_then_the_project_counts(
    shop: Path,
    choose: Callable[[Path], None],
    keep: Callable[[Path, str], Any],
    capsys: pytest.CaptureFixture[str],
) -> None:
    choose(shop)
    for_others = run_check(capsys, shop)

    keep(shop, "integer")

    checked = validate(shop)
    assert checked["schema_message"] == f"{BREAKS} 'string'"
    assert "only_on_this_computer" not in checked
    assert f"{BREAKS} 'string'" in hook_report(shop)
    assert run_check(capsys, shop) == for_others
    assert for_others[0] == 1
    listed = data_schema("find", str(shop / NAME))["schemas"]
    assert [schema["url"] for schema in listed] == [
        address(shop, "string"),
        address(shop, "integer"),
    ]
    assert [schema.get("used", False) for schema in listed] == [True, False]


def test_check_when_only_this_computer_has_a_schema_then_it_is_left_out_and_named(
    shop: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    other = "data/orders/b.json"
    write(shop / other, '{"id": 7}')
    save(shop, name=other)
    added = add(shop)

    exit_code, told = run_check(capsys, shop, other, NAME)

    left_out = "Only this computer assigns a schema to this file, and the check leaves that out:"
    url = address(shop, "boolean")
    assert told.splitlines() == [
        f"{left_out} {shop / other}: {url}",
        f"{left_out} {shop / NAME}: {url}, named by {added}",
        "2 files: 2 without a schema.",
    ]
    assert exit_code == 0


@pytest.mark.parametrize("scheme", ["https", "HTTPS", "htps"])
def test_check_when_an_address_of_this_computer_has_a_secret_then_does_not_show_it(
    shop: Path, mocker: MockerFixture, capsys: pytest.CaptureFixture[str], scheme: str
) -> None:
    schema = f"{scheme}://user:hunter2@c.example/s.json?token=hunter2"
    content = catalog(entry("Mine", schema, "a.json"))
    mocker.patch(
        "httpx.HTTPTransport.handle_request",
        return_value=httpx.Response(200, text=content),
    )
    uri = "https://user:hunter2@c.example/c.json?token=hunter2"
    data_schema("add_catalog", name="mine", uri=uri)

    _, told = run_check(capsys, shop)

    shown = f"{scheme.lower()}://...@c.example/s.json?..."
    added = "https://...@c.example/c.json?..."
    assert f"{shop / NAME}: {shown}, named by {added}\n" in told
    assert "hunter2" not in told


def test_schema_when_its_git_address_has_a_login_then_no_text_shows_it(
    shop: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    url = "git+https://me:hunter2@git.example/orders.git#v1:a.schema.json"
    shown = url.replace("me:hunter2", "...")
    added = write(shop.parent / "added.json", catalog(entry("Mine", url, "a.json")))
    data_schema("add_catalog", name="mine", uri=added)

    _, printed = run_check(capsys, shop)
    associate(shop, entry("Order", url, "data/orders/*"))
    from_the_catalog = save(shop)["message"]
    write(shop / NAME, json.dumps({"$schema": url, "id": 7}))
    from_the_file = save(shop)["message"]

    for text in (printed, from_the_catalog, from_the_file):
        assert shown in text
        assert "hunter2" not in text


def test_check_when_two_places_of_this_computer_fit_then_names_what_would_have_counted(
    shop: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    first, second = add(shop, "string", "first"), add(shop, "integer", "second")

    _, for_equal = run_check(capsys, shop)
    save(shop)
    _, for_saved = run_check(capsys, shop)

    assert for_equal.splitlines()[0].endswith(
        f"{shop / NAME}: {address(shop, 'string')}, named by {first}; "
        f"{address(shop, 'integer')}, named by {second}"
    )
    assert for_saved.splitlines()[0].endswith(
        f"{shop / NAME}: {address(shop, 'boolean')}"
    )


def test_check_when_a_public_schema_fits_too_then_that_one_is_used(
    shop: Path, manager: SchemaManager, capsys: pytest.CaptureFixture[str]
) -> None:
    public = entry("Public", address(shop, "string"), "a.json")
    write(manager.catalog_path, catalog(public))
    save(shop)

    exit_code, told = run_check(capsys, shop)

    assert exit_code == 0
    assert f"breaks its implied schema: {BREAKS} 'string'" in told
    assert f"{shop / NAME}: {address(shop, 'boolean')}\n" in told
    assert f"{BREAKS} 'boolean'" in validate(shop)["schema_message"]


def break_the_settings(shop: Path, manager: SchemaManager) -> None:
    save(shop)
    manager.config_path.write_text("{", "utf-8")


def lose_the_added_catalog(shop: Path, _manager: SchemaManager) -> None:
    Path(add(shop)).unlink()


@pytest.mark.parametrize(
    ("damage", "blamed"),
    [
        (break_the_settings, "schema_config.json): this file holds the user schema"),
        (lose_the_added_catalog, "mine-catalog.json: it is missing"),
    ],
)
def test_check_when_this_computer_has_something_broken_then_the_output_is_the_same(
    shop: Path,
    manager: SchemaManager,
    damage: Callable[[Path, SchemaManager], None],
    blamed: str,
    capsys: pytest.CaptureFixture[str],
) -> None:
    associate(shop, entry("Order", address(shop, "string"), "data/bills/*"))
    bill = "data/bills/b.json"
    write(shop / bill, '{"id": 7}')
    for_others = run_check(capsys, shop, NAME, bill)

    damage(shop, manager)

    assert run_check(capsys, shop, NAME, bill) == for_others
    assert "2 files: 1 without a schema, 1 invalid." in for_others[1]
    assert validate(shop, bill)["schema_check"] == "invalid"
    assert blamed in validate(shop)["schema_message"]


def test_validate_when_only_this_computer_names_the_schema_then_says_so(
    shop: Path,
) -> None:
    url = address(shop, "boolean")
    words = (
        "Only this computer assigns this schema to the file, and the commit check leaves "
        "that out: "
        f"{url}: "
    )
    added = add(shop)
    for place in (f"named by {added}", "saved for this file"):
        told = hook_report(shop)

        assert validate(shop)["only_on_this_computer"] == {url: place}
        assert told.startswith(f"{words}{place}.\n{shop / NAME} breaks its schema")
        for part in ("data", "schema"):
            shown = to_jsonable_python(data(str(shop / NAME), data_type=part))
            assert f"{words}{place}." in str(shown)
        save(shop)


def test_hook_when_a_file_fits_what_only_this_computer_has_then_says_nothing(
    shop: Path,
) -> None:
    save(shop, "integer")

    assert validate(shop)["schema_check"] == "valid"
    assert not hook_report(shop)


def test_validate_when_schemas_of_this_computer_fit_equally_then_it_names_none_as_used(
    shop: Path,
) -> None:
    add(shop, "string", "first")
    add(shop, "integer", "second")

    checked = validate(shop)

    assert checked["schemas_found"] == 2
    assert "only_on_this_computer" not in checked


def test_validate_when_the_saved_settings_are_broken_then_no_schema_is_called_local(
    shop: Path, manager: SchemaManager
) -> None:
    break_the_settings(shop, manager)

    checked = validate(shop)

    assert checked["schema_info"]["url"] == manager.config_path.as_uri()
    assert "only_on_this_computer" not in checked


def test_file_when_it_turns_its_schema_off_then_a_saved_one_does_not_count(
    shop: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    name = "off.yaml"
    write(shop / name, "# $schema: none\nid: 7\n")

    saved = save(shop, name=name)

    assert saved["message"] == (
        "User schema association saved, but it has no effect, because this counts "
        "first: The file turns its schema off with $schema=none"
    )
    assert "$schema=none" in validate(shop, name)["schema_message"]
    assert run_check(capsys, shop, name) == (0, "1 file: 1 without a schema.\n")


def test_associate_when_it_has_no_effect_then_says_what_counts_first(
    shop: Path,
) -> None:
    saved = "User schema association saved"
    first = f"{saved}, but it has no effect, because this counts first: "
    url = address(shop, "string")
    own = shop / ".schemas/catalog.json"

    assert save(shop)["message"] == saved

    in_the_catalog(shop)
    assert save(shop)["message"] == f"{first}Order ({url}, named by {own})"

    associate(shop, *(entry(n, f"{n}.json", "data/orders/*") for n in "ab"))
    several = validate(shop)["schema_message"]
    assert several.startswith("2 schemas fit this file equally, so none was used.")
    assert save(shop)["message"] == f"{first}{several}"

    write(own, "{")
    told = save(shop)["message"]
    assert told.startswith(
        f"{first}The project schema associations ({own.as_uri()}): this file is not"
    )

    in_the_file(shop)
    assert save(shop)["message"] == (
        f"{first}In-file $schema ({url}, named by {shop / NAME})"
    )


def test_associate_when_the_file_is_a_side_file_then_says_that_the_server_has_its_schema(
    shop: Path,
) -> None:
    write(shop / SIDE_FILE, "{}")

    told = save(shop, name=SIDE_FILE)["message"]

    assert "it has no effect, because this counts first: The side file (" in told


def test_find_when_a_schema_can_be_saved_then_says_when_that_has_no_effect(
    shop: Path,
) -> None:
    save(shop)

    steps = data_schema("find", str(shop / NAME))["next"]

    assert steps["assign_on_this_computer"].endswith(
        "the url of a schema as schema_url. It has no effect while the file or the "
        "project names a schema for the file, and the command check leaves it out"
    )
    assert "disassociate" not in json.dumps(steps)


def test_find_when_a_schema_is_saved_then_an_entry_that_follows_it_counts(
    shop: Path,
) -> None:
    save(shop)
    associate(shop)

    step = data_schema("find", str(shop / NAME))["next"]["assign_for_everyone"]
    associate(shop, step["entry"] | {"url": address(shop, "string")})

    assert validate(shop)["schema_info"]["source"] == "project"


PERSON = "https://acme.example/person.json"
NOT_A_NUMBER = "$.age: 'eighty' is not of type 'integer'"
NOT_A_LIST = "$.age: 'eighty' is not of type 'array'"


def age_is(value_type: str, address: str = PERSON) -> str:
    return json.dumps({"$id": address, "properties": {"age": {"type": value_type}}})


@pytest.fixture
def web(mocker: MockerFixture) -> dict[str, str]:
    """Make a web that has only these texts, by their addresses."""
    pages: dict[str, str] = {}

    def respond(request: httpx.Request) -> httpx.Response:
        text = pages.get(str(request.url))
        return httpx.Response(404) if text is None else httpx.Response(200, text=text)

    mocker.patch("httpx.HTTPTransport.handle_request", side_effect=respond)
    return pages


@pytest.fixture
def people(
    shop: Path, manager: SchemaManager, web: dict[str, str], mocker: MockerFixture
) -> Path:
    """Make a project whose catalog gives a file a schema at a web address."""
    mocker.patch.object(Path, "home", return_value=shop.parent / "home")
    manager.config_path = schema_cache_dir() / "schema_config.json"
    web[PERSON] = age_is("integer")
    write(shop / NAME, '{"age": "eighty"}')
    associate(shop, entry("Person", PERSON, "data/orders/*"))
    return shop


def copy_in_an_added_folder(shop: Path, content: str) -> str:
    copy = write(shop.parent / "added/person.json", content)
    data_schema("add_dir", path=str(Path(copy).parent))
    return copy


def copy_in_a_scanned_folder(shop: Path, content: str) -> str:
    copy = write(shop.parent / "other/schemas/person.json", content)
    data_schema("scan", search_paths=[str(shop.parent / "other")])
    return copy


def copy_of_an_extension(_shop: Path, content: str) -> str:
    return write(Path.home() / ".vscode/extensions/acme.tool-1.0.0/p.json", content)


ON_THIS_COMPUTER = pytest.mark.parametrize(
    "keep_copy",
    [copy_in_an_added_folder, copy_in_a_scanned_folder, copy_of_an_extension],
)
COPY_ONLY_HERE = (
    "Only this computer has the copy that gives a schema its content, and the commit "
    "check leaves that copy out: "
)
COPY_IN_CACHE_DIRS = "A copy from MCP_SCHEMA_CACHE_DIRS gives a schema its content: "


@ON_THIS_COMPUTER
def test_check_when_only_this_computer_has_a_copy_then_checks_against_the_address(
    people: Path,
    keep_copy: Callable[[Path, str], str],
    capsys: pytest.CaptureFixture[str],
) -> None:
    keep_copy(people, age_is("string"))

    assert run_check(capsys, people) == (
        1,
        (
            f"{people / NAME}: breaks its schema ({PERSON}): {NOT_A_NUMBER}\n"
            "1 file: 1 invalid.\n"
        ),
    )


@ON_THIS_COMPUTER
def test_check_when_the_address_is_offline_then_names_the_copy_that_it_leaves_out(
    people: Path,
    web: dict[str, str],
    keep_copy: Callable[[Path, str], str],
    capsys: pytest.CaptureFixture[str],
) -> None:
    web.clear()
    copy = keep_copy(people, age_is("integer"))

    exit_code, told = run_check(capsys, people)

    assert exit_code == 0
    assert "1 file: 1 not checked." in told
    assert (
        f"has this address in {people / '.schemas'}. The check leaves out {copy}, a copy "
        "that only this computer has. The file is not checked until" in told
    )


@ON_THIS_COMPUTER
def test_validate_when_only_this_computer_has_a_copy_then_each_reply_names_it(
    people: Path, keep_copy: Callable[[Path, str], str]
) -> None:
    copy = keep_copy(people, age_is("array"))

    told = hook_report(people)
    checked = validate(people)

    words = f"{COPY_ONLY_HERE}{copy}: {PERSON}."
    assert told.startswith(f"{words}\n{people / NAME} breaks its schema")
    assert f"({PERSON}, in {copy})" in told
    assert NOT_A_LIST in told
    assert checked["copies_only_on_this_computer"] == {copy: PERSON}
    assert checked["schema_info"]["file"] == checked["schema_file"] == copy
    assert checked["schema_message"] == NOT_A_LIST
    for part in ("data", "schema"):
        shown = to_jsonable_python(data(str(people / NAME), data_type=part))
        assert words in str(shown)


@pytest.mark.parametrize("online", [True, False])
def test_copy_when_it_is_in_a_cache_dir_then_it_counts_everywhere_and_is_named(
    people: Path,
    web: dict[str, str],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    online: bool,
) -> None:
    if not online:
        web.clear()
    copy = write(people.parent / "shared/person.json", age_is("array"))
    monkeypatch.setenv("MCP_SCHEMA_CACHE_DIRS", str(Path(copy).parent))

    checked = validate(people)

    words = f"{COPY_IN_CACHE_DIRS}{copy}: {PERSON}"
    assert run_check(capsys, people) == (
        1,
        (
            f"{people / NAME}: breaks its schema ({PERSON}, in {copy}): {NOT_A_LIST}\n"
            f"{words}\n1 file: 1 invalid.\n"
        ),
    )
    assert checked["copies_from_cache_dirs"] == {copy: PERSON}
    assert "copies_only_on_this_computer" not in checked
    assert hook_report(people).startswith(f"{words}.\n")


def test_check_when_a_file_fits_a_copy_from_a_cache_dir_then_names_the_copy(
    people: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    copy = write(people.parent / "shared/person.json", age_is("string"))
    monkeypatch.setenv("MCP_SCHEMA_CACHE_DIRS", str(Path(copy).parent))

    assert run_check(capsys, people) == (
        0,
        f"{COPY_IN_CACHE_DIRS}{copy}: {PERSON}\n1 file: 1 valid.\n",
    )


def test_check_when_an_added_folder_has_another_copy_then_the_cache_dir_counts(
    people: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    added = copy_in_an_added_folder(people, age_is("string"))
    shared = write(people.parent / "shared/person.json", age_is("array"))
    monkeypatch.setenv("MCP_SCHEMA_CACHE_DIRS", str(Path(shared).parent))

    exit_code, told = run_check(capsys, people)

    assert exit_code == 1
    assert shared in told
    assert added not in told
    assert validate(people)["schema_info"]["file"] == added


def test_validate_when_the_downloaded_schema_is_only_false_then_no_copy_replaces_it(
    people: Path, manager: SchemaManager
) -> None:
    write(download_path(manager.cache_dir, PERSON), "false")
    copy_of_an_extension(people, age_is("string"))

    checked = validate(people)

    assert checked["schema_check"] == "invalid"
    assert "copies_only_on_this_computer" not in checked


def test_copy_when_its_folder_is_added_and_a_cache_dir_then_the_check_has_it_too(
    people: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    copy = copy_in_an_added_folder(people, age_is("string"))
    monkeypatch.setenv("MCP_SCHEMA_CACHE_DIRS", str(Path(copy).parent))

    checked = validate(people)

    assert checked["copies_from_cache_dirs"] == {copy: PERSON}
    assert "copies_only_on_this_computer" not in checked
    assert run_check(capsys, people)[1].startswith(f"{COPY_IN_CACHE_DIRS}{copy}: ")


def test_check_when_a_later_cache_dir_is_also_added_then_the_first_one_counts(
    people: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    first = write(people.parent / "first/person.json", age_is("array"))
    added = copy_in_an_added_folder(people, age_is("string"))
    folders = os.pathsep.join(str(Path(copy).parent) for copy in (first, added))
    monkeypatch.setenv("MCP_SCHEMA_CACHE_DIRS", folders)

    exit_code, told = run_check(capsys, people)

    assert exit_code == 1
    assert f"{COPY_IN_CACHE_DIRS}{first}: {PERSON}\n" in told
    assert added not in told


def test_copy_when_the_download_is_damaged_then_it_counts_as_without_a_download(
    people: Path,
    manager: SchemaManager,
    web: dict[str, str],
    capsys: pytest.CaptureFixture[str],
) -> None:
    web.clear()
    write(download_path(manager.cache_dir, PERSON), '{"type": ')
    copy = copy_of_an_extension(people, age_is("array"))

    assert validate(people)["schema_message"] == NOT_A_LIST
    assert f"The check leaves out {copy}, a copy" in run_check(capsys, people)[1]


def refuse_access(monkeypatch: pytest.MonkeyPatch, place: Path) -> None:
    """Make a place one of which Python 3.13 raises an error, and not that it is missing."""
    allowed = os.stat

    def stat(path: Any, **options: Any) -> os.stat_result:
        if path in (place, str(place)):
            raise PermissionError
        return allowed(path, **options)

    monkeypatch.setattr(os, "stat", stat)


def keep_download(manager: SchemaManager, content: str, days_old: float) -> None:
    file = download_path(manager.cache_dir, PERSON)
    write(file, content)
    changed = time.time() - days_old * 86400
    os.utime(file, (changed, changed))


def told_by_validate(people: Path, _capsys: pytest.CaptureFixture[str]) -> str:
    return json.dumps(validate(people).get("old_copies_used"))


def told_by_check(people: Path, capsys: pytest.CaptureFixture[str]) -> str:
    return run_check(capsys, people)[1]


def told_after_an_edit(people: Path, _capsys: pytest.CaptureFixture[str]) -> str:
    return hook_report(people)


def told_with_the_schema(people: Path, _capsys: pytest.CaptureFixture[str]) -> str:
    return json.dumps(
        to_jsonable_python(data(str(people / NAME), data_type="schema"))["message"]
    )


READERS = [told_by_validate, told_by_check, told_after_an_edit, told_with_the_schema]


@pytest.mark.parametrize(("days_old", "age"), [(1.5, "1 day"), (30.5, "30 days")])
@pytest.mark.parametrize("told_by", READERS)
def test_schema_when_only_an_old_download_is_left_then_the_reply_says_how_old_it_is(
    people: Path,
    manager: SchemaManager,
    web: dict[str, str],
    capsys: pytest.CaptureFixture[str],
    told_by: Callable[[Path, pytest.CaptureFixture[str]], str],
    days_old: float,
    age: str,
) -> None:
    web.clear()
    keep_download(manager, age_is("integer"), days_old)

    told = told_by(people, capsys)

    assert PERSON in told
    assert f"downloaded {age} ago, the server answered HTTP 404" in told


@pytest.mark.parametrize(
    ("online", "days_old"), [(True, 30), (False, 0.5)], ids=["refreshed", "recent"]
)
@pytest.mark.parametrize("told_by", READERS)
def test_schema_when_its_download_is_not_old_then_the_reply_does_not_speak_of_it(
    people: Path,
    manager: SchemaManager,
    web: dict[str, str],
    capsys: pytest.CaptureFixture[str],
    told_by: Callable[[Path, pytest.CaptureFixture[str]], str],
    online: bool,
    days_old: float,
) -> None:
    if not online:
        web.clear()
    keep_download(manager, age_is("integer"), days_old)

    assert "downloaded" not in told_by(people, capsys)


@pytest.mark.parametrize("named_by", ["add_dir", "environment", "extension"])
def test_check_when_a_folder_for_copies_cannot_be_examined_then_it_is_ignored(
    people: Path, monkeypatch: pytest.MonkeyPatch, named_by: str
) -> None:
    if named_by == "add_dir":
        copy = copy_in_an_added_folder(people, age_is("string"))
    elif named_by == "extension":
        copy = copy_of_an_extension(people, age_is("string"))
    else:
        copy = write(people.parent / "shared/person.json", age_is("string"))
        monkeypatch.setenv("MCP_SCHEMA_CACHE_DIRS", str(Path(copy).parent))
    refuse_access(monkeypatch, Path(copy).parent)

    assert f"breaks its schema ({PERSON}): {NOT_A_NUMBER}" in hook_report(people)


def test_check_when_the_download_cannot_be_examined_then_it_is_not_silent(
    people: Path, manager: SchemaManager, monkeypatch: pytest.MonkeyPatch
) -> None:
    refuse_access(monkeypatch, download_path(manager.cache_dir, PERSON))

    assert hook_report(people)


@pytest.mark.e2e
def test_check_when_a_cache_dir_is_in_the_home_of_nobody_then_it_is_ignored(
    people: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    copy = write(people.parent / "shared/person.json", age_is("array"))
    folders = os.pathsep.join(["~no-such-user/schemas", str(Path(copy).parent)])
    monkeypatch.setenv("MCP_SCHEMA_CACHE_DIRS", folders)

    assert f"{COPY_IN_CACHE_DIRS}{copy}: {PERSON}\n" in run_check(capsys, people)[1]


@pytest.mark.parametrize("added_with", ["add_dir", "environment"])
def test_check_when_a_bare_name_is_given_then_only_a_cache_dir_has_the_file(
    people: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    added_with: str,
) -> None:
    write(people / NAME, '{"$schema": "person.schema.json", "age": "eighty"}')
    content = '{"properties": {"age": {"type": "integer"}}}'
    schema = write(people.parent / "named/person.schema.json", content)
    if added_with == "add_dir":
        data_schema("add_dir", path=str(Path(schema).parent))
    else:
        monkeypatch.setenv("MCP_SCHEMA_CACHE_DIRS", str(Path(schema).parent))

    checked = validate(people)
    exit_code, told = run_check(capsys, people)

    assert checked["schema_message"] == NOT_A_NUMBER
    if added_with == "add_dir":
        assert checked["copies_only_on_this_computer"] == {schema: "person.schema.json"}
        assert exit_code == 0
        assert f"no such file. The check leaves out {schema}, a copy that only" in told
    else:
        assert exit_code == 1
        assert f"{COPY_IN_CACHE_DIRS}{schema}: person.schema.json\n" in told


def test_check_when_the_address_of_a_copy_has_a_secret_then_does_not_show_it(
    people: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    url = "https://user:hunter2@c.example/s.json?token=hunter2"
    associate(people, entry("Person", url, "data/orders/*"))
    copy = write(people.parent / "shared/s.json", age_is("string", url))
    monkeypatch.setenv("MCP_SCHEMA_CACHE_DIRS", str(Path(copy).parent))

    _, told = run_check(capsys, people)

    assert f"{copy}: https://...@c.example/s.json?...\n" in told
    assert "hunter2" not in told


def test_find_when_a_copy_gives_a_schema_its_content_then_names_it_as_validate_does(
    people: Path,
) -> None:
    copy = copy_in_an_added_folder(people, age_is("string"))

    found = data_schema("find", str(people / NAME))

    assert found["schemas"][0]["file"] == copy
    assert found["copies_only_on_this_computer"] == {copy: PERSON}


@pytest.mark.parametrize("keep_copy", [copy_in_a_scanned_folder, copy_of_an_extension])
def test_validate_when_the_schema_was_just_downloaded_then_a_copy_has_to_be_named(
    people: Path, keep_copy: Callable[[Path, str], str]
) -> None:
    validate(people)
    copy = keep_copy(people, age_is("array"))

    downloaded = validate(people)["schema_message"]
    data_schema("add_dir", path=str(Path(copy).parent))

    assert downloaded == NOT_A_NUMBER
    assert validate(people)["schema_message"] == NOT_A_LIST


def test_associate_when_only_a_copy_has_a_schema_then_its_name_can_be_saved(
    people: Path,
) -> None:
    url = "urn:acme:person"
    associate(people, entry("Person", url, "data/bills/*"))
    copy_in_an_added_folder(people, age_is("integer", url))

    saved = data_schema("associate", str(people / NAME), schema_name="Person")

    assert saved["schema_url"] == url
    assert validate(people)["schema_message"] == NOT_A_NUMBER


@pytest.mark.parametrize("added_with", ["add_dir", "environment"])
def test_copy_when_the_project_has_a_file_with_the_address_then_the_file_counts(
    people: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    added_with: str,
) -> None:
    own = write(people / ".schemas/person.json", age_is("integer"))
    copy = write(people.parent / "copies/person.json", age_is("string"))
    if added_with == "add_dir":
        data_schema("add_dir", path=str(Path(copy).parent))
    else:
        monkeypatch.setenv("MCP_SCHEMA_CACHE_DIRS", str(Path(copy).parent))

    checked = validate(people)

    assert checked["schema_info"]["file"] == own
    assert checked["schema_message"] == NOT_A_NUMBER
    assert run_check(capsys, people) == (
        1,
        (
            f"{people / NAME}: breaks its schema ({PERSON}, in {own}): {NOT_A_NUMBER}\n"
            "1 file: 1 invalid.\n"
        ),
    )
