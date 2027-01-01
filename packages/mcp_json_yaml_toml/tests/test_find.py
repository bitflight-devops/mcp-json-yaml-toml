"""Tests for the list of schemas that a file could have, and what can follow it."""

from __future__ import annotations

import json
import os
import re
from pathlib import Path
from typing import TYPE_CHECKING, Any

import httpx
import pytest
from fastmcp.exceptions import ToolError
from jsonschema import Draft202012Validator

from mcp_json_yaml_toml.schemas import SCHEMA_STORE_CATALOG_URL, SchemaManager
from mcp_json_yaml_toml.schemas.loading import exact_glob, match_from_top
from mcp_json_yaml_toml.server import data, data_schema
from mcp_json_yaml_toml.tests.test_git_files import associate, catalog, entry
from mcp_json_yaml_toml.tests.test_schema_choice import install_extension, write

if TYPE_CHECKING:
    from collections.abc import Callable

    from pytest_mock import MockerFixture

pytestmark = pytest.mark.integration

STORE = "https://store.example"
PUBLIC = [
    entry("Web app", f"{STORE}/web.json", "manifest.json", "*.webmanifest"),
    entry("Integration", f"{STORE}/ha.json", "**/custom_components/*/manifest.json"),
    entry("Order form", f"{STORE}/form.json", "form.json"),
]
PUBLIC[1]["description"] = "A part of Home Assistant"
MANIFEST = "custom_components/x/manifest.json"


@pytest.fixture(autouse=True)
def manager(tmp_path: Path, extensions: Path, mocker: MockerFixture) -> SchemaManager:
    """Use PUBLIC as the public list, and an empty cache."""
    manager = SchemaManager(cache_dir=tmp_path / "cache")
    write(manager.catalog_path, catalog(*PUBLIC))
    mocker.patch(
        "httpx.HTTPTransport.handle_request", side_effect=httpx.ConnectError("offline")
    )
    mocker.patch("mcp_json_yaml_toml.tools.schema.schema_manager", manager)
    return manager


@pytest.fixture
def project(tmp_path: Path) -> Path:
    """Make a Git repository with a file that two public schemas fit."""
    project = tmp_path / "project"
    (project / ".git").mkdir(parents=True)
    write(project / MANIFEST, "{}")
    return project


def find(place: Path, words: str | None = None) -> dict[str, Any]:
    result: dict[str, Any] = data_schema("find", str(place), schema_name=words)
    return result


def names(found: dict[str, Any]) -> list[str]:
    return [schema["name"] for schema in found["schemas"]]


def schema_info(path: Path) -> dict[str, Any]:
    result: dict[str, Any] = data_schema("validate", str(path))["schema_info"]
    return result


def add_catalog(folder: Path, *entries: dict[str, Any]) -> str:
    path = write(folder / "added.json", catalog(*entries))
    data_schema("add_catalog", name="added", uri=path)
    return path


def test_find_when_several_schemas_fit_a_file_then_lists_all_from_the_used_one_on(
    project: Path,
) -> None:
    [used, other] = find(project / MANIFEST)["schemas"]

    assert used == {
        "name": "Integration",
        "used": True,
        "url": f"{STORE}/ha.json",
        "source": "schemastore",
        "implied": True,
        "named_by": SCHEMA_STORE_CATALOG_URL,
        "pattern": "**/custom_components/*/manifest.json",
        "description": "A part of Home Assistant",
    }
    assert other["name"] == "Web app"
    assert "used" not in other
    assert other["files"] == ["manifest.json", "*.webmanifest"]


def test_find_when_places_of_each_kind_name_a_schema_then_the_nearest_is_first(
    project: Path, extensions: Path
) -> None:
    path = project / MANIFEST
    write(path, f'{{"$schema": "{STORE}/in-file.json"}}')
    associate(project, entry("Own", f"{STORE}/own.json", "**"))
    associate(project.parent, entry("Outside", f"{STORE}/outside.json", "**"))
    add_catalog(project, entry("Added", f"{STORE}/added.json", "manifest.json"))
    install_extension(extensions, "1.0.0", "manifest.json")
    data_schema("associate", str(path), schema_url=f"{STORE}/user.json")

    found = find(path)["schemas"]

    assert [(schema["source"], schema["implied"]) for schema in found] == [
        ("user", False),
        ("content", False),
        ("project", False),
        ("added", False),
        ("schemastore", True),
        ("ide", True),
        ("schemastore", True),
    ]
    assert [schema.get("used", False) for schema in found] == [True] + [False] * 6


