"""Tests for where the search for a schema ends: root, a repository, and the home folder."""

from __future__ import annotations

import json
from pathlib import Path
from typing import TYPE_CHECKING, Any

import httpx
import pytest
from fastmcp.exceptions import ToolError
from pydantic_core import to_jsonable_python

from mcp_json_yaml_toml.check import check_files
from mcp_json_yaml_toml.schemas import git_files, lookup
from mcp_json_yaml_toml.server import data_schema
from mcp_json_yaml_toml.tests.mcp_protocol_client import server_command
from mcp_json_yaml_toml.tests.test_change_check import git
from mcp_json_yaml_toml.tests.test_e2e_check import run
from mcp_json_yaml_toml.tests.test_git_files import (
    HOST,
    SIDE_FILE,
    GitHost,
    associate,
    catalog,
    entry,
    hook_report,
    id_is,
    start_host,
    start_manager,
    validate,
)
from mcp_json_yaml_toml.tests.test_schema_choice import write
from mcp_json_yaml_toml.tests.test_schema_identity import link
from mcp_json_yaml_toml.tools.data import data

if TYPE_CHECKING:
    from collections.abc import Callable

    from pytest_mock import MockerFixture

    from mcp_json_yaml_toml.schemas import SchemaManager

pytestmark = pytest.mark.integration

NAME = "data/orders/a.json"
LEFT_OUT = (
    "What assigns a schema to this file is not in its project, and the check leaves that "
    "out: "
)
ONLY_HERE = (
    "What assigns this schema to the file is not in its project, and the commit check "
    "leaves that out: "
)


FILE_AS_URL = (
    "A call does not look for an address in the folders outside the project. For a schema "
    "with a file and the source computer, user, or added, pass that file as schema_url"
)


@pytest.fixture(autouse=True)
def manager(tmp_path: Path, extensions: Path, mocker: MockerFixture) -> SchemaManager:
    return start_manager(tmp_path, mocker)


@pytest.fixture
def shop(tmp_path: Path) -> Path:
    """Make a repository with a file that no schema fits."""
    shop = tmp_path / "work/shop"
    (shop / ".git").mkdir(parents=True)
    write(shop / NAME, '{"id": 7}')
    return shop


@pytest.fixture
def app(shop: Path) -> Path:
    """Make a folder of the repository with such a file."""
    write(shop / "app" / NAME, '{"id": 7}')
    return shop / "app"


def add(folder: Path, value_type: str, pattern: str = "**/a.json") -> str:
    """Give a folder a catalog with a schema that says which type an id has."""
    associate(folder, entry(value_type, f"{value_type}.json", pattern))
    return write(folder / f".schemas/{value_type}.json", id_is(value_type))


def side_file(folder: Path, **keys: Any) -> str:
    return write(folder / SIDE_FILE, json.dumps(keys))


def breaks(value_type: str) -> str:
    return f"$.id: 7 is not of type '{value_type}'"


def run_check(capsys: pytest.CaptureFixture[str], file: Path) -> tuple[int, str]:
    exit_code = check_files([str(file)])
    return exit_code, capsys.readouterr().out


def ends_at(side_file: str, *passed: Path) -> str:
    """Say what a reply says of a root."""
    return (
        f"root in {side_file} ends the search there, so what is further away does not "
        f"count: {', '.join(str(folder / '.schemas') for folder in passed)}"
    )


