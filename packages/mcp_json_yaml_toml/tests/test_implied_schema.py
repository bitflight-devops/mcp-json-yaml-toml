"""Tests for what an agent or a person hears about a schema that is only implied."""

from __future__ import annotations

import json
import re
from dataclasses import replace
from pathlib import Path
from typing import TYPE_CHECKING

import httpx
import pytest

from mcp_json_yaml_toml.check import check_files
from mcp_json_yaml_toml.schemas import SCHEMA_STORE_CATALOG_URL, SchemaManager
from mcp_json_yaml_toml.schemas.manager import download_path
from mcp_json_yaml_toml.server import data, data_schema
from mcp_json_yaml_toml.tests.test_change_check import patch
from mcp_json_yaml_toml.tests.test_git_files import associate, catalog, entry
from mcp_json_yaml_toml.tests.test_schema_choice import (
    hook_report,
    install_extension,
    write,
)
from mcp_json_yaml_toml.tools.hook import check_changed_files

if TYPE_CHECKING:
    from pytest_mock import MockerFixture

    from mcp_json_yaml_toml.schemas.models import SearchNotes

pytestmark = pytest.mark.integration

STORE = "https://store.example"
PUBLIC = [
    entry("version.json", f"{STORE}/version.json", "version.json"),
    entry("Web app", f"{STORE}/web.json", "manifest.json"),
    entry("Web app, old name", "http://store.example/web.json#", "manifest.json"),
    entry("Extension", f"{STORE}/extension.json", "manifest.json"),
    entry("Integration", f"{STORE}/ha.json", "**/custom_components/*/manifest.json"),
    entry("linked", f"{STORE}/linked.json", "linked.yaml"),
    entry("gone", f"{STORE}/gone.json", "gone.json"),
    *(entry(f"many {n}", f"{STORE}/{n}.json", "many.json") for n in range(12)),
    entry("many", f"{STORE}/many.json", "**/data/many.json"),
]
PUBLIC[0]["description"] = "The version of a project"
SCHEMA = {"type": "string"}
LINKED = {"properties": {"a": {"$ref": f"{STORE}/gone.json"}, "b": {"type": "string"}}}
BROKEN = "The file is an object, and the schema takes a string."


@pytest.fixture(autouse=True)
def manager(tmp_path: Path, extensions: Path, mocker: MockerFixture) -> SchemaManager:
    """Serve PUBLIC as the public list, and a schema for each entry but one."""

    def answer(request: httpx.Request) -> httpx.Response:
        if request.url.host != "store.example" or request.url.path == "/gone.json":
            raise httpx.ConnectError("no route to the server")
        schema = LINKED if request.url.path == "/linked.json" else SCHEMA
        return httpx.Response(200, content=json.dumps(schema))

    mocker.patch("httpx.HTTPTransport.handle_request", side_effect=answer)
    manager = SchemaManager(cache_dir=tmp_path / "cache")
    write(manager.catalog_path, catalog(*PUBLIC))
    for user in ("check", "tools.data", "tools.schema", "tools.hook"):
        mocker.patch(f"mcp_json_yaml_toml.{user}.schema_manager", manager)
    return manager


@pytest.fixture
def project(tmp_path: Path) -> Path:
    project = tmp_path / "project"
    (project / ".git").mkdir(parents=True)
    return project


def check_output(path: str, capsys: pytest.CaptureFixture[str]) -> str:
    assert check_files([path]) == 0
    return capsys.readouterr().out


def note_about(path: str) -> str:
    """Get what each reader has to be told about ``data/version.json``."""
    return (
        f"The file {path} associated schema version.json is implied by the pattern "
        "version.json. There are 0 other possible schema it matches.\n"
        '"The version of a project", from the public list '
        f"{SCHEMA_STORE_CATALOG_URL}: {STORE}/version.json\n"
        "To list, view, search for, or assign a schema: data_schema "
        f'action="find", file_path="{path}"'
    )


