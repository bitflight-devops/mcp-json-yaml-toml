"""Runs the examples that say which schema a file has."""

from __future__ import annotations

import json
import os
from operator import itemgetter
from pathlib import Path
from typing import TYPE_CHECKING, Any

import httpx
import pytest

from mcp_json_yaml_toml.check import check_files
from mcp_json_yaml_toml.schemas import SchemaManager
from mcp_json_yaml_toml.schemas.scanning import SCHEMA_STORE_CATALOG_URL
from mcp_json_yaml_toml.server import data_schema
from mcp_json_yaml_toml.tools.hook import check_changed_files

if TYPE_CHECKING:
    from pytest_mock import MockerFixture

# The names and the order of files depend on the operating system
pytestmark = pytest.mark.e2e

EXAMPLES = json.loads(
    Path(__file__).with_name("schema_examples.json").read_text("utf-8")
)["examples"]


def serve(web: dict[str, Any], tmp_path: Path, mocker: MockerFixture) -> None:
    """Let the web have only these schemas, and start with an empty cache."""
    mocker.patch(
        "httpx.HTTPTransport.handle_request",
        side_effect=lambda request: (
            httpx.Response(200, json=web[str(request.url)])
            if str(request.url) in web
            else httpx.Response(404)
        ),
    )
    manager = SchemaManager(cache_dir=tmp_path / "cache")
    for user in ("tools.schema", "tools.hook", "check"):
        mocker.patch(f"mcp_json_yaml_toml.{user}.schema_manager", manager)


def write_repository(tmp_path: Path, files: dict[str, Any]) -> Path:
    repository = tmp_path / "repository"
    (repository / ".git").mkdir(parents=True)
    for name, content in files.items():
        path = repository / name
        path.parent.mkdir(parents=True, exist_ok=True)
        text = content if isinstance(content, str) else json.dumps(content)
        path.write_text(text, "utf-8")
    return repository


@pytest.mark.parametrize("example", EXAMPLES, ids=itemgetter("name"))
def test_validate_when_run_on_an_example_then_uses_the_expected_schema(
    example: dict[str, Any], tmp_path: Path, mocker: MockerFixture
) -> None:
    serve(example.get("web", {}), tmp_path, mocker)
    repository = write_repository(tmp_path, example["files"])

    result = data_schema(
        "validate", str(repository / example["file"]), schema_url=example.get("call")
    )

    expected = example["expected"]
    schema = expected["schema"]
    found = result["schema_info"]
    used = found.get("file") or found["url"]
    places = {schema, str(repository / schema), (repository / schema).as_uri()}
    assert (result["schema_check"], used in places) == (expected["check"], True), used
    assert expected.get("says", "") in result.get("schema_message", "")


ADDRESS = "https://schemas.example.com/settings.json"
CATALOG = {"schemas": [{"name": "Own", "url": ADDRESS, "fileMatch": ["app.json"]}]}
OWN_FILES = {
    ".schemas/catalog.json": CATALOG,
    ".schemas/settings.json": {"$id": ADDRESS, "type": "array"},
    "app.json": {},
    "other.json": {},
}


@pytest.mark.parametrize("names_it", [{}, {"$schema": ADDRESS}], ids=["no", "yes"])
def test_associate_when_a_public_list_has_the_address_too_then_the_projects_file_counts(
    names_it: dict[str, str], tmp_path: Path, mocker: MockerFixture
) -> None:
    public = {"schemas": [{"name": "Own", "url": ADDRESS, "fileMatch": []}]}
    web = {SCHEMA_STORE_CATALOG_URL: public, ADDRESS: {"type": "object"}}
    serve(web, tmp_path, mocker)
    files = OWN_FILES | {"other.json": names_it}
    other = str(write_repository(tmp_path, files) / "other.json")

    data_schema("associate", other, schema_name="Own")

    checked = data_schema("validate", other)
    assert checked["schema_info"]["source"] == ("content" if names_it else "user")
    assert checked["schema_check"] == "invalid"