def test_find_when_the_file_names_a_known_schema_then_it_is_listed_once_and_described(
    project: Path,
) -> None:
    write(project / MANIFEST, f'{{"$schema": "{STORE}/web.json"}}')

    [used, _] = find(project / MANIFEST)["schemas"]

    assert used["name"] == "Web app"
    assert used["used"]
    assert (used["source"], used["named_by"]) == ("content", str(project / MANIFEST))


def test_find_when_the_file_does_not_exist_then_lists_but_does_not_associate(
    project: Path,
) -> None:
    path = project / "new/manifest.json"

    found = find(path)

    assert names(found) == ["Web app"]
    assert "Once the file exists" in found["next"]["assign_on_this_computer"]
    assert "Once the file exists" in found["next"]["check"]
    with pytest.raises(ToolError, match="File not found"):
        data_schema("associate", str(path), schema_name="Web app")


def test_find_when_schemas_fit_equally_then_none_is_used_and_the_reply_says_why(
    project: Path,
) -> None:
    pair = [entry(name, f"{STORE}/{name}.json", "**/x/*.json") for name in "ab"]
    associate(project, entry("weak", f"{STORE}/weak.json", "**"), *pair)

    found = find(project / MANIFEST)

    assert names(found)[:3] == ["a", "b", "weak"]
    assert not any("used" in schema for schema in found["schemas"])
    assert "first 2 schemas fit the file equally" in found["message"]


def test_find_when_the_projects_catalog_is_broken_then_lists_the_rest_and_says_why(
    project: Path,
) -> None:
    own_catalog = write(project / ".schemas/catalog.json", "{")

    found = find(project / MANIFEST)

    assert names(found) == ["Integration", "Web app"]
    assert not any("used" in schema for schema in found["schemas"])
    address = Path(own_catalog).as_uri()
    assert f"has no schema until {address} can be read" in found["message"]
    assert f"{address}: this file is not a catalog" in found["not_searched"]
    [note] = found["next"]["assign_for_everyone"]["notes"]
    assert "until it is corrected" in note


def test_find_when_the_file_turns_its_schema_off_then_none_is_used(
    project: Path,
) -> None:
    path = project / "manifest.json"
    write(path, '{"$schema": "none"}')

    found = find(path)

    assert names(found) == ["Web app"]
    assert "used" not in found["schemas"][0]
    assert "turns its schema off" in found["message"]
    [_, note] = found["next"]["assign_for_everyone"]["notes"]
    assert "names its schema itself" in note


def test_find_when_an_added_catalog_cannot_be_read_then_says_so(project: Path) -> None:
    added = add_catalog(project)
    Path(added).unlink()

    found = find(project / MANIFEST)

    assert names(found) == ["Integration", "Web app"]
    assert f"{added}: it is missing" in found["not_searched"]


def test_find_when_a_schema_has_many_patterns_then_lists_some(project: Path) -> None:
    patterns = [f"{n}.json" for n in range(9)]
    associate(project, entry("Own", f"{STORE}/own.json", *patterns, "**"))

    [own, *_] = find(project / MANIFEST)["schemas"]

    assert own["pattern"] == "**"
    assert own["files"] == patterns[:5]


def test_search_when_a_file_is_given_then_schemas_that_fit_it_are_first(
    project: Path,
) -> None:
    form = [
        entry(name, f"{STORE}/own-{name}.json", "x.json") for name in ("form", "bill")
    ]
    associate(project, *form, entry("Form of x", f"{STORE}/x.json", "**"))
    add_catalog(project, entry("form", f"{STORE}/added.json", "x.json"))

    found = find(project / MANIFEST, "form")["schemas"]

    assert [(schema["name"], schema["source"]) for schema in found] == [
        ("Form of x", "project"),
        ("form", "project"),
        ("form", "added"),
        ("Order form", "schemastore"),
    ]
    assert found[0]["used"]
    # Nothing links the others to the file
    assert ["implied" in schema for schema in found] == [True, False, False, False]


