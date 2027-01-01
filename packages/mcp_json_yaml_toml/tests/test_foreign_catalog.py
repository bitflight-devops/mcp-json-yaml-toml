"""Tests for catalogs that another user of the computer put above a file."""

from __future__ import annotations

import json
import os
from typing import TYPE_CHECKING

import httpx
import pytest

from mcp_json_yaml_toml.schemas import SchemaManager
from mcp_json_yaml_toml.schemas.shared_folders import owner_of
from mcp_json_yaml_toml.server import data_schema
from mcp_json_yaml_toml.tests.search import find_schemas

if TYPE_CHECKING:
    from pathlib import Path

    from pytest_mock import MockerFixture

pytestmark = pytest.mark.integration

ADMINISTRATOR, ME, ANOTHER = 0, 1000, 2000
FOR_EVERYONE = 0o1777
ADDRESS = "https://schemas.example.com/settings.json"


def write_shared_folder(
    tmp_path: Path, mocker: MockerFixture, *names: str, mode: int = FOR_EVERYONE
) -> Path:
    """Write a file of mine below a folder that has a catalog.

    Args:
        names: The names of the folders in it: ".schemas", and ".git" for a repository.
        mode: The rights of that folder.
    """
    mocker.patch(
        "httpx.HTTPTransport.handle_request",
        side_effect=lambda _: httpx.Response(200, json={"type": "object"}),
    )
    manager = SchemaManager(cache_dir=tmp_path / "cache")
    mocker.patch("mcp_json_yaml_toml.tools.schema.schema_manager", manager)
    shared = tmp_path / "shared"
    for name in names:
        (shared / name).mkdir(parents=True)
    shared.chmod(mode)
    entry = {"name": "Own", "url": ADDRESS, "fileMatch": ["**/app.json"]}
    files = {
        ".schemas/catalog.json": {"schemas": [entry]},
        ".schemas/settings.json": {"$id": ADDRESS, "type": "array"},
        "mine/app.json": {},
        "mine/named.json": {"$schema": ADDRESS},
    }
    (shared / "mine").mkdir()
    for name, content in files.items():
        (shared / name).write_text(json.dumps(content), "utf-8")
    return shared / "mine" / "app.json"


def write_with_owners(
    tmp_path: Path,
    mocker: MockerFixture,
    owners: dict[str, int],
    mode: int = FOR_EVERYONE,
) -> Path:
    """Do what ``write_shared_folder`` does, with an owner for each folder in it."""
    mocker.patch("os.getuid", return_value=ME)

    def find_owner(path: Path) -> int:
        if path.name not in owners or not path.exists():
            raise FileNotFoundError(path)
        return owners[path.name]

    mocker.patch(
        "mcp_json_yaml_toml.schemas.shared_folders.owner_of", side_effect=find_owner
    )
    return write_shared_folder(tmp_path, mocker, *owners, mode=mode)


@pytest.mark.e2e
def test_validate_when_i_put_the_catalog_in_a_folder_for_everyone_then_it_counts(
    tmp_path: Path, mocker: MockerFixture
) -> None:
    app = write_shared_folder(tmp_path, mocker, ".schemas")

    checked = data_schema("validate", str(app))

    assert checked["schema_check"] == "invalid"
    assert "catalogs_not_trusted" not in checked


@pytest.mark.e2e
def test_validate_when_my_catalog_is_above_my_repository_in_such_a_folder_then_it_counts(
    tmp_path: Path, mocker: MockerFixture
) -> None:
    app = write_shared_folder(tmp_path, mocker, ".schemas")
    (app.parent / ".git").mkdir()

    checked = data_schema("validate", str(app))

    assert checked["schema_check"] == "invalid"
    assert checked["schema_info"]["source"] == "computer"
    assert "catalogs_not_trusted" not in checked


@pytest.mark.parametrize("mode", [FOR_EVERYONE, 0o3775, 0o777, 0o775, 0o755])
def test_validate_when_another_user_put_it_above_my_repository_then_it_does_not_count(
    tmp_path: Path, mocker: MockerFixture, mode: int
) -> None:
    app = write_with_owners(tmp_path, mocker, {".schemas": ANOTHER}, mode)
    (app.parent / ".git").mkdir()

    checked = data_schema("validate", str(app))
    for_everyone = find_schemas(
        SchemaManager(tmp_path / "cache"), app, for_everyone=True
    )

    assert checked["schema_check"] == "not checked"
    catalog = app.parents[1] / ".schemas" / "catalog.json"
    why = f"it belongs to user {ANOTHER}, and it is above the repository"
    assert checked["catalogs_not_trusted"] == {str(catalog): why}
    assert for_everyone.notes == {}