def test_find_when_the_project_has_the_schema_then_names_its_file(
    tmp_path: Path, mocker: MockerFixture
) -> None:
    serve({}, tmp_path, mocker)
    repository = write_repository(tmp_path, OWN_FILES)

    [found] = data_schema("find", str(repository / "app.json"))["schemas"]

    own_file = str(repository / ".schemas" / "settings.json")
    assert (found["url"], found["file"], found["used"]) == (ADDRESS, own_file, True)


def test_find_when_a_file_beside_the_catalog_is_broken_then_blames_it_only_for_addresses(
    tmp_path: Path, mocker: MockerFixture
) -> None:
    serve({}, tmp_path, mocker)
    entries = [
        {"name": url, "url": url, "fileMatch": ["app.json"]}
        for url in (
            ADDRESS,
            "../contracts/settings.json",
            "git+https://127.0.0.1/team/settings#main:a.json",
        )
    ]
    files = {
        ".schemas/catalog.json": {"schemas": entries},
        ".schemas/settings.json": "{",
        "contracts/settings.json": {},
        "app.json": {},
    }
    repository = write_repository(tmp_path, files)

    found = data_schema("find", str(repository / "app.json"))["schemas"]

    blamed = {row["name"]: "cannot be read" in row.get("problem", "") for row in found}
    assert [url for url in blamed if blamed[url]] == [ADDRESS]
    assert len(blamed) == len(entries)


@pytest.mark.parametrize("folder", [".schemas", "shared"])
def test_validate_when_the_side_file_is_broken_then_it_could_not_be_the_schema(
    tmp_path: Path, mocker: MockerFixture, folder: str
) -> None:
    address = "urn:example:config"
    serve({}, tmp_path, mocker)
    entries = [{"name": "Config", "url": address, "fileMatch": ["app.json"]}]
    files = {
        f"{folder}/catalog.json": {"schemas": entries},
        f"{folder}/config.json": "{",
        f"{folder}/settings.json": {"$id": address, "type": "object"},
        "app.json": {},
    }
    repository = write_repository(tmp_path, files)
    if folder != ".schemas":
        try:
            (repository / ".schemas").symlink_to(repository / folder, True)
        except OSError:
            pytest.skip("this system does not let the user make links")

    result = data_schema("validate", str(repository / "app.json"))

    assert result["schema_check"] == "valid"


def test_check_when_a_file_breaks_a_schema_with_an_address_then_names_the_schemas_file(
    tmp_path: Path, mocker: MockerFixture, capsys: pytest.CaptureFixture[str]
) -> None:
    serve({}, tmp_path, mocker)
    repository = write_repository(tmp_path, OWN_FILES)

    check_files([str(repository / "app.json")])

    own_file = repository / ".schemas" / "settings.json"
    assert f"({ADDRESS}, in {own_file})" in capsys.readouterr().out


def test_validate_when_the_folder_cannot_be_listed_then_no_other_schema_takes_over(
    tmp_path: Path, mocker: MockerFixture
) -> None:
    serve({ADDRESS: {"type": "object"}}, tmp_path, mocker)
    repository = write_repository(tmp_path, OWN_FILES)
    mocker.patch.object(Path, "iterdir", side_effect=PermissionError("not allowed"))

    checked = data_schema("validate", str(repository / "app.json"))

    assert checked["schema_check"] == "not checked"
    assert f"{repository / '.schemas'} cannot be listed" in checked["schema_message"]


def test_validate_when_only_the_catalog_is_broken_then_checks_a_file_that_names_its_schema(
    tmp_path: Path, mocker: MockerFixture
) -> None:
    address = "https://schemas.example.com/catalog.json"
    serve({address: {"type": "array"}}, tmp_path, mocker)
    files = {".schemas/catalog.json": "{", "app.json": {"$schema": address}}
    repository = write_repository(tmp_path, files)

    checked = data_schema("validate", str(repository / "app.json"))

    assert checked["schema_check"] == "invalid"