def test_search_when_the_used_schema_is_found_then_its_own_link_is_named(
    project: Path,
) -> None:
    write(project / MANIFEST, f'{{"$schema": "{STORE}/form.json"}}')

    [form] = find(project / MANIFEST, "order")["schemas"]

    assert (form["name"], form["used"]) == ("Order form", True)
    assert (form["source"], form["named_by"]) == ("content", str(project / MANIFEST))


def test_search_when_the_file_names_an_unknown_schema_then_it_is_no_match(
    project: Path,
) -> None:
    write(project / MANIFEST, f'{{"$schema": "{STORE}/in-file.json"}}')

    assert names(find(project / MANIFEST, "schema file")) == []


def test_search_when_no_file_is_given_then_says_that_projects_were_not_searched(
    project: Path, extensions: Path
) -> None:
    associate(project, entry("Own order", f"{STORE}/own.json", "**"))
    add_catalog(project, entry("Added order", f"{STORE}/added.json", "x.json"))
    install_extension(extensions, "1.0.0", "order.json")

    found = data_schema("find", schema_name="order")

    assert names(found) == ["Added order", "Order form", "acme.tool"]
    assert "The catalogs of a project: pass file_path" in found["not_searched"]
    assert "file_path" in found["next"]["assign"]


def test_find_when_a_folder_is_given_then_lists_the_schemas_of_its_project(
    project: Path,
) -> None:
    associate(project, entry("Own", f"{STORE}/own.json", "somewhere/else.json"))
    add_catalog(project, entry("Added", f"{STORE}/added.json", "x.json"))

    listed = find(project / "custom_components")
    searched = find(project / "custom_components", "own order")

    assert names(listed) == ["Own", "Added"]
    assert names(searched) == ["Own", "Order form"]


def test_find_when_the_public_list_is_missing_then_only_a_search_of_it_says_so(
    project: Path, manager: SchemaManager
) -> None:
    associate(project, entry("Own", f"{STORE}/own.json", "x.json"))
    manager.catalog_path.unlink()

    fitting = find(project / MANIFEST)
    listed = find(project)
    searched = find(project, "own")

    assert SCHEMA_STORE_CATALOG_URL in fitting["not_searched"]
    assert SCHEMA_STORE_CATALOG_URL in searched["not_searched"]
    assert "not_searched" not in listed


def test_find_when_neither_a_file_nor_words_are_given_then_says_what_it_needs() -> None:
    with pytest.raises(ToolError, match=r"needs file_path.* or schema_name"):
        data_schema("find", schema_name=" ")


@pytest.mark.parametrize(
    ("name", "other"),
    [("app.json", "other.json"), ("data/a[1]!(b)/!(x).json", "data/a1!(b)/!(x).json")],
)
@pytest.mark.parametrize("has_catalog", [False, True])
@pytest.mark.e2e
def test_entry_from_the_reply_when_it_is_added_then_it_gives_the_file_its_schema(
    tmp_path: Path, name: str, other: str, *, has_catalog: bool
) -> None:
    project = tmp_path / "project"
    write(project / name, "{}")
    write(project / other, "{}")
    entries = []
    if has_catalog:
        entries.append(entry("Weak", f"{STORE}/weak.json", "**/*.json"))
        associate(tmp_path, *entries)
    else:
        (project / ".git").mkdir()
    step = find(project / name)["next"]["assign_for_everyone"]
    added = step["entry"] | {"name": "Own", "url": f"{STORE}/own.json"}

    write(Path(step["add_to_schemas_in"]), catalog(*entries, added))

    assert ("does not exist yet" in str(step)) != has_catalog
    info = schema_info(project / name)
    assert (info["name"], info["source"]) == ("Own", "project")
    assert info["named_by"] == step["add_to_schemas_in"]
    assert "Own" not in names(find(project / other))


# The parts of https://www.schemastore.org/schema-catalog.json that say what is missing
STANDARD = {
    "required": ["schemas", "version", "$schema"],
    "additionalProperties": False,
    "properties": {
        "$schema": {"const": "https://www.schemastore.org/schema-catalog.json"},
        "version": {"type": "number"},
        "schemas": {
            "items": {
                "required": ["name", "url", "description"],
                "propertyNames": {"enum": ["name", "url", "description", "fileMatch"]},
            }
        },
    },
}


