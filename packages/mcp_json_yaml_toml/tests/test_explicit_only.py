"""Tests for the files that no public schema counts for, because a side file says so."""

from __future__ import annotations

import json
from typing import TYPE_CHECKING, Any

import httpx
import pytest
from pydantic_core import to_jsonable_python

from mcp_json_yaml_toml.check import check_files
from mcp_json_yaml_toml.server import data_schema
from mcp_json_yaml_toml.tests.search import breaks
from mcp_json_yaml_toml.tests.test_git_files import (
    HOST,
    SIDE_FILE,
    associate,
    by_the_user,
    catalog,
    entry,
    extends,
    hook_report,
    id_is,
    in_an_added_catalog,
    in_the_call,
    in_the_file,
    start_host,
    start_manager,
    validate,
)
from mcp_json_yaml_toml.tests.test_schema_choice import install_extension, write
from mcp_json_yaml_toml.tools.data import data

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path

    from pytest_mock import MockerFixture

    from mcp_json_yaml_toml.schemas import SchemaManager
    from mcp_json_yaml_toml.tests.test_git_files import GitHost

PRODUCT = f"git+{HOST}/product.git"
NAME = "data/version.json"
PUBLIC = "https://json.example/version.json"


@pytest.fixture(autouse=True)
def host(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> GitHost:
    return start_host(tmp_path, monkeypatch)


@pytest.fixture(autouse=True)
def manager(tmp_path: Path, extensions: Path, mocker: MockerFixture) -> SchemaManager:
    """Let the public list have a schema that version.json breaks."""
    manager = start_manager(tmp_path, mocker)
    write(manager.catalog_path, catalog(entry("version.json", PUBLIC, "version.json")))
    mocker.patch(
        "httpx.HTTPTransport.handle_request",
        return_value=httpx.Response(200, json={"required": ["version"]}),
    )
    return manager


@pytest.fixture
def shop(tmp_path: Path) -> Path:
    """Make a repository with a file that only a public schema fits."""
    shop = tmp_path / "shop"
    (shop / ".git").mkdir(parents=True)
    write(shop / NAME, "{}")
    return shop


def explicit_only(*patterns: str, **keys: Any) -> str:
    return json.dumps({"explicitOnly": patterns, **keys})


def reason(side_file: Path | str, pattern: str) -> str:
    return (
        f"explicitOnly in {side_file} has the pattern {pattern}, so no schema from a "
        "public list or an editor extension counts"
    )


def test_explicit_only_when_public_schemas_fit_then_none_counts_and_find_shows_them(
    shop: Path, extensions: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    install_extension(extensions, "1.0.0", "version.json")
    side_file = write(shop / SIDE_FILE, explicit_only("*.toml", "data/**"))
    path = str(shop / NAME)

    checked = validate(shop, NAME)
    shown = to_jsonable_python(data(path, data_type="schema"))
    exit_code = check_files([path])
    found = data_schema("find", path)

    why = reason(side_file, "data/**")
    assert checked["schema_check"] == "not checked"
    assert checked["schema_message"] == shown["message"]
    assert checked["schema_message"] == (
        "No schema is assigned to this file, so its keys and values were not checked. "
        f"{why}.\nTo list, view, search for, or assign a schema: data_schema "
        f'action="find", file_path="{path}"'
    )
    assert not hook_report(shop, NAME)
    assert capsys.readouterr().out == "1 file: 1 without a schema.\n"
    assert exit_code == 0
    assert found["message"] == why
    assert {schema["source"] for schema in found["schemas"]} == {"schemastore", "ide"}
    assert not any("used" in schema for schema in found["schemas"])
    assert "names its schema itself" not in json.dumps(found["next"])


@pytest.mark.parametrize("name", ["version.json", "web/data/version.json"])
def test_explicit_only_when_no_pattern_fits_then_the_public_schema_counts(
    shop: Path, name: str
) -> None:
    write(shop / SIDE_FILE, explicit_only("data/**"))
    write(shop / name, "{}")

    checked = validate(shop, name)

    assert checked["schema_info"]["source"] == "schemastore"
    assert 'does not have "version"' in checked["schema_message"]


def in_the_project(shop: Path, url: str) -> dict[str, Any]:
    associate(shop, entry("Order", url, "data/**"))
    return validate(shop)


@pytest.mark.parametrize(
    "choose",
    [in_the_call, in_the_file, by_the_user, in_the_project, in_an_added_catalog],
)
def test_explicit_only_when_somebody_names_a_schema_then_it_counts(
    shop: Path, choose: Callable[[Path, str], dict[str, Any]]
) -> None:
    schema = shop / "order.json"
    write(schema, id_is("string"))
    write(shop / "data/orders/a.json", '{"id": 7}')
    write(shop / SIDE_FILE, explicit_only("**"))

    checked = choose(shop, schema.as_uri())

    assert checked["schema_message"] == breaks("string")


def test_explicit_only_when_a_shared_catalog_has_an_entry_then_it_counts(
    host: GitHost, shop: Path
) -> None:
    files = {
        ".schemas/catalog.json": catalog(entry("Order", "order.json", "data/**")),
        ".schemas/order.json": id_is("string"),
        SIDE_FILE: explicit_only("**"),
    }
    host.publish("product", files)
    write(shop / SIDE_FILE, explicit_only("**", extends=[PRODUCT]))
    write(shop / NAME, '{"id": 7}')

    assert validate(shop, NAME)["schema_message"] == breaks("string")


def test_explicit_only_when_lists_are_in_several_side_files_then_they_are_joined(
    host: GitHost, shop: Path
) -> None:
    commit = host.publish("product", {SIDE_FILE: explicit_only("shared/**")})
    part = shop / "part"
    further_up = write(shop / SIDE_FILE, explicit_only("part/up/**"))
    own = write(part / SIDE_FILE, explicit_only("own/**", extends=[PRODUCT]))
    expected = {
        "own/version.json": reason(own, "own/**"),
        "shared/version.json": reason(f"{PRODUCT}#{commit}:{SIDE_FILE}", "shared/**"),
        "up/version.json": reason(further_up, "part/up/**"),
    }
    for name in expected:
        write(part / name, "{}")

    for name, why in expected.items():
        found = data_schema("find", str(part / name))
        assert (found.get("message"), name) == (why, name)
        assert why in validate(part, name)["schema_message"]


@pytest.mark.parametrize(
    "extended",
    [
        {"catalog": PRODUCT, "files": ["data/orders/**"]},
        f"{PRODUCT}#main:.schemas/public.json",
    ],
    ids=["files", "another catalog"],
)
def test_explicit_only_when_the_side_file_is_not_for_the_file_then_it_has_no_effect(
    host: GitHost, shop: Path, extended: str | dict[str, Any]
) -> None:
    files = {SIDE_FILE: explicit_only("**"), ".schemas/public.json": catalog()}
    host.publish("product", files)
    write(shop / SIDE_FILE, extends(extended))

    assert validate(shop, NAME)["schema_info"]["source"] == "schemastore"


@pytest.mark.parametrize(
    ("side_file", "problem"),
    [
        (
            {"explicitOnly": "data/**"},
            "$.explicitOnly: 'data/**' is not of type 'array'",
        ),
        (
            {"explicitOnly": ["data/**", 7]},
            "$.explicitOnly[1]: 7 is not of type 'string'",
        ),
        (
            {"explicitOnly": ["data/"]},
            "$.explicitOnly[0]: 'data/' does not match '[^/]$'",
        ),
        (
            {"extends": [{"catalog": PRODUCT, "files": ["data/"]}]},
            "$.extends[0].files[0]: 'data/' does not match '[^/]$'",
        ),
    ],
)
def test_side_file_when_patterns_have_another_form_then_it_is_refused(
    shop: Path, side_file: dict[str, Any], problem: str
) -> None:
    write(shop / SIDE_FILE, json.dumps(side_file))

    of_side_file = validate(shop, SIDE_FILE)
    of_data = validate(shop, NAME)

    assert (of_side_file["schema_check"], of_side_file["schema_message"]) == (
        "invalid",
        problem,
    )
    assert problem in hook_report(shop, SIDE_FILE)
    assert of_data["schema_check"] == "not checked"
    assert problem in of_data["schema_message"]


def test_explicit_only_when_a_list_is_offline_then_only_one_that_counts_is_blamed(
    shop: Path, manager: SchemaManager, mocker: MockerFixture
) -> None:
    manager.catalog_path.unlink()
    mocker.patch(
        "httpx.HTTPTransport.handle_request", side_effect=httpx.ConnectError("offline")
    )
    side_file = write(shop / SIDE_FILE, explicit_only("data/**"))
    write(shop / "version.json", "{}")
    assert "offline" in validate(shop, "version.json")["schema_message"]

    without_it = validate(shop, NAME)["schema_message"]
    edited_without_it = hook_report(shop, NAME)
    data_schema("add_catalog", name="ours", uri=str(shop / "ours.json"))
    with_ours = validate(shop, NAME)["schema_message"]
    edited_with_ours = hook_report(shop, NAME)

    assert without_it.startswith("No schema is assigned to this file")
    assert not edited_without_it
    for text in (with_ours, edited_with_ours):
        assert f"could not be loaded ({shop / 'ours.json'}: it is missing" in text
        assert "offline" not in text
    assert reason(side_file, "data/**") in with_ours