@pytest.mark.parametrize("owner", [ME, ADMINISTRATOR])
def test_validate_when_an_administrator_or_i_put_it_above_my_repository_then_it_counts(
    tmp_path: Path, mocker: MockerFixture, owner: int
) -> None:
    app = write_with_owners(tmp_path, mocker, {".schemas": owner}, 0o755)
    (app.parent / ".git").mkdir()

    checked = data_schema("validate", str(app))

    assert checked["schema_check"] == "invalid"
    assert "catalogs_not_trusted" not in checked


def test_validate_when_my_home_folder_names_the_one_of_another_user_then_it_counts(
    tmp_path: Path, mocker: MockerFixture
) -> None:
    app = write_with_owners(tmp_path, mocker, {".schemas": ANOTHER}, 0o755)
    (app.parent / ".git").mkdir()
    home = tmp_path / "home"
    (home / ".schemas").mkdir(parents=True)
    extends = {"extends": ["../../shared"]}
    (home / ".schemas" / "config.json").write_text(json.dumps(extends), "utf-8")
    mocker.patch("mcp_json_yaml_toml.schemas.lookup.home_folder", return_value=home)

    checked = data_schema("validate", str(app))

    assert checked["schema_check"] == "invalid"
    assert checked["schema_info"]["source"] == "computer"
    assert "catalogs_not_trusted" not in checked


@pytest.mark.parametrize(
    "owners",
    [
        {".schemas": ANOTHER},
        {".schemas": ANOTHER, ".git": ANOTHER},
        {".schemas": ANOTHER, ".git": ME},
    ],
    ids=["alone", "with-a-repository", "in-a-repository-of-mine"],
)
def test_validate_when_another_user_put_the_catalog_there_then_says_it_is_not_trusted(
    tmp_path: Path, mocker: MockerFixture, owners: dict[str, int]
) -> None:
    app = write_with_owners(tmp_path, mocker, owners)

    by_pattern = data_schema("validate", str(app))
    by_name = data_schema("validate", str(app.with_name("named.json")))

    assert by_pattern["schema_check"] == "not checked"
    assert by_name["schema_check"] == "valid"
    shared = app.parents[1]
    why = f"it belongs to user {ANOTHER}, and everyone can add files to {shared}"
    left_out = {str(shared / ".schemas" / "catalog.json"): why}
    assert by_pattern["catalogs_not_trusted"] == left_out
    assert by_name["catalogs_not_trusted"] == left_out


@pytest.mark.parametrize(
    "owners",
    [{".schemas": ANOTHER}, {".schemas": ANOTHER, ".git": ME}],
    ids=["alone", "in-a-repository-of-mine"],
)
@pytest.mark.parametrize("has_catalog", [True, False])
def test_find_when_another_user_put_the_catalog_there_then_does_not_offer_it(
    tmp_path: Path, mocker: MockerFixture, owners: dict[str, int], *, has_catalog: bool
) -> None:
    app = write_with_owners(tmp_path, mocker, owners)
    if not has_catalog:
        (app.parents[1] / ".schemas" / "catalog.json").unlink()

    found = data_schema("find", str(app))

    assert ("catalogs_not_trusted" in found) == has_catalog
    assert "that can be used" in found["next"]["assign_for_everyone"]


def test_find_when_my_repository_there_has_no_catalog_then_offers_a_place_for_one(
    tmp_path: Path, mocker: MockerFixture
) -> None:
    app = write_with_owners(tmp_path, mocker, {".schemas": ME, ".git": ME})
    place = app.parents[1] / ".schemas"
    place.rename(tmp_path / "moved")

    found = data_schema("find", str(app))

    step = found["next"]["assign_for_everyone"]
    assert step["add_to_schemas_in"] == str(place / "catalog.json")


@pytest.mark.parametrize(
    ("owners", "mode"),
    [
        ({".schemas": ME}, FOR_EVERYONE),
        ({".schemas": ADMINISTRATOR}, FOR_EVERYONE),
        ({".schemas": ANOTHER}, 0o777),
        ({".schemas": ANOTHER}, 0o1775),
        ({".schemas": ANOTHER, ".git": ME}, 0o755),
    ],
    ids=[
        "mine",
        "of-an-administrator",
        "in-an-open-folder",
        "in-a-folder-of-a-team",
        "in-a-repository",
    ],
)
def test_validate_when_the_catalog_can_be_trusted_then_it_counts(
    tmp_path: Path, mocker: MockerFixture, owners: dict[str, int], mode: int
) -> None:
    app = write_with_owners(tmp_path, mocker, owners, mode)

    checked = data_schema("validate", str(app))

    assert checked["schema_check"] == "invalid"
    assert "catalogs_not_trusted" not in checked