def test_new_catalog_from_the_reply_when_it_is_written_then_it_fits_the_standard(
    project: Path,
) -> None:
    step = find(project / MANIFEST)["next"]["assign_for_everyone"]

    _, _, text = step["notes"][0].partition("Its format is ")
    content = json.loads(text.replace("<entry>", json.dumps(step["entry"])))

    Draft202012Validator(STANDARD).validate(content)


def test_glob_when_a_name_has_marks_then_only_that_name_fits() -> None:
    name = Path("a*b/c?[1]!(d).json")

    glob = exact_glob(name)

    assert match_from_top(name, glob)
    for other in ("axb/c?[1]!(d).json", "a*b/cx[1]!(d).json", "a*b/c?1!(d).json"):
        assert not match_from_top(Path(other), glob)
    assert not match_from_top(Path("a*b/c?[1]x.json"), glob)


@pytest.mark.e2e
@pytest.mark.skipif(os.name == "nt", reason="A backslash separates folders there")
def test_glob_when_a_name_has_a_backslash_then_it_fits() -> None:
    name = Path("a/b\\c.json")

    assert match_from_top(name, exact_glob(name))


@pytest.mark.e2e
@pytest.mark.skipif(os.name == "nt", reason="A backslash separates folders there")
def test_find_when_a_name_has_a_backslash_then_says_what_else_the_entry_fits(
    project: Path,
) -> None:
    step = find(project / "b\\c.json")["next"]["assign_for_everyone"]

    assert step["entry"]["fileMatch"] == ["b?c.json"]
    assert "The ? in its place also fits every other character" in step["notes"][-1]


def test_find_when_there_is_no_repository_and_no_catalog_then_says_where_one_counts(
    tmp_path: Path,
) -> None:
    file = tmp_path / "alone/data/manifest.json"
    write(file, "{}")

    steps = find(file)["next"]

    assert "no folder above this file has a .git" in steps["assign_for_everyone"]
    assert "list" not in steps
    assert "associate" in steps["assign_on_this_computer"]


@pytest.mark.parametrize("words", [None, "nothing has this"])
def test_find_when_no_schema_fits_then_a_step_leads_to_those_of_the_project(
    project: Path, words: str | None
) -> None:
    associate(project, entry("Release", f"{STORE}/release.json", "releases/*.json"))
    found = find(project / "data/new.json", words)

    named = re.search(r"This action with (.*) as file_path", found["next"]["list"])

    assert found["schemas"] == []
    assert named
    assert names(find(Path(named[1]))) == ["Release"]


def test_search_when_many_schemas_match_then_none_is_hidden_by_those_of_others(
    project: Path, manager: SchemaManager
) -> None:
    public = [f"Data {n}" for n in range(12)]
    own = [f"Row {n}" for n in range(12)]
    write(manager.catalog_path, catalog(*(entry(n, f"{STORE}/{n}") for n in public)))
    associate(project, *(entry(n, f"{STORE}/{n}", "data/*.csv") for n in own))

    found = find(project, "data")

    assert names(found) == own[:10] + public[:10]
    assert found["not_listed"] == 4
    assert found["more_names"] == [*own[10:], *public[10:]]


def test_find_when_folders_have_catalogs_then_the_entry_is_for_the_nearest_one(
    project: Path,
) -> None:
    associate(project, entry("Far", f"{STORE}/far.json", "x.json"))
    associate(project / "custom_components", entry("Near", f"{STORE}/n.json", "x.json"))

    step = find(project / MANIFEST)["next"]["assign_for_everyone"]

    nearest = project / "custom_components/.schemas/catalog.json"
    assert step["add_to_schemas_in"] == str(nearest)
    assert step["entry"]["fileMatch"] == ["x/manifest.json"]
    assert "notes" not in step


def by_the_user(project: Path) -> None:
    data_schema("associate", str(project / MANIFEST), schema_url=f"{STORE}/user.json")


def in_the_file(project: Path) -> None:
    write(project / MANIFEST, f'{{"$schema": "{STORE}/in-file.json"}}')


def by_both(project: Path) -> None:
    by_the_user(project)
    write(project / MANIFEST, f'{{"$schema": "{STORE}/user.json"}}')


def in_an_equal_entry(project: Path) -> None:
    associate(project, entry("Equal", f"{STORE}/equal.json", "**/x/*.json"))