def test_validate_when_another_file_gets_the_address_then_uses_that_one(
    tmp_path: Path, mocker: MockerFixture
) -> None:
    serve({}, tmp_path, mocker)
    repository = write_repository(tmp_path, OWN_FILES)
    app = str(repository / "app.json")
    before = data_schema("validate", app)["schema_info"]["file"]
    old = {"$id": "https://schemas.example.com/old.json"}
    (repository / ".schemas" / "settings.json").write_text(json.dumps(old), "utf-8")
    new = repository / ".schemas" / "new.json"
    new.write_text(json.dumps({"$id": ADDRESS, "type": "object"}), "utf-8")

    checked = data_schema("validate", app)

    assert Path(before).name == "settings.json"
    assert checked["schema_info"]["file"] == str(new)


@pytest.mark.skipif(
    os.name == "nt",
    reason="Windows does not say when a file changed if its time is old",
)
def test_validate_when_a_schema_changes_but_keeps_its_size_and_time_then_reads_it_again(
    tmp_path: Path, mocker: MockerFixture
) -> None:
    serve({}, tmp_path, mocker)
    repository = write_repository(tmp_path, OWN_FILES)
    app, schema = repository / "app.json", repository / ".schemas" / "settings.json"
    data_schema("validate", str(app))
    time = schema.stat().st_mtime_ns
    schema.write_text(
        schema.read_text("utf-8").replace("settings", "sessions"), "utf-8"
    )
    os.utime(schema, ns=(time, time))

    checked = data_schema("validate", str(app))

    assert checked["schema_check"] == "not checked"


def test_hook_when_a_file_breaks_a_schema_with_an_address_then_names_the_schemas_file(
    tmp_path: Path, mocker: MockerFixture
) -> None:
    serve({}, tmp_path, mocker)
    repository = write_repository(tmp_path, OWN_FILES)

    told = check_changed_files("/", file_path=str(repository / "app.json"))

    schema_file = json.dumps(str(repository / ".schemas" / "settings.json"))
    assert f"{ADDRESS}, in {schema_file[1:-1]}" in told


def test_validate_when_the_catalog_is_a_link_then_looks_beside_the_real_one(
    tmp_path: Path, mocker: MockerFixture
) -> None:
    serve({}, tmp_path, mocker)
    files = {name.replace(".schemas", "shared"): OWN_FILES[name] for name in OWN_FILES}
    repository = write_repository(tmp_path, files)
    (repository / ".schemas").mkdir()
    shared = repository / "shared" / "catalog.json"
    try:
        (repository / ".schemas" / "catalog.json").symlink_to(shared)
    except OSError:
        pytest.skip("this system does not let the user make links")

    checked = data_schema("validate", str(repository / "app.json"))

    assert checked["schema_file"] == str(repository / "shared" / "settings.json")


def test_validate_when_the_schema_is_a_link_to_nowhere_then_no_other_one_takes_over(
    tmp_path: Path, mocker: MockerFixture
) -> None:
    serve({ADDRESS: {"type": "object"}}, tmp_path, mocker)
    files = {".schemas/catalog.json": CATALOG, "app.json": {}}
    repository = write_repository(tmp_path, files)
    try:
        (repository / ".schemas" / "settings.json").symlink_to(repository / "gone")
    except OSError:
        pytest.skip("this system does not let the user make links")

    checked = data_schema("validate", str(repository / "app.json"))

    assert checked["schema_check"] == "not checked"
    assert "settings.json cannot be read" in checked["schema_message"]


def test_validate_when_the_user_has_a_copy_too_then_the_projects_file_counts(
    tmp_path: Path, mocker: MockerFixture, monkeypatch: pytest.MonkeyPatch
) -> None:
    serve({}, tmp_path, mocker)
    repository = write_repository(tmp_path, OWN_FILES)
    copies = tmp_path / "copies"
    copies.mkdir()
    (copies / "settings.json").write_text(
        json.dumps({"$id": ADDRESS, "type": "object"}), "utf-8"
    )
    monkeypatch.setenv("MCP_SCHEMA_CACHE_DIRS", str(copies))

    checked = data_schema("validate", str(repository / "app.json"))

    assert checked["schema_check"] == "invalid"