def test_validate_when_another_user_made_a_repository_there_then_mine_above_counts(
    tmp_path: Path, mocker: MockerFixture
) -> None:
    app = write_with_owners(tmp_path, mocker, {".schemas": ANOTHER, ".git": ANOTHER})
    shared = app.parents[1]
    (tmp_path / ".schemas").mkdir()
    for name in ("catalog.json", "settings.json"):
        (shared / ".schemas" / name).rename(tmp_path / ".schemas" / name)

    checked = data_schema("validate", str(app))

    assert checked["schema_check"] == "invalid"


def test_validate_when_another_user_made_a_repository_there_then_mine_can_extend_others(
    tmp_path: Path, mocker: MockerFixture
) -> None:
    app = write_with_owners(tmp_path, mocker, {".schemas": ANOTHER, ".git": ANOTHER})
    (app.parents[1] / ".schemas").rename(tmp_path / ".schemas")
    side_file = app.parent / ".schemas" / "config.json"
    side_file.parent.mkdir()
    side_file.write_text('{"extends": ["../../.."]}', "utf-8")

    checked = data_schema("validate", str(app))

    assert checked["schema_check"] == "invalid"


def test_validate_when_another_user_put_only_a_side_file_there_then_it_is_not_read(
    tmp_path: Path, mocker: MockerFixture
) -> None:
    app = write_with_owners(tmp_path, mocker, {".schemas": ANOTHER})
    catalog = app.parents[1] / ".schemas" / "catalog.json"
    catalog.with_name("config.json").write_text('{"extends": ["../no"]}', "utf-8")
    catalog.unlink()

    checked = data_schema("validate", str(app))

    assert checked["schemas_found"] == 0
    assert list(checked["catalogs_not_trusted"]) == [str(catalog)]


def test_validate_when_my_side_file_names_the_one_of_another_user_then_it_counts(
    tmp_path: Path, mocker: MockerFixture
) -> None:
    app = write_with_owners(tmp_path, mocker, {".schemas": ANOTHER})
    side_file = app.parent / ".schemas" / "config.json"
    side_file.parent.mkdir()
    side_file.write_text('{"extends": ["../.."]}', "utf-8")

    checked = data_schema("validate", str(app))

    assert checked["schema_check"] == "invalid"
    assert "catalogs_not_trusted" not in checked


@pytest.mark.parametrize(
    ("owner", "result"), [(ANOTHER, "valid"), (ME, "invalid")], ids=["another", "me"]
)
def test_validate_when_my_catalog_is_in_the_shared_folder_itself_then_only_my_schemas_count(
    tmp_path: Path, mocker: MockerFixture, owner: int, result: str
) -> None:
    """Only the schema beside the catalog refuses the file, not the one from the web."""
    owners = {".schemas": ANOTHER}
    app = write_with_owners(tmp_path, mocker, owners)
    shared = app.parents[1]
    for name in ("catalog.json", "settings.json"):
        (shared / ".schemas" / name).rename(shared / name)
    owners |= {"catalog.json": ME, "settings.json": owner}
    side_file = app.parent / ".schemas" / "config.json"
    side_file.parent.mkdir()
    side_file.write_text('{"extends": ["../../catalog.json"]}', "utf-8")

    checked = data_schema("validate", str(app))

    assert checked["schema_check"] == result


def test_validate_when_the_catalog_goes_away_during_the_search_then_it_is_not_used(
    tmp_path: Path, mocker: MockerFixture
) -> None:
    app = write_with_owners(tmp_path, mocker, {".schemas": ANOTHER})
    mocker.patch(
        "mcp_json_yaml_toml.schemas.shared_folders.owner_of",
        side_effect=FileNotFoundError,
    )

    checked = data_schema("validate", str(app))

    assert checked["schema_check"] == "not checked"
    [why] = checked["catalogs_not_trusted"].values()
    assert why.startswith("its owner is not known")


def test_owner_of_when_my_link_leads_to_a_folder_of_the_administrator_then_it_is_mine(
    tmp_path: Path,
) -> None:
    link = tmp_path / ".schemas"
    link.symlink_to("/")

    assert owner_of(link) == os.getuid()