@pytest.mark.parametrize(
    ("assign", "source", "words"),
    [
        (by_the_user, "user", ['action="disassociate"']),
        (in_the_file, "content", ["The file names its schema itself"]),
        (by_both, "user", ["The file names its", 'action="disassociate"']),
        (in_an_equal_entry, None, ["as a new one: Equal (**/x/*.json). While two"]),
    ],
)
def test_find_when_an_entry_would_not_count_then_says_what_keeps_it_from_that(
    project: Path, assign: Callable[[Path], None], source: str | None, words: list[str]
) -> None:
    associate(project, entry("Far", f"{STORE}/far.json", "x.json"))
    assign(project)

    step = find(project / MANIFEST)["next"]["assign_for_everyone"]

    for note, text in zip(step["notes"], words, strict=True):
        assert text in note
    own_catalog = Path(step["add_to_schemas_in"])
    entries = json.loads(own_catalog.read_text(encoding="utf-8"))["schemas"]
    write(own_catalog, catalog(*entries, step["entry"] | {"url": f"{STORE}/own.json"}))
    result = data_schema("validate", str(project / MANIFEST))
    assert result.get("schema_info", {}).get("source") == source


def test_find_when_a_schema_is_a_file_then_says_how_a_shared_entry_names_it(
    project: Path,
) -> None:
    write(project / "contracts/own.json", "{}")
    associate(project, entry("Own", "../contracts/own.json", "x.json", "manifest.json"))
    write(project / "manifest.json", "{}")

    step = find(project / "manifest.json")["next"]["assign_for_everyone"]

    assert any("works only on this computer" in note for note in step["notes"])


@pytest.mark.parametrize("url", ["app.schema.json", "./app.schema.json#"])
def test_find_when_the_projects_schema_is_missing_then_no_other_file_takes_its_place(
    project: Path, monkeypatch: pytest.MonkeyPatch, url: str
) -> None:
    path = project / MANIFEST
    other = path.with_name("app.schema.json")
    write(other, '{"required": ["id"]}')
    monkeypatch.setenv("MCP_SCHEMA_CACHE_DIRS", str(other.parent))
    associate(project, entry("App", url, "**"))

    app = find(path)["schemas"][0]
    viewed = data(str(path), data_type="schema", schema_url=app["url"])
    checked = data_schema("validate", str(path))

    assert app["url"] == (project / ".schemas/app.schema.json").as_uri()
    assert app["problem"] == "there is no such file"
    assert not viewed["success"]
    assert checked["schema_check"] == "not checked"
    assert f"({app['url']}, named by {project}" in checked["schema_message"]


def test_associate_when_a_name_is_not_unique_then_refuses_and_lists_the_addresses(
    project: Path,
) -> None:
    associate(project, entry("Web app", f"{STORE}/own.json", "x.json"))

    with pytest.raises(ToolError) as refused:
        data_schema("associate", str(project / MANIFEST), schema_name="Web app")

    assert "2 schemas have the name 'Web app', so none was saved" in str(refused.value)
    assert f"{STORE}/own.json, named by {project}" in str(refused.value)
    assert f"{STORE}/web.json" in str(refused.value)
    assert schema_info(project / MANIFEST)["name"] == "Integration"


def test_associate_when_an_added_catalog_has_a_path_then_its_name_works(
    project: Path,
) -> None:
    schema = write(project / "shared/app.schema.json", '{"required": ["id"]}')
    add_catalog(project, entry("App", schema, "x.json"))

    data_schema("associate", str(project / MANIFEST), schema_name="App")

    checked = data_schema("validate", str(project / MANIFEST))
    assert checked["schema_message"] == "$: 'id' is a required property"


@pytest.mark.parametrize("url", [f"{STORE}/app.json", f"{STORE}/s.json#/$defs/app"])
def test_associate_when_a_web_address_cannot_be_used_then_nothing_is_saved(
    project: Path, url: str
) -> None:
    write(project / ".schemas/app.json", "{")
    associate(project, entry("App", url, "x.json"))

    with pytest.raises(ToolError, match="'App' cannot be used"):
        data_schema("associate", str(project / MANIFEST), schema_name="App")

    assert schema_info(project / MANIFEST)["source"] == "schemastore"


