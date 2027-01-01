"""Tests for catalogs that another user of the computer put above a file."""

from __future__ import annotations

import json
import os
from typing import TYPE_CHECKING

import httpx
import pytest

from mcp_json_yaml_toml.schemas import SchemaManager
from mcp_json_yaml_toml.schemas.lookup import catalog_to_edit, owner_of
from mcp_json_yaml_toml.server import data_schema

if TYPE_CHECKING:
    from pathlib import Path

    from pytest_mock import MockerFixture

pytestmark = pytest.mark.integration

ADMINISTRATOR, ME, ANOTHER = 0, 1000, 2000
STICKY = 0o1777
ADDRESS = "https://schemas.example.com/settings.json"


def write_shared_folder(
    tmp_path: Path, mocker: MockerFixture, owners: dict[str, int], mode: int = STICKY
) -> Path:
    """Write a file of mine below a folder that has a catalog.

    Args:
        owners: The owners of ".schemas" and ".git" in that folder. Without one for
            ".git", the folder is no repository.
        mode: The rights of that folder.
    """
    mocker.patch(
        "httpx.HTTPTransport.handle_request",
        side_effect=lambda _: httpx.Response(200, json={"type": "object"}),
    )
    manager = SchemaManager(cache_dir=tmp_path / "cache")
    mocker.patch("mcp_json_yaml_toml.tools.schema.schema_manager", manager)
    mocker.patch("os.getuid", return_value=ME)

    def find_owner(path: Path) -> int:
        if path.name not in owners:
            raise FileNotFoundError(path)
        return owners[path.name]

    mocker.patch("mcp_json_yaml_toml.schemas.lookup.owner_of", side_effect=find_owner)
    shared = tmp_path / "shared"
    for name in owners:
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


@pytest.mark.parametrize(
    "owners",
    [{".schemas": ANOTHER}, {".schemas": ANOTHER, ".git": ANOTHER}],
    ids=["alone", "with-a-repository"],
)
def test_validate_when_another_user_put_the_catalog_there_then_it_does_not_count(
    tmp_path: Path, mocker: MockerFixture, owners: dict[str, int]
) -> None:
    app = write_shared_folder(tmp_path, mocker, owners)

    by_pattern = data_schema("validate", str(app))
    by_name = data_schema("validate", str(app.with_name("named.json")))

    assert by_pattern["schema_check"] == "not checked"
    assert by_name["schema_check"] == "valid"
    assert catalog_to_edit(app.parent) is None


@pytest.mark.parametrize(
    ("owners", "mode"),
    [
        ({".schemas": ME}, STICKY),
        ({".schemas": ADMINISTRATOR}, STICKY),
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
    app = write_shared_folder(tmp_path, mocker, owners, mode)

    checked = data_schema("validate", str(app))

    assert checked["schema_check"] == "invalid"


def test_validate_when_another_user_made_a_repository_there_then_mine_above_counts(
    tmp_path: Path, mocker: MockerFixture
) -> None:
    app = write_shared_folder(tmp_path, mocker, {".schemas": ANOTHER, ".git": ANOTHER})
    shared = app.parents[1]
    (tmp_path / ".schemas").mkdir()
    for name in ("catalog.json", "settings.json"):
        (shared / ".schemas" / name).rename(tmp_path / ".schemas" / name)

    checked = data_schema("validate", str(app))

    assert checked["schema_check"] == "invalid"


def test_owner_of_when_my_link_leads_to_a_folder_of_the_administrator_then_it_is_mine(
    tmp_path: Path,
) -> None:
    link = tmp_path / ".schemas"
    link.symlink_to("/")

    assert owner_of(link) == os.getuid()
