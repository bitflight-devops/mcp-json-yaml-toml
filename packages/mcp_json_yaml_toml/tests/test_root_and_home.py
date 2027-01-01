"""Tests for where the search for a schema ends: root, a repository, and the home folder."""

from __future__ import annotations

import json
from typing import TYPE_CHECKING, Any

import pytest

from mcp_json_yaml_toml.check import check_files
from mcp_json_yaml_toml.server import data_schema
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
    from pathlib import Path

    from pytest_mock import MockerFixture

    from mcp_json_yaml_toml.schemas import SchemaManager

pytestmark = pytest.mark.integration

NAME = "data/orders/a.json"
ADDRESS = "https://schemas.example.com/order.json"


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
