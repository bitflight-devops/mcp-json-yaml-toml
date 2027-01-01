"""Tests for where the search for a schema ends: root, a repository, and the home folder."""

from __future__ import annotations

import json
from pathlib import Path
from typing import TYPE_CHECKING, Any

import pytest

from mcp_json_yaml_toml.check import check_files
from mcp_json_yaml_toml.server import data_schema
from mcp_json_yaml_toml.tests.test_change_check import git
from mcp_json_yaml_toml.tests.test_git_files import (
    SIDE_FILE,
    associate,
    catalog,
    entry,
    hook_report,
    id_is,
    start_manager,
    validate,
)
from mcp_json_yaml_toml.tests.test_schema_choice import write

if TYPE_CHECKING:
    from collections.abc import Callable

    from pytest_mock import MockerFixture

    from mcp_json_yaml_toml.schemas import SchemaManager

pytestmark = pytest.mark.integration

NAME = "data/orders/a.json"
LEFT_OUT = (
    "Only this computer assigns a schema to this file, and the check leaves that out: "
)
ONLY_HERE = (
    "Only this computer assigns this schema to the file, and the commit check leaves "
    "that out: "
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


def test_root_when_an_address_is_known_further_up_then_it_is_not_looked_for_there(
    shop: Path, app: Path
) -> None:
    urn = "urn:acme:order"
    associate(app, entry("Order", urn, "data/orders/*"))
    content = {"$id": urn, **json.loads(id_is("string"))}
    write(shop / ".schemas/order.json", json.dumps(content))
    associate(shop)
    assert validate(app)["schema_message"] == breaks("string")

    side_file(app, root=True)

    assert validate(app)["schema_message"].startswith(
        "A schema for this file could not be used or looked up"
    )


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


@pytest.fixture(params=["above"])
def outside(shop: Path) -> Path:
    """A folder that only this computer has: the one that holds the repository."""
    return shop.parent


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
    shop: Path, outside: Path
) -> None:
    urn = "urn:acme:order"
    associate(shop, entry("Order", urn, "data/**"))
    content = {"$id": urn, **json.loads(id_is("string"))}
    write(shop / ".schemas/order.json", json.dumps(content))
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
    if result:
        assert checked["schema_check"] == "not checked"
        assert result in checked["schema_message"]
        assert str(place) in checked["schema_message"].replace("file://", "")
    else:
        assert checked["unknown_keys"] == {place: "$.future"}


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
