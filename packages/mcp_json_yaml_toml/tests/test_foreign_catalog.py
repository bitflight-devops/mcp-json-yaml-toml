"""Tests for catalogs that another user of the computer put above a file."""

from __future__ import annotations

import json
import os
from typing import TYPE_CHECKING, Any

import httpx
import pytest

from mcp_json_yaml_toml.schemas import SchemaManager
from mcp_json_yaml_toml.schemas.lookup import catalog_to_edit, owner_of
from mcp_json_yaml_toml.server import data_schema

if TYPE_CHECKING:
    from pathlib import Path

    from pytest_mock import MockerFixture

pytestmark = pytest.mark.integration

ADMINISTRATOR, ME, ANOTHER, COLLEAGUE = 0, 1000, 2000, 3000
ADDRESS = "https://schemas.example.com/settings.json"


def validate(
    tmp_path: Path, mocker: MockerFixture, owners: dict[str, int], content: Any
) -> dict[str, Any]:
    """Check a file of mine below a folder with a catalog.

    Args:
        owners: The owners of "shared", the folder, and of ".schemas" and ".git" in it.
            Without an owner for ".git", the folder is no repository.
        content: What is in the file.
    """
    mocker.patch(
        "httpx.HTTPTransport.handle_request",
        side_effect=lambda _: httpx.Response(200, json={"type": "object"}),
    )
    manager = SchemaManager(cache_dir=tmp_path / "cache")
    mocker.patch("mcp_json_yaml_toml.tools.schema.schema_manager", manager)
    mocker.patch("os.getuid", return_value=ME, create=True)
    mocker.patch(
        "mcp_json_yaml_toml.schemas.lookup.owner_of",
        side_effect=lambda path: owners[path.name],
    )
    shared = tmp_path / "shared"
    for name in owners.keys() - {"shared"}:
        (shared / name).mkdir(parents=True)
    entry = {"name": "Own", "url": ADDRESS, "fileMatch": ["**/app.json"]}
    (shared / ".schemas" / "catalog.json").write_text(
        json.dumps({"schemas": [entry]}), "utf-8"
    )
    (shared / ".schemas" / "settings.json").write_text(
        json.dumps({"$id": ADDRESS, "type": "array"}), "utf-8"
    )
    app = shared / "mine" / "app.json"
    app.parent.mkdir()
    app.write_text(json.dumps(content), "utf-8")
    return data_schema("validate", str(app))


@pytest.mark.parametrize(
    "owners",
    [
        {"shared": ADMINISTRATOR, ".schemas": ANOTHER},
        {"shared": ME, ".schemas": ANOTHER},
        {"shared": ADMINISTRATOR, ".schemas": ANOTHER, ".git": ANOTHER},
    ],
    ids=["in-a-folder-for-all", "in-my-folder", "with-a-repository"],
)
def test_validate_when_another_user_put_the_catalog_there_then_says_so(
    tmp_path: Path, mocker: MockerFixture, owners: dict[str, int]
) -> None:
    checked = validate(tmp_path, mocker, owners, {})

    assert checked["schema_check"] == "not checked"
    catalog = tmp_path / "shared" / ".schemas" / "catalog.json"
    assert catalog.as_uri() in checked["schema_message"]
    assert "it belongs to another user" in checked["schema_message"]


@pytest.mark.parametrize(
    "owners",
    [
        {"shared": ADMINISTRATOR, ".schemas": ME},
        {"shared": ANOTHER, ".schemas": ADMINISTRATOR},
        {"shared": COLLEAGUE, ".schemas": COLLEAGUE},
        {"shared": ME, ".schemas": COLLEAGUE, ".git": ME},
    ],
    ids=["mine", "of-an-administrator", "of-the-owner", "in-my-repository"],
)
def test_validate_when_the_catalog_is_of_somebody_who_may_decide_then_uses_it(
    tmp_path: Path, mocker: MockerFixture, owners: dict[str, int]
) -> None:
    checked = validate(tmp_path, mocker, owners, {})

    assert checked["schema_check"] == "invalid"


def test_validate_when_my_file_names_its_schema_then_the_file_of_another_user_is_not_used(
    tmp_path: Path, mocker: MockerFixture
) -> None:
    owners = {"shared": ADMINISTRATOR, ".schemas": ANOTHER}

    checked = validate(tmp_path, mocker, owners, {"$schema": ADDRESS})

    assert checked["schema_check"] == "valid"
    assert "file" not in checked["schema_info"]


def test_catalog_to_edit_when_the_closest_is_of_another_user_then_is_not_that_one(
    tmp_path: Path, mocker: MockerFixture
) -> None:
    validate(tmp_path, mocker, {"shared": ADMINISTRATOR, ".schemas": ANOTHER}, {})

    assert catalog_to_edit(tmp_path / "shared" / "mine") is None


def test_owner_of_when_my_link_leads_to_a_folder_of_the_administrator_then_it_is_mine(
    tmp_path: Path,
) -> None:
    link = tmp_path / ".schemas"
    link.symlink_to("/")

    assert owner_of(link) == os.getuid()