def test_file_when_it_breaks_an_implied_schema_then_each_reader_gets_the_same_note(
    project: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    path = write(project / "data/version.json", "{}")
    note = note_about(path)

    told = hook_report(path)
    validated = data_schema("validate", path)
    printed = check_output(path, capsys)

    assert validated["schema_message"] == f"{BROKEN}\n{note}"
    assert "not_searched" not in validated
    below = note.replace("\n", "\n  ")
    assert told == f"{path}: breaks its implied schema: {BROKEN}\n  {below}"
    assert printed == f"{told}\n1 file: 1 invalid for an implied schema.\n"


def test_file_when_it_fits_an_implied_schema_then_only_validate_has_the_note(
    project: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    path = write(project / "data/version.json", '"1.0"')

    validated = data_schema("validate", path)

    assert validated["schema_check"] == "valid"
    assert validated["schema_message"].endswith(f".\n{note_about(path)}")
    assert hook_report(path) == ""
    assert check_output(path, capsys) == "1 file: 1 valid for an implied schema.\n"


@pytest.mark.parametrize(
    ("name", "extension", "others"),
    [
        ("data/version.json", "", 0),
        ("data/version.json", "**/data/version.json", 1),
        ("custom_components/x/manifest.json", "", 2),
        ("custom_components/x/manifest.json", "manifest.json", 3),
        ("data/many.json", "", 12),
    ],
)
def test_number_of_others_when_find_lists_the_schemas_then_it_is_the_same(
    project: Path,
    extensions: Path,
    capsys: pytest.CaptureFixture[str],
    name: str,
    extension: str,
    others: int,
) -> None:
    if extension:
        install_extension(extensions, "1.0.0", extension)
        write(extensions / "acme.tool-1.0.0/tool.schema.json", json.dumps(SCHEMA))
    path = write(project / name, "{}")

    told = hook_report(path)

    for text in (
        told,
        data_schema("validate", path)["schema_message"],
        check_output(path, capsys),
    ):
        assert f"There are {others} other possible schema it matches." in text
    [call] = re.findall(r'data_schema action="(\w+)", file_path="(.+)"', told)
    found = data_schema(*call)
    [used, *rest] = found["schemas"]
    assert used["used"]
    assert f": {used['url']}\n" in told
    assert len(rest) + found.get("not_listed", 0) == others


def test_note_when_an_extension_implies_the_schema_then_names_the_extension(
    project: Path, extensions: Path
) -> None:
    install_extension(extensions, "1.0.0", "app.json")
    schema = Path(write(extensions / "acme.tool-1.0.0/tool.schema.json", "false"))
    path = write(project / "app.json", "{}")

    _, first, second, _ = hook_report(path).splitlines()

    assert "schema acme.tool is implied by the pattern app.json. There are 0" in first
    assert second == f"  From the editor extension acme.tool: file://{schema}"


def test_note_when_a_list_cannot_be_read_then_the_number_is_a_minimum_and_says_why(
    project: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    address = "https://user:hunter2@team.example/catalog.json?token=hunter2"
    data_schema("add_catalog", name="team", uri=address)
    path = write(project / "data/version.json", "{}")

    told = hook_report(path)
    validated = data_schema("validate", path)
    printed = check_output(path, capsys)

    unread = "https://...@team.example/catalog.json?...: no route to the server"
    for text in (told, validated["schema_message"]):
        assert "There are at least 0 other possible schema it matches." in text
    assert told.endswith(f"so the file can have another schema: {unread}")
    assert validated["not_searched"] == unread
    # No list of this computer counts for the command
    assert "There are 0 other possible schema it matches." in printed
    assert unread not in printed
    assert "hunter2" not in str([told, validated])


def test_report_when_it_is_cut_then_still_says_what_the_schema_is_and_how_to_find_more(
    project: Path, manager: SchemaManager
) -> None:
    long = entry("long", f"{STORE}/{'x' * 200}.json", "data.json")
    write(manager.catalog_path, catalog(long | {"description": "about " * 1000}))
    values = {letter * 300: "x" for letter in "abcdefghijklmnopqrst"}
    integers = {key: {"type": "integer"} for key in values}
    schema = json.dumps({"properties": integers})
    write(download_path(manager.cache_dir, long["url"]), schema)
    for n in range(9):
        data_schema("add_catalog", name=f"{n}", uri=f"https://team{n}.example/c.json")
    path = write(project / "data.json", json.dumps(values))

    told = hook_report(path)

    *faults, first, second, third, fourth = told.splitlines()
    assert faults[-1].endswith("more faults are not listed.")
    assert first.endswith("There are at least 0 other possible schema it matches.")
    assert second.endswith(f": {long['url']}")
    assert third.endswith(f'file_path="{path}"')
    assert fourth.count("https://team") == 3
    assert fourth.endswith("; and 6 more")


def test_report_when_an_edit_changes_several_files_then_each_has_its_own_note(
    project: Path,
) -> None:
    names = ("data/version.json", "custom_components/x/manifest.json")
    paths = [write(project / name, "{}") for name in names]

    result = check_changed_files(str(project), command=patch(*names))
    lines = json.loads(result)["hookSpecificOutput"]["additionalContext"].splitlines()

    assert len(lines) == 8
    for start, path in zip((0, 4), paths, strict=True):
        assert lines[start].startswith(f"{path}: breaks its implied schema: ")
        assert lines[start + 1].startswith(f"  The file {path} associated schema ")
        assert lines[start + 3].endswith(f'file_path="{path}"')


def test_report_when_only_the_note_changes_then_it_is_not_sent_again(
    project: Path,
) -> None:
    path = write(project / "data/version.json", "{}")
    assert "There are 0 other" in hook_report(path)
    data_schema("add_catalog", name="team", uri="https://team.example/c.json")

    write(Path(path), "{ }")

    assert hook_report(path) == ""
    write(Path(path), "[]")
    assert "There are at least 0 other" in hook_report(path)


def test_report_when_another_schema_gives_the_same_errors_then_it_is_told(
    project: Path, manager: SchemaManager
) -> None:
    path = write(project / "data/version.json", "{}")
    first = hook_report(path)
    other = entry("v2", f"{STORE}/v2.json", "version.json")
    write(manager.catalog_path, catalog(other))
    write(Path(path), "{ }")

    second = hook_report(path)

    assert f"{STORE}/version.json" in first
    assert f"{STORE}/v2.json" in second


def test_report_when_much_comes_before_the_errors_then_still_names_the_first_one(
    project: Path, manager: SchemaManager, mocker: MockerFixture
) -> None:
    long = "x" * 2000
    path = write(project / f"{'data/' * 20}linked.yaml", "b: 1\n---\na: 1\n")
    linked = entry("linked", f"{STORE}/linked.json", "linked.yaml")
    write(manager.catalog_path, catalog(linked | {"description": long}))
    for n in range(4):
        data_schema("add_catalog", name=f"{n}", uri=f"https://team.example/{long}/{n}")
    notes: SearchNotes = {
        "catalogs_not_trusted": {f"{n}{long}": long for n in range(4)},
        "unknown_keys": {f"{n}{long}": long for n in range(4)},
    }
    find = manager.find_schemas
    mocker.patch.object(
        manager,
        "find_schemas",
        lambda *args, **options: replace(find(*args, **options), notes=notes),
    )

    report = hook_report(path)

    assert ".a was not fully checked" in report
    assert "Document 0, line 1: .b is 1, and the schema takes a string." in report


def test_note_when_two_lists_differ_only_in_what_is_hidden_then_both_are_named(
    project: Path,
) -> None:
    for name in ("a", "b"):
        uri = f"https://team.example/file?path={name}"
        data_schema("add_catalog", name=name, uri=uri)
    path = write(project / "data/version.json", "{}")

    for text in (hook_report(path), data_schema("validate", path)["not_searched"]):
        assert text.count("https://team.example/file?...: no route") == 2


@pytest.mark.e2e
@pytest.mark.parametrize("name", ["other-name.json", "without-an-ending"])
@pytest.mark.parametrize("path", ["version.json", "data/../version.json"])
def test_file_when_a_link_leads_to_it_then_each_reader_goes_by_the_name_of_the_link(
    project: Path, capsys: pytest.CaptureFixture[str], path: str, name: str
) -> None:
    link = project / path
    (project / "data").mkdir()
    link.symlink_to(write(project / name, "{}"))

    told = hook_report(str(link))
    printed = check_output(str(link), capsys)
    validated = data_schema("validate", str(link))
    shown = data(str(link), data_type="schema")

    for text in (told, printed):
        assert text.startswith(f"{link}: breaks its implied schema: ")
    for text in (told, printed, validated["schema_message"]):
        assert f"The file {link} associated schema version.json is implied" in text
    assert validated["file"] == str(link)
    assert shown["schema_info"].name == "version.json"
    [found] = data_schema("find", str(link))["schemas"]
    assert found["used"]


@pytest.mark.e2e
@pytest.mark.parametrize(
    ("file", "path", "name"),
    [
        (
            "custom_components/x/manifest.json",
            "custom_components/x/data/../manifest.json",
            "Integration",
        ),
        (".schemas/config.json", ".schemas/data/../config.json", "The side file"),
        (".schemas/config.json", "link.json", "The side file"),
    ],
)
def test_report_when_the_path_is_another_one_then_find_still_lists_the_same_schema(
    project: Path, file: str, path: str, name: str
) -> None:
    write(project / file, '{"extends": 3}')
    (project / file).with_name("data").mkdir()
    (project / "link.json").symlink_to(project / file)

    told = hook_report(str(project / path))

    listed = data_schema("find", str(project / path))["schemas"]
    [used] = [schema for schema in listed if schema.get("used")]
    assert used["name"] == name
    assert used["url"] in told


def test_find_when_the_path_is_relative_then_the_folders_above_it_count(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = Path(write(project / "custom_components/x/manifest.json", "{}"))
    monkeypatch.chdir(path.parent)

    listed = data_schema("find", path.name)["schemas"]

    assert [s["name"] for s in listed if s.get("used")] == ["Integration"]


def test_report_when_a_file_of_the_project_becomes_the_schema_then_it_is_told(
    project: Path,
) -> None:
    path = write(project / "data/version.json", "{}")
    hook_report(path)
    own = SCHEMA | {"$id": f"{STORE}/version.json"}
    write(project / ".schemas/catalog.json", catalog())
    file = write(project / ".schemas/own.json", json.dumps(own))
    write(Path(path), "{ }")

    told = hook_report(path)

    assert f": {STORE}/version.json, in {file}\n" in told


def test_report_when_the_schema_has_a_dead_link_and_errors_then_the_note_is_there_once(
    project: Path,
) -> None:
    path = write(project / "linked.yaml", "b: 1\n---\na: 1\n")

    told = hook_report(path)

    assert told.startswith(f"{path}: breaks its implied schema: ")
    assert "Document 0, line 1: .b is 1, and the schema takes a string." in told
    assert "Document 1, line 3: .a was not fully checked: the schema links to" in told
    assert told.count(f"The file {path} associated schema linked is implied by") == 1


def test_file_when_its_implied_schema_cannot_be_used_then_each_reader_gets_the_note(
    project: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    path = write(project / "gone.json", "{}")

    told = hook_report(path)
    texts = (
        told,
        data_schema("validate", path)["schema_message"],
        data(path, data_type="schema")["message"],
        check_output(path, capsys),
    )

    for text in texts:
        assert f"The file {path} associated schema gone is implied by" in text
        assert text.count(f"{STORE}/gone.json") == 1
        assert "could not be used or looked up: no route to the server" in text
        assert 'action="associate"' not in text


def test_file_when_its_schema_is_explicit_then_no_reader_gets_the_note(
    project: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    write(project / "own.json", json.dumps(SCHEMA))
    associate(project, entry("Own", "../own.json", "data/version.json"))
    path = write(project / "data/version.json", "{}")
    url = (project / "own.json").as_uri()

    validated = data_schema("validate", path)

    assert validated["schema_message"] == BROKEN
    assert check_files([path]) == 1
    printed, _ = capsys.readouterr().out.splitlines()
    assert printed == f"{path}: breaks its schema ({url}): {BROKEN}"
    assert hook_report(path) == printed
