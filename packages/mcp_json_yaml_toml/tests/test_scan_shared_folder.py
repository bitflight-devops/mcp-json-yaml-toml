"""Tests for a scan of a folder such as /tmp, where other users can add schemas."""

from __future__ import annotations

import json
from pathlib import Path
from typing import TYPE_CHECKING, Any

import httpx
import pytest

from mcp_json_yaml_toml.schemas import SchemaManager
from mcp_json_yaml_toml.server import data_schema

if TYPE_CHECKING:
    from pytest_mock import MockerFixture

pytestmark = pytest.mark.integration

ME, ANOTHER = 1000, 2000
ADDRESS = "https://schemas.example.com/settings.json"


def scan_and_validate(
    tmp_path: Path, mocker: MockerFixture, folder: str, *search_paths: str
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Scan a folder for everyone, and then check a file in another place.

    The file fits the schema that the web has for its address, but not the one on the disk.

    Args:
        folder: The folder with the schema on the disk, from the folder for everyone. What
            is below "mine" belongs to this user, and the rest to another one.
        search_paths: Where the scan starts, from the folder for everyone.

    Returns:
        The reply of the scan, and that of the check.
    """
    shared = tmp_path / "shared"
    schema = shared / folder / "settings.schema.json"
    schema.parent.mkdir(parents=True)
    shared.chmod(0o1777)
    schema.write_text(json.dumps({"$id": ADDRESS, "type": "array"}), "utf-8")
    config = tmp_path / "home" / "settings.json"
    config.parent.mkdir()
    config.write_text(json.dumps({"$schema": ADDRESS}), "utf-8")
    mocker.patch(
        "httpx.HTTPTransport.handle_request",
        side_effect=lambda _: httpx.Response(200, json={"type": "object"}),
    )
    mocker.patch("os.getuid", return_value=ME)
    mocker.patch(
        "mcp_json_yaml_toml.schemas.shared_folders.owner_of",
        side_effect=lambda path: ME if "mine" in path.parts else ANOTHER,
    )
    mocker.patch.object(Path, "home", return_value=config.parent)
    mocker.patch("mcp_json_yaml_toml.tools.schema.schema_manager", SchemaManager())
    starts = [str(shared / path) for path in search_paths]
    scanned = data_schema("scan", search_paths=starts)
    return scanned, data_schema("validate", str(config))


@pytest.mark.parametrize(
    "folder",
    ["schemas", "theirs/schemas", "."],
    ids=["their-schemas", "deeper-in-their-folder", "in-the-shared-folder-itself"],
)
def test_scan_when_another_user_added_a_schema_then_it_does_not_count_and_is_named(
    tmp_path: Path, mocker: MockerFixture, folder: str
) -> None:
    scanned, checked = scan_and_validate(tmp_path, mocker, folder, ".")

    assert checked["schema_check"] == "valid"
    assert scanned["discovered_dirs"] == []
    assert list(scanned["dirs_not_trusted"]) == [str(tmp_path / "shared" / folder)]


@pytest.mark.parametrize(
    ("folder", "search_paths"),
    [
        ("mine/schemas", ["."]),
        ("theirs/schemas", ["theirs"]),
        ("theirs/schemas", [".", "theirs"]),
    ],
    ids=["mine", "theirs-but-named", "theirs-but-named-after-the-shared-folder"],
)
def test_scan_when_the_schema_is_mine_or_its_folder_is_named_then_it_counts(
    tmp_path: Path, mocker: MockerFixture, folder: str, search_paths: list[str]
) -> None:
    scanned, checked = scan_and_validate(tmp_path, mocker, folder, *search_paths)

    assert checked["schema_check"] == "invalid"
    assert scanned["discovered_dirs"] == [str(tmp_path / "shared" / folder)]
    assert "dirs_not_trusted" not in scanned