@pytest.mark.parametrize("name", ["Web app", "Second name"])
def test_associate_when_two_names_lead_to_one_schema_then_each_of_them_works(
    project: Path, name: str
) -> None:
    write(project / MANIFEST, f'{{"$schema": "{STORE}/web.json"}}')
    associate(project, entry("Second name", f"{STORE}/web.json", "x.json"))

    saved = data_schema("associate", str(project / MANIFEST), schema_name=name)

    assert saved["schema_url"] == f"{STORE}/web.json"
    assert schema_info(project / MANIFEST)["source"] == "user"


@pytest.mark.parametrize(
    "url", ["../build/app.schema.json", "file:///gone/app.json", "urn:acme:gone"]
)
def test_associate_when_the_file_of_a_named_schema_is_missing_then_nothing_is_saved(
    project: Path, url: str
) -> None:
    associate(project, entry("Built", url, "x.json"))

    with pytest.raises(ToolError, match="'Built' cannot be used"):
        data_schema("associate", str(project / MANIFEST), schema_name="Built")

    assert schema_info(project / MANIFEST)["source"] == "schemastore"


def test_associate_when_an_extension_is_removed_then_its_schema_is_not_saved(
    project: Path, extensions: Path
) -> None:
    install_extension(extensions, "1.0.0", "app.json")
    assert find(project / "app.json")["schemas"]
    (extensions / "acme.tool-1.0.0/tool.schema.json").unlink()

    with pytest.raises(ToolError, match=r"'acme\.tool' cannot be used"):
        data_schema("associate", str(project / MANIFEST), schema_name="acme.tool")

    assert schema_info(project / MANIFEST)["source"] == "schemastore"


@pytest.mark.parametrize(
    ("add", "url"), [(add_catalog, "app.schema.json"), (associate, "urn:acme:app")]
)
def test_associate_when_the_schema_is_in_an_added_folder_then_its_name_works(
    project: Path, monkeypatch: pytest.MonkeyPatch, add: Callable[..., Any], url: str
) -> None:
    schema = project / "shared/app.schema.json"
    write(schema, '{"$id": "urn:acme:app", "required": ["id"]}')
    monkeypatch.setenv("MCP_SCHEMA_CACHE_DIRS", str(schema.parent))
    add(project, entry("App", url, "x.json"))

    data_schema("associate", str(project / MANIFEST), schema_name="App")

    checked = data_schema("validate", str(project / MANIFEST))
    assert checked["schema_info"]["source"] == "user"
    assert checked["schema_message"] == "$: 'id' is a required property"


@pytest.mark.parametrize(
    ("address", "shown"),
    [
        ("https://user:hunter2@c.example/c.json", "https://...@c.example/c.json"),
        ("https://c.example/c.json?token=hunter2", "https://c.example/c.json?..."),
    ],
)
def test_added_catalog_when_its_address_has_a_secret_then_replies_do_not_show_it(
    project: Path, manager: SchemaManager, address: str, shown: str
) -> None:
    added = catalog(entry("Added", f"{STORE}/added.json", "manifest.json"))
    saved = manager.catalog_cache_path(address)
    data_schema("add_catalog", name="added", uri=address)
    write(saved, added)

    found = find(project / MANIFEST)
    checked = data_schema("validate", str(project / MANIFEST))
    saved.unlink()
    missed = find(project / MANIFEST)

    assert found["schemas"][0]["named_by"] == shown
    assert shown in missed["not_searched"]
    assert "hunter2" not in str([found, checked, missed])


def test_added_catalogs_when_only_their_query_differs_then_each_one_counts(
    project: Path, manager: SchemaManager
) -> None:
    copies = []
    for team in ("orders", "billing"):
        address = f"https://c.example/c.json?team={team}"
        data_schema("add_catalog", name=team, uri=address)
        own = catalog(entry(team, f"{STORE}/{team}.json", "x.json"))
        copies.append(Path(write(manager.catalog_cache_path(address), own)))

    both = find(project)
    copies[0].unlink()
    one = find(project)

    assert names(both) == ["orders", "billing"]
    assert names(one) == ["billing"]
    assert one["not_searched"] == "https://c.example/c.json?...: offline"


def test_associate_when_a_name_is_unknown_then_names_what_was_not_searched(
    project: Path,
) -> None:
    write(project / ".schemas/catalog.json", "{")

    with pytest.raises(ToolError) as refused:
        data_schema("associate", str(project / MANIFEST), schema_name="Web")

    assert "No known schema has the name 'Web'" in str(refused.value)
    assert "this file is not a catalog" in str(refused.value)