def test_root_when_a_folder_further_up_fits_then_no_reader_uses_it(
    shop: Path, app: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    add(shop, "string")
    of_root = side_file(app, root=True)

    checked = validate(app)
    found = data_schema("find", str(app / NAME))

    assert checked["schema_message"].startswith(
        "No schema is assigned to this file, so its keys and values were not checked. "
        f"{ends_at(of_root, shop)}.\nTo list, view, "
    )
    assert found["message"] == ends_at(of_root, shop)
    assert found["schemas"] == []
    assert not hook_report(app)
    assert run_check(capsys, app / NAME) == (0, "1 file: 1 without a schema.\n")
    assert validate(shop)["schema_message"] == breaks("string")


def test_root_when_it_is_false_then_a_folder_further_up_counts(
    shop: Path, app: Path
) -> None:
    add(shop, "string")
    side_file(app, root=False)

    checked = validate(app)

    assert checked["schema_message"] == breaks("string")
    assert "unknown_keys" not in checked


def test_root_when_its_folder_extends_a_catalog_then_that_one_counts(
    shop: Path, app: Path
) -> None:
    add(shop / "shared", "boolean")
    add(shop, "string")
    side_file(app, root=True, extends=["../../shared"])

    assert validate(app)["schema_message"] == breaks("boolean")


def test_root_when_only_an_extended_side_file_has_it_then_it_has_no_effect(
    shop: Path, app: Path
) -> None:
    side_file(shop / "shared", root=True)
    add(shop, "string")
    side_file(app, extends=["../../shared"])

    assert validate(app)["schema_message"] == breaks("string")


def test_root_when_nothing_is_further_up_then_the_reply_does_not_speak_of_it(
    shop: Path,
) -> None:
    without_it = validate(shop)["schema_message"]
    side_file(shop, root=True)

    assert validate(shop)["schema_message"] == without_it


@pytest.mark.parametrize("root", [True, "yes"])
def test_root_when_an_address_is_known_further_up_then_it_is_not_looked_for_there(
    shop: Path, app: Path, root: object
) -> None:
    urn = "urn:acme:order"
    associate(app, entry("Order", urn, "data/orders/*"))
    content = {"$id": urn, **json.loads(id_is("string"))}
    write(shop / ".schemas/order.json", json.dumps(content))
    associate(shop)
    assert validate(app)["schema_message"] == breaks("string")

    of_root = side_file(app, root=root)

    checked = validate(app)
    assert checked["schema_check"] == "not checked"
    looked_in = f"this address in {app / '.schemas'}. "
    if root is True:
        assert f"{looked_in}{ends_at(of_root, shop)}." in checked["schema_message"]
    else:
        assert looked_in in checked["schema_message"]
        assert list(checked["catalogs_not_read"]) == [of_root]


def test_root_when_a_nearer_side_file_is_broken_then_a_reply_names_only_that_one(
    shop: Path, app: Path
) -> None:
    inner = app / "inner"
    associate(inner, entry("Order", "urn:acme:order", "data/orders/*"))
    associate(shop)
    write(inner / NAME, "{}")
    broken = side_file(inner, root="yes")
    side_file(app, root=True)

    checked = validate(inner)

    assert list(checked["catalogs_not_read"]) == [broken]
    assert "root in" not in checked["schema_message"]


def test_root_when_explicit_only_is_further_up_then_a_public_schema_counts(
    shop: Path, app: Path, manager: SchemaManager
) -> None:
    url = (shop / "public.json").as_uri()
    write(shop / "public.json", id_is("string"))
    write(manager.catalog_path, catalog(entry("Public", url, "a.json")))
    side_file(shop, explicitOnly=["**"])
    assert "explicitOnly" in validate(app)["schema_message"]

    side_file(app, root=True)

    assert breaks("string") in validate(app)["schema_message"]


def test_root_when_explicit_only_ends_the_search_too_then_the_reply_names_both(
    shop: Path, app: Path
) -> None:
    add(shop, "string")
    of_both = side_file(app, root=True, explicitOnly=["data/**"])

    found = data_schema("find", str(app / NAME))

    assert found["message"] == (
        f"explicitOnly in {of_both} has the pattern data/**, so no schema from a public "
        f"list or an editor extension counts. {ends_at(of_both, shop)}"
    )


def test_root_when_it_is_neither_true_nor_false_then_only_what_is_nearer_counts(
    shop: Path, app: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    add(shop, "string")
    broken = app / SIDE_FILE
    side_file(app, root="yes")

    checked = validate(app)
    exit_code, told = run_check(capsys, app / NAME)

    why = (
        "the side file, which says what else counts "
        f"({broken.as_uri()}): $.root: 'yes' is not of type 'boolean'"
    )
    assert checked["schema_check"] == "not checked"
    assert why in checked["schema_message"]
    assert why in hook_report(app)
    assert why in told
    assert (exit_code, told.splitlines()[-1]) == (0, "1 file: 1 not checked.")

    add(app, "boolean")
    assert validate(app)["schema_message"] == breaks("boolean")

    associate(app)
    add(app / "data", "integer")
    assert validate(app)["schema_check"] == "valid"


def live_in(folder: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Make a folder the home folder."""
    monkeypatch.setattr(lookup, "home_folder", lambda: folder)
    return folder


@pytest.fixture
def home(home: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    return live_in(home, monkeypatch)


@pytest.fixture(params=["above", "home"])
def outside(shop: Path, home: Path, request: pytest.FixtureRequest) -> Path:
    """A folder that only this computer has: the one with the repository, or the home."""
    return shop.parent if request.param == "above" else home


def left_out(shop: Path, named: str) -> str:
    return f"{LEFT_OUT}{shop / NAME}: {named}\n"


def test_outside_when_it_has_a_schema_then_this_computer_uses_it_and_check_names_it(
    shop: Path, outside: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    for_others = run_check(capsys, shop / NAME)
    url = Path(add(outside, "string")).as_uri()

    checked = validate(shop)
    exit_code, told = run_check(capsys, shop / NAME)

    named_by = outside / ".schemas/catalog.json"
    assert checked["schema_message"] == breaks("string")
    assert checked["schema_info"]["source"] == "computer"
    assert checked["only_on_this_computer"] == {url: f"named by {named_by}"}
    assert hook_report(shop).startswith(f"{ONLY_HERE}{url}: named by {named_by}.\n")
    assert told == left_out(shop, f"{url}, named by {named_by}") + for_others[1]
    assert exit_code == for_others[0] == 0


def test_outside_when_others_name_a_schema_too_then_the_project_and_a_saved_one_are_first(
    shop: Path, outside: Path
) -> None:
    add(outside, "string")
    own = Path(write(shop.parent / "own/boolean.json", id_is("boolean"))).as_uri()
    added = write(
        shop.parent / "own/added.json", catalog(entry("Added", own, "a.json"))
    )

    data_schema("add_catalog", name="added", uri=added)
    before_an_added_one = validate(shop)["schema_message"]
    data_schema("associate", str(shop / NAME), schema_url=own)
    after_a_saved_one = validate(shop)["schema_message"]
    add(shop, "array")
    after_the_project = validate(shop)["schema_message"]

    assert before_an_added_one == breaks("string")
    assert after_a_saved_one == breaks("boolean")
    assert after_the_project == breaks("array")


def test_outside_when_the_project_has_the_schema_then_nothing_there_is_read(
    shop: Path, outside: Path, mocker: MockerFixture
) -> None:
    serve(mocker, id_is("string"))
    associate(shop, entry("Order", ADDRESS, "data/**"))
    side_file(outside, future=1, extends=["gone"])

    checked = validate(shop)

    assert checked["schema_message"] == breaks("string")
    assert checked["schema_info"]["source"] == "project"
    assert checked.keys().isdisjoint(["unknown_keys", "only_on_this_computer"])


def test_folders_above_when_several_fit_then_the_nearest_counts(
    shop: Path, tmp_path: Path
) -> None:
    add(tmp_path, "boolean", "work/shop/data/orders/*")
    assert validate(shop)["schema_message"] == breaks("boolean")

    add(shop.parent, "string", "shop/data/orders/*")

    assert validate(shop)["schema_message"] == breaks("string")


def use_a_public_schema(shop: Path, manager: SchemaManager) -> None:
    url = Path(write(shop / "public.json", id_is("string"))).as_uri()
    write(manager.catalog_path, catalog(entry("Public", url, "a.json")))


@pytest.mark.parametrize("has_public", [False, True])
@pytest.mark.parametrize(
    ("keys", "result"),
    [
        ({"explicitOnly": ["**"]}, "explicitOnly in "),
        ({"root": "yes"}, "$.root: 'yes' is not of type 'boolean'"),
        ({"extends": ["no"]}, "there is no such file"),
        ({"future": 1}, ""),
    ],
    ids=["explicitOnly", "broken", "missing", "unknown"],
)
def test_check_when_a_side_file_is_outside_then_the_output_is_as_without_it(
    shop: Path,
    outside: Path,
    manager: SchemaManager,
    capsys: pytest.CaptureFixture[str],
    keys: dict[str, Any],
    result: str,
    *,
    has_public: bool,
) -> None:
    if has_public:
        use_a_public_schema(shop, manager)
    for_others = run_check(capsys, shop / NAME)

    place = side_file(outside, **keys)

    checked = validate(shop)
    assert run_check(capsys, shop / NAME) == for_others
    if "explicitOnly" in keys:
        assert not hook_report(shop)
    if result:
        assert checked["schema_check"] == "not checked"
        assert result in checked["schema_message"]
        assert str(place) in checked["schema_message"].replace("file://", "")
    else:
        assert checked["unknown_keys"] == {place: "$.future"}


def test_outside_when_its_schema_is_missing_then_the_reply_says_so(
    shop: Path, outside: Path
) -> None:
    missing = (outside / "missing.json").as_uri()
    associate(outside, entry("Order", missing, "**/a.json"))

    message = validate(shop)["schema_message"]

    named_by = outside / ".schemas/catalog.json"
    assert f"({missing}, named by {named_by}): the file does not exist." in message


def test_check_when_a_catalog_outside_has_two_that_fit_then_names_both(
    shop: Path, outside: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    associate(outside, *(entry(name, f"{name}.json", "**/a.json") for name in "xy"))

    _, told = run_check(capsys, shop / NAME)

    assert all(f"{outside / '.schemas' / name}.json" in told for name in "xy")


def test_check_when_a_catalog_outside_cannot_be_read_then_it_is_not_called_a_schema(
    shop: Path, outside: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    add(outside / "team", "string", "**")
    side_file(outside, extends=["../team", "../gone"])

    assert validate(shop)["schema_check"] == "not checked"
    assert run_check(capsys, shop / NAME) == (0, "1 file: 1 without a schema.\n")


def as_a_submodule(top: Path) -> Path:
    write(top / "part/.git", "gitdir: ../.git/modules/part\n")
    return top / "part"


def as_a_worktree(top: Path) -> Path:
    write(top / "README", "x")
    git(top, "init", "-q")
    git(top, "add", "README")
    git(top, "-c", "user.name=t", "-c", "user.email=t@e.org", "commit", "-qm", "x")
    git(top, "worktree", "add", "-q", ".claude/worktrees/x")
    return top / ".claude/worktrees/x"


@pytest.mark.parametrize("nest", [as_a_submodule, as_a_worktree])
def test_check_when_a_repository_is_in_another_one_then_leaves_that_one_out(
    tmp_path: Path, nest: Callable[[Path], Path], capsys: pytest.CaptureFixture[str]
) -> None:
    top = tmp_path / "top"
    top.mkdir()
    inner = nest(top)
    write(inner / NAME, '{"id": 7}')
    add(top, "string")

    exit_code, told = run_check(capsys, inner / NAME)

    assert validate(inner)["schema_message"] == breaks("string")
    assert exit_code == 0
    assert str(top / ".schemas/string.json") in told


def test_find_when_a_schema_is_outside_then_it_is_listed_for_the_file_and_its_folder(
    shop: Path, outside: Path
) -> None:
    add(outside, "string")

    of_file, of_folder = (
        data_schema("find", str(place)) for place in (shop / NAME, shop / "data")
    )

    for found in (of_file, of_folder):
        [schema] = found["schemas"]
        assert (schema["name"], schema["source"]) == ("string", "computer")
        assert schema["named_by"] == str(outside / ".schemas/catalog.json")


def test_root_when_a_folder_above_has_it_then_nothing_further_away_counts(
    shop: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    add(tmp_path, "string")
    of_root = side_file(shop.parent, root=True)

    message = validate(shop)["schema_message"]

    assert ends_at(of_root, tmp_path) in message
    assert run_check(capsys, shop / NAME) == (0, "1 file: 1 without a schema.\n")


def test_root_when_the_repository_has_it_then_check_leaves_nothing_out(
    shop: Path, outside: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    add(outside, "string")
    of_root = side_file(shop, root=True)

    assert ends_at(of_root, outside) in validate(shop)["schema_message"]
    assert run_check(capsys, shop / NAME) == (0, "1 file: 1 without a schema.\n")


def test_associate_when_a_schema_is_outside_then_the_saved_one_has_an_effect(
    shop: Path, outside: Path
) -> None:
    url = Path(add(outside, "string")).as_uri()

    saved = data_schema("associate", str(shop / NAME), schema_url=url)

    assert saved["message"] == "User schema association saved"


def test_home_when_a_folder_above_fits_too_then_the_home_folder_is_last(
    shop: Path, home: Path
) -> None:
    add(home, "boolean")
    assert validate(shop)["schema_message"] == breaks("boolean")

    add(shop.parent, "string")

    assert validate(shop)["schema_message"] == breaks("string")


def test_home_when_it_is_above_the_repository_then_it_counts_once_and_last(
    shop: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    live_in(shop.parent, monkeypatch)
    add(shop.parent, "string")
    listed = data_schema("find", str(shop / "data"))["schemas"]

    further_up = add(tmp_path, "boolean")

    assert [schema["name"] for schema in listed] == ["string"]
    assert validate(shop)["schema_message"] == breaks("boolean")
    Path(further_up).with_name("catalog.json").unlink()
    assert validate(shop)["schema_message"] == breaks("string")


@pytest.mark.parametrize("is_above", [True, False])
@pytest.mark.parametrize(
    ("pattern", "fits"),
    [("data/orders/*", True), ("shop/data/orders/*", False), ("**/a.json", True)],
)
def test_home_when_a_pattern_has_folders_then_they_start_in_the_repository(
    shop: Path,
    home: Path,
    monkeypatch: pytest.MonkeyPatch,
    *,
    is_above: bool,
    pattern: str,
    fits: bool,
) -> None:
    if is_above:
        home = live_in(shop.parent, monkeypatch)
    add(home, "string", pattern)

    assert (validate(shop)["schema_check"] == "invalid") == fits


def test_find_when_only_the_home_folder_has_a_catalog_then_no_project_is_known(
    shop: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (shop / ".git").rmdir()
    add(live_in(shop.parent, monkeypatch), "string")

    steps = data_schema("find", str(shop / NAME))["next"]

    assert steps["assign_for_everyone"].endswith(
        "apart from the home folder, no folder above this file has a .git or such a "
        "catalog that can be used"
    )


@pytest.mark.parametrize("starts_in", ["home", "disk"])
def test_home_when_a_file_is_in_no_repository_then_check_leaves_the_catalog_out(
    shop: Path,
    home: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    starts_in: str,
) -> None:
    (shop / ".git").rmdir()
    start = Path(shop.anchor)
    if starts_in == "home":
        start = home = live_in(shop.parent, monkeypatch)
    for_others = run_check(capsys, shop / NAME)

    add(home, "string", "data/orders/*")
    from_the_repository = validate(shop)
    url = Path(
        add(home, "string", (shop / NAME).relative_to(start).as_posix())
    ).as_uri()

    named = f"{url}, named by {home / '.schemas/catalog.json'}"
    assert "No schema" in from_the_repository["schema_message"]
    assert validate(shop)["schema_message"] == breaks("string")
    assert run_check(capsys, shop / NAME) == (0, left_out(shop, named) + for_others[1])


def test_file_when_it_is_in_no_repository_then_each_folder_up_to_the_top_counts(
    shop: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    (shop / ".git").rmdir()
    add(tmp_path, "string", "work/shop/data/orders/*")

    assert validate(shop)["schema_info"]["source"] == "project"
    assert run_check(capsys, shop / NAME)[0] == 1


def test_home_when_it_is_a_repository_then_it_is_the_project_of_its_own_files_only(
    shop: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    dotfiles = live_in(shop.parent, monkeypatch)
    (dotfiles / ".git").mkdir()
    write(dotfiles / NAME, '{"id": 7}')
    add(dotfiles, "string", "data/orders/*")

    assert validate(dotfiles)["schema_info"]["source"] == "project"
    assert run_check(capsys, dotfiles / NAME)[0] == 1
    assert validate(shop)["schema_info"]["source"] == "computer"
    assert run_check(capsys, shop / NAME)[0] == 0


def test_home_when_it_is_inside_the_repository_then_it_counts_as_its_other_folders(
    shop: Path,
    app: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    live_in(app, monkeypatch)
    add(app, "string")
    add(shop, "boolean")
    url = (shop / ".schemas/boolean.json").as_uri()
    data_schema("associate", str(app / NAME), schema_url=url)

    listed = data_schema("find", str(app / NAME))["schemas"]

    assert validate(app)["schema_message"] == breaks("string")
    assert run_check(capsys, app / NAME)[0] == 1
    assert [schema["name"] for schema in listed].count("string") == 1
    assert validate(shop)["schema_message"] == breaks("boolean")
    (shop / ".schemas/catalog.json").unlink()
    assert validate(shop)["schema_check"] == "not checked"


def test_root_when_a_folder_above_has_it_then_the_home_folder_does_not_count(
    shop: Path, home: Path
) -> None:
    add(home, "string")
    of_root = side_file(shop.parent, root=True)

    assert ends_at(of_root, home) in validate(shop)["schema_message"]


def test_root_when_the_home_folder_has_it_then_it_ends_nothing(
    shop: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    side_file(live_in(shop.parent, monkeypatch), root=True)
    add(tmp_path, "string")

    assert validate(shop)["schema_message"] == breaks("string")


def test_search_when_it_is_only_for_words_then_it_finds_what_the_home_folder_has(
    home: Path,
) -> None:
    add(home, "string")

    [found] = data_schema("find", schema_name="string")["schemas"]

    assert (found["source"], found["files"]) == ("computer", ["**/a.json"])


@pytest.mark.e2e
def test_home_when_it_is_a_link_then_it_counts_once_and_last(
    shop: Path, tmp_path: Path
) -> None:
    home = tmp_path / "link"
    link(home, shop.parent)
    associate(
        shop.parent,
        entry("From home", "home.json", "shop/data/orders/*"),
        entry("From the repository", "repository.json", "data/orders/*"),
    )

    command = [*server_command(), "check", NAME]
    checked = run(shop, *command, HOME=str(home), USERPROFILE=str(home))

    assert "repository.json" in checked.stdout
    assert "home.json" not in checked.stdout


ADDRESS = "https://schemas.example.com/order.json"


def with_id(value_type: str) -> str:
    return json.dumps({"$id": ADDRESS, **json.loads(id_is(value_type))})


def serve(mocker: MockerFixture, content: str) -> None:
    """Let each web address have a content, or fail if that is empty."""

    def respond(_: httpx.Request) -> httpx.Response:
        if not content:
            raise httpx.ConnectError("offline")
        return httpx.Response(200, text=content)

    mocker.patch("httpx.HTTPTransport.handle_request", side_effect=respond)


def have_by_id(folder: Path, value_type: str = "boolean") -> str:
    associate(folder)
    return write(folder / ".schemas/order.json", with_id(value_type))


def have_by_source(folder: Path, value_type: str = "boolean") -> str:
    side_file(folder, sources={"https://schemas.example.com/": "../kept/"})
    return write(folder / "kept/order.json", id_is(value_type))


HAVE_IT = pytest.mark.parametrize("have_it", [have_by_id, have_by_source])


def in_the_catalog(shop: Path) -> dict[str, Any]:
    associate(shop, entry("Order", ADDRESS, "data/**"))
    return validate(shop)


def in_the_file(shop: Path) -> dict[str, Any]:
    write(shop / NAME, json.dumps({"$schema": ADDRESS, "id": 7}))
    return validate(shop)


def in_the_call(shop: Path) -> dict[str, Any]:
    return data_schema("validate", str(shop / NAME), schema_url=ADDRESS)


def in_the_public_list(shop: Path) -> dict[str, Any]:
    store = shop.parents[1] / "cache/catalog.json"
    write(store, catalog(entry("Order", ADDRESS, "a.json")))
    return validate(shop)


@HAVE_IT
@pytest.mark.parametrize("is_online", [True, False])
@pytest.mark.parametrize(
    "name_it", [in_the_catalog, in_the_file, in_the_call, in_the_public_list]
)
def test_address_when_a_folder_outside_has_it_then_it_means_the_same_as_for_others(
    shop: Path,
    outside: Path,
    mocker: MockerFixture,
    have_it: Callable[[Path], str],
    name_it: Callable[[Path], dict[str, Any]],
    *,
    is_online: bool,
) -> None:
    serve(mocker, with_id("string") if is_online else "")
    have_it(outside)

    checked = name_it(shop)

    if is_online:
        assert breaks("string") in checked["schema_message"]
    else:
        assert checked["schema_check"] == "not checked"
    assert "file" not in checked["schema_info"]
    assert str(outside / ".schemas") not in checked["schema_message"]


def in_the_catalog_outside(_shop: Path, outside: Path) -> None:
    associate(outside, entry("Order", ADDRESS, "**/a.json"))


def saved(shop: Path, _outside: Path) -> None:
    data_schema("associate", str(shop / NAME), schema_url=ADDRESS)


def added(shop: Path, _outside: Path) -> None:
    place = shop.parent / "added.json"
    write(place, catalog(entry("Order", ADDRESS, "a.json")))
    data_schema("add_catalog", name="added", uri=str(place))


@pytest.mark.parametrize("name_it", [in_the_catalog_outside, saved, added])
@HAVE_IT
def test_address_when_this_computer_names_it_then_the_project_and_then_outside_has_it(
    shop: Path,
    outside: Path,
    mocker: MockerFixture,
    have_it: Callable[..., str],
    name_it: Callable[[Path, Path], None],
) -> None:
    serve(mocker, "")
    file = have_it(outside)
    name_it(shop, outside)

    from_outside = validate(shop)
    own = have_it(shop, "array")
    from_the_project = validate(shop)

    assert from_outside["schema_message"] == breaks("boolean")
    assert from_outside["schema_info"]["file"] == file
    assert from_the_project["schema_message"] == breaks("array")
    assert from_the_project["schema_info"]["file"] == own


@pytest.mark.parametrize("name_it", [in_the_catalog_outside, saved, added])
@HAVE_IT
def test_view_when_the_file_of_a_schema_is_outside_then_says_to_pass_it(
    shop: Path,
    outside: Path,
    mocker: MockerFixture,
    have_it: Callable[[Path], str],
    name_it: Callable[[Path, Path], None],
) -> None:
    serve(mocker, "")
    file = have_it(outside)
    name_it(shop, outside)

    found = data_schema("find", str(shop / NAME))

    assert found["schemas"][0]["file"] == file
    assert FILE_AS_URL in found["next"]["view"]
    viewed = data(str(shop / NAME), data_type="schema", schema_url=file)
    assert "boolean" in str(to_jsonable_python(viewed))


def test_view_when_the_project_has_the_file_of_a_schema_then_its_url_is_enough(
    shop: Path, mocker: MockerFixture
) -> None:
    serve(mocker, "")
    file = have_by_source(shop)
    associate(shop, entry("Order", ADDRESS, "data/**"))

    found = data_schema("find", str(shop / NAME))

    assert found["schemas"][0]["file"] == file
    assert FILE_AS_URL not in found["next"]["view"]
    viewed = data(str(shop / NAME), data_type="schema", schema_url=ADDRESS)
    assert "boolean" in str(to_jsonable_python(viewed))


def test_view_when_a_search_has_no_file_then_says_to_pass_the_file_of_a_schema_too(
    home: Path, mocker: MockerFixture
) -> None:
    serve(mocker, "")
    have_by_source(home)
    associate(home, entry("Order", ADDRESS, "**/a.json"))

    found = data_schema("find", schema_name="order")

    assert "file" in found["schemas"][0]
    assert FILE_AS_URL in found["next"]["view"]


def test_find_when_a_folder_outside_gives_the_schema_then_says_how_to_leave_it_out(
    shop: Path, outside: Path
) -> None:
    associate(outside, entry("Order", "order.json", "**/a.json"))

    option = data_schema("find", str(shop / NAME))["next"]["leave_out_other_folders"]

    key, place = option.split(" in ")[0], option.split(" in ")[1].split(" ends ")[0]
    write(Path(place), f"{{{key}}}")
    found = data_schema("find", str(shop / NAME))
    assert found["schemas"] == []
    assert "leave_out_other_folders" not in found["next"]


@pytest.mark.parametrize("has_repository", [True, False])
def test_find_when_it_says_where_root_goes_then_that_is_the_top_of_the_project(
    shop: Path, app: Path, home: Path, *, has_repository: bool
) -> None:
    if not has_repository:
        (shop / ".git").rmdir()
        associate(shop, entry("Other", "other.json", "**/b.json"))
    associate(home, entry("Order", "order.json", "**/a.json"))
    associate(app, entry("Third", "third.json", "**/c.json"))

    option = data_schema("find", str(app / NAME))["next"]["leave_out_other_folders"]

    assert f"in {shop / '.schemas' / 'config.json'} ends" in option


def test_find_when_this_user_saved_the_schema_then_no_root_would_leave_it_out(
    shop: Path, outside: Path
) -> None:
    associate(outside, entry("Order", "order.json", "**/a.json"))
    data_schema("associate", str(shop / NAME), schema_url=ADDRESS)

    found = data_schema("find", str(shop / NAME))

    assert found["schemas"][0]["source"] == "user"
    assert "leave_out_other_folders" not in found["next"]


def test_address_when_no_folder_has_it_then_the_reply_names_those_outside_too(
    shop: Path, outside: Path, mocker: MockerFixture
) -> None:
    serve(mocker, "")
    associate(shop)
    associate(outside, entry("Order", ADDRESS, "**/a.json"))

    message = validate(shop)["schema_message"]

    places = f"{shop / '.schemas'}, {outside / '.schemas'}"
    assert f"has this address in {places}." in message


def test_address_when_a_root_keeps_only_folders_outside_away_then_it_is_no_reason(
    shop: Path, outside: Path, mocker: MockerFixture
) -> None:
    serve(mocker, "")
    associate(outside, entry("Order", ADDRESS, "**/a.json"))
    associate(shop, entry("Order", ADDRESS, "data/**"))
    of_root = side_file(shop, root=True)
    other = "other/a.json"
    write(shop / other, "{}")
    data_schema("associate", str(shop / other), schema_url=ADDRESS)

    named_by_the_project = validate(shop)["schema_message"]
    saved_here = validate(shop, other)["schema_message"]

    assert f"this address in {shop / '.schemas'}. The file is" in named_by_the_project
    reason = ends_at(of_root, outside)
    assert f"this address in {shop / '.schemas'}. {reason}." in saved_here


@pytest.mark.parametrize("list_it", [in_the_public_list, in_the_catalog])
def test_associate_when_a_source_outside_leads_to_no_file_then_nothing_is_saved(
    shop: Path, outside: Path, mocker: MockerFixture, list_it: Callable[[Path], object]
) -> None:
    serve(mocker, with_id("string"))
    side_file(outside, sources={"https://schemas.example.com/": "gone/"})
    list_it(shop)
    other = write(shop / "other/b.json", "{}")

    with pytest.raises(ToolError, match=r"'Order' cannot be used .*gone/order\.json"):
        data_schema("associate", other, schema_name="Order")

    assert "schema_info" not in data_schema("validate", other)


@pytest.fixture
def host(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> GitHost:
    """Serve a catalog with a schema for the file that every test has."""
    folder = tmp_path / "git"
    folder.mkdir()
    host = start_host(folder, monkeypatch)
    content = catalog(entry("Order", "order.json", "**/a.json"))
    files = {".schemas/catalog.json": content, ".schemas/order.json": id_is("string")}
    host.publish("orders", files, "v1")
    return host


ORDERS = f"git+{HOST}/orders.git#v1"


def test_check_when_a_catalog_outside_is_in_git_then_no_server_is_asked_for_it(
    shop: Path,
    outside: Path,
    host: GitHost,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    for_others = run_check(capsys, shop / NAME)
    extended_by = side_file(outside, extends=[ORDERS], future=1)

    unknown = run_check(capsys, shop / NAME)
    asked_by_check = host.was_asked_for("orders")
    checked = validate(shop)
    asked = host.was_asked_for("orders")
    monkeypatch.setattr(git_files, "MAX_AGE_SECONDS", 0)
    known = run_check(capsys, shop / NAME)

    assert unknown == for_others
    assert asked_by_check == 0
    assert checked["schema_message"] == breaks("string")
    assert checked["schema_info"]["source"] == "computer"
    url = checked["schema_info"]["url"]
    assert url.endswith(":.schemas/order.json")
    place = f"{checked['schema_info']['named_by']}, extended by {extended_by}"
    assert checked["only_on_this_computer"] == {url: f"named by {place}"}
    named = left_out(shop, f"{url}, named by {place}")
    assert known == (0, named + for_others[1])
    assert host.was_asked_for("orders") == asked


def test_check_when_git_is_not_asked_for_one_file_then_it_is_for_the_next(
    shop: Path, outside: Path, host: GitHost, capsys: pytest.CaptureFixture[str]
) -> None:
    del host
    side_file(outside, extends=[ORDERS])
    other = shop.parents[1] / "other"
    write(other / NAME, '{"id": 7}')
    (other / ".git").mkdir()
    side_file(other, extends=[ORDERS])

    exit_code = check_files([str(shop / NAME), str(other / NAME)])

    assert exit_code == 1
    assert "2 files: 1 without a schema, 1 invalid." in capsys.readouterr().out
