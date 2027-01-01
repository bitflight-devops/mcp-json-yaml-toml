"""Tests for schema validation through the ``data_schema`` tool."""

from __future__ import annotations

import json
import os
import sys
import threading
import time
from typing import TYPE_CHECKING, Any

import httpx
import pytest
from fastmcp.exceptions import ToolError
from referencing import Resource
from referencing.jsonschema import DRAFT202012

from mcp_json_yaml_toml.backends.base import YQBinaryNotFoundError
from mcp_json_yaml_toml.check import check_files
from mcp_json_yaml_toml.runtime import schema_manager
from mcp_json_yaml_toml.schemas import SchemaManager
from mcp_json_yaml_toml.schemas.config_file import change_config, load_config
from mcp_json_yaml_toml.schemas.manager import name_problems
from mcp_json_yaml_toml.server import data, data_schema
from mcp_json_yaml_toml.services.get_operations import get_schema
from mcp_json_yaml_toml.services.schema_validation import read_validator

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator
    from pathlib import Path

    from pytest_mock import MockerFixture


@pytest.fixture(autouse=True)
def empty_schema_cache(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Keep the schemas that one test downloads away from the next test."""
    monkeypatch.setattr(schema_manager, "cache_dir", tmp_path / "schema-cache")


def answer_http(
    mocker: MockerFixture, respond: Callable[[str], httpx.Response]
) -> None:
    """Answer every HTTP request with the response for its URL."""
    mocker.patch(
        "httpx.HTTPTransport.handle_request",
        side_effect=lambda request: respond(str(request.url)),
    )


def refuse_connection(url: str) -> httpx.Response:
    raise httpx.ConnectError("offline")


def validate(tmp_path: Path, content: Any, schema: Any) -> dict[str, Any]:
    """Validate content against a schema and return the tool's response."""
    source = tmp_path / "source.json"
    source.write_text(json.dumps(content), encoding="utf-8")
    schema_file = tmp_path / "rules.json"
    schema_file.write_text(json.dumps(schema), encoding="utf-8")
    result: dict[str, Any] = data_schema(
        "validate", str(source), schema_path=str(schema_file)
    )
    return result


@pytest.mark.integration
def test_validate_when_several_values_invalid_then_reports_each_with_path(
    tmp_path: Path,
) -> None:
    """All errors come back at once, with the location of each."""
    result = validate(
        tmp_path,
        {"name": 1, "server": {"port": "x"}},
        {
            "required": ["version"],
            "properties": {
                "name": {"type": "string"},
                "server": {"properties": {"port": {"type": "integer"}}},
            },
        },
    )

    assert result["schema_check"] == "invalid"
    assert "$.name: 1 is not of type 'string'" in result["schema_message"]
    assert "$.server.port: 'x' is not of type 'integer'" in result["schema_message"]
    assert "$: 'version' is a required property" in result["schema_message"]


@pytest.mark.integration
@pytest.mark.parametrize(
    ("name", "content"),
    [("app.yaml", "num: .inf\n"), ("app.toml", "num = inf\n")],
    ids=["yaml", "toml"],
)
def test_validate_when_a_number_is_infinite_then_the_file_parses(
    tmp_path: Path, name: str, content: str
) -> None:
    """YAML and TOML have an infinite number, and yq as JSON has not."""
    source = tmp_path / name
    source.write_text(content, encoding="utf-8")
    schema = tmp_path / "rules.json"
    schema.write_text(json.dumps({"properties": {"num": {"type": "number"}}}), "utf-8")

    result = data_schema("validate", str(source), schema_path=str(schema))

    assert result["parses"] is True
    assert result["schema_check"] == "valid"


@pytest.mark.integration
def test_validate_when_a_long_list_has_errors_then_reports_them_in_its_order(
    tmp_path: Path,
) -> None:
    """Item 2 comes before item 10, so a cut list keeps the first errors of the file."""
    items: list[Any] = ["ok"] * 12
    items[2], items[10] = 2, 10

    result = validate(
        tmp_path, {"v": items}, {"properties": {"v": {"items": {"type": "string"}}}}
    )

    assert result["schema_check"] == "invalid"
    assert result["schema_message"] == (
        "$.v[2]: 2 is not of type 'string'; $.v[10]: 10 is not of type 'string'"
    )


@pytest.mark.integration
@pytest.mark.parametrize(
    ("schema", "message"),
    [
        ({"$ref": "#"}, "references itself"),
        ({"$ref": "#/$defs/missing"}, "Cannot resolve schema reference"),
        ({"type": "nope"}, "Invalid schema"),
        ([], "is not a schema"),
        ({"message": "Not Found"}, "is not a schema"),
    ],
    ids=["endless-reference", "missing-reference", "bad-type", "list", "other-json"],
)
def test_validate_when_schema_is_unusable_then_reports_why(
    tmp_path: Path, schema: Any, message: str
) -> None:
    result = validate(tmp_path, {"a": 1}, schema)

    assert result["schema_check"] == "not checked"
    assert message in result["schema_message"]


@pytest.mark.integration
def test_validate_when_schema_is_false_then_nothing_is_valid(tmp_path: Path) -> None:
    assert validate(tmp_path, {"a": 1}, False)["schema_check"] == "invalid"


@pytest.mark.integration
@pytest.mark.parametrize(("value", "is_valid"), [(5, False), (6, True)])
def test_validate_when_schema_is_draft_4_then_uses_its_rules(
    tmp_path: Path, value: int, is_valid: bool
) -> None:
    """In Draft 4, exclusiveMinimum is a flag that modifies minimum."""
    result = validate(
        tmp_path,
        {"n": value},
        {
            "$schema": "http://json-schema.org/draft-04/schema#",
            "properties": {"n": {"minimum": 5, "exclusiveMinimum": True}},
        },
    )

    assert (result["schema_check"] == "valid") is is_valid


@pytest.mark.integration
def test_schema_cache_when_urls_share_filename_then_keeps_them_apart(
    tmp_path: Path, mocker: MockerFixture
) -> None:
    """Two projects' schema.json files must not replace each other."""

    def respond(url: str) -> httpx.Response:
        return httpx.Response(200, json={"title": url})

    answer_http(mocker, respond)
    mocker.patch(
        "mcp_json_yaml_toml.schemas.manager.get_ide_schema_locations", return_value=[]
    )
    manager = SchemaManager(cache_dir=tmp_path / "cache")
    titles = []
    for host in ("one", "two"):
        config = tmp_path / f"{host}.json"
        config.write_text(
            json.dumps({"$schema": f"https://{host}.example/schema.json"}), "utf-8"
        )
        schema = get_schema(config, manager).schema_
        assert schema is not None
        titles.append(schema["title"])

    assert titles == [
        "https://one.example/schema.json",
        "https://two.example/schema.json",
    ]


@pytest.mark.integration
def test_schema_manager_when_cache_is_not_writable_then_still_returns_schema(
    tmp_path: Path, mocker: MockerFixture
) -> None:
    """An unusable cache directory costs a refetch, not the schema."""
    blocker = tmp_path / "file"
    blocker.write_text("", encoding="utf-8")
    config = tmp_path / "config.json"
    config.write_text('{"$schema": "https://one.example/rules.json"}', encoding="utf-8")
    answer_http(mocker, lambda _url: httpx.Response(200, json={"title": "ok"}))
    mocker.patch(
        "mcp_json_yaml_toml.schemas.manager.get_ide_schema_locations", return_value=[]
    )

    manager = SchemaManager(cache_dir=blocker / "cache")
    schema_path = manager.get_schema_path(manager.find_schemas(config).schemas[0])

    assert get_schema(config, manager).schema_ == {"title": "ok"}
    assert json.loads(schema_path.read_text(encoding="utf-8")) == {"title": "ok"}


@pytest.mark.integration
def test_schema_manager_when_url_has_long_filename_then_caches_schema(
    tmp_path: Path, mocker: MockerFixture
) -> None:
    """A filename that is only just allowed still leaves room for the URL's hash."""
    config = tmp_path / "config.json"
    config.write_text(
        json.dumps({"$schema": f"https://one.example/{'a' * 240}.json"}),
        encoding="utf-8",
    )
    answer_http(mocker, lambda _url: httpx.Response(200, json={"title": "ok"}))
    mocker.patch(
        "mcp_json_yaml_toml.schemas.manager.get_ide_schema_locations", return_value=[]
    )

    manager = SchemaManager(tmp_path / "cache")

    schema_path = manager.get_schema_path(manager.find_schemas(config).schemas[0])

    assert schema_path.parent == tmp_path / "cache"


@pytest.mark.integration
def test_ide_index_when_extension_installed_later_then_finds_its_schema(
    tmp_path: Path, extensions: Path
) -> None:
    """The saved index is rebuilt after an extension is installed."""
    config = tmp_path / "tool.config.json"
    before = SchemaManager(cache_dir=tmp_path / "cache").ide_provider
    assert list(before.schemas()) == []

    extension = extensions / "acme.tool-1.0.0"
    extension.mkdir()
    (extension / "tool.schema.json").write_text("{}", encoding="utf-8")
    (extension / "package.json").write_text(
        json.dumps({
            "publisher": "acme",
            "name": "tool",
            "contributes": {
                "jsonValidation": [
                    {"fileMatch": config.name, "url": "./tool.schema.json"}
                ]
            },
        }),
        encoding="utf-8",
    )
    after = SchemaManager(cache_dir=tmp_path / "cache").ide_provider

    [(found, patterns)] = after.schemas()
    assert found.name == "acme.tool"
    assert patterns == [config.name]


@pytest.fixture
def schemas_unavailable(mocker: MockerFixture) -> None:
    answer_http(mocker, refuse_connection)
    mocker.patch(
        "mcp_json_yaml_toml.schemas.manager.get_ide_schema_locations", return_value=[]
    )


@pytest.mark.integration
@pytest.mark.usefixtures("schemas_unavailable")
def test_validate_when_schema_is_unavailable_then_names_the_schema(
    tmp_path: Path,
) -> None:
    """A schema that cannot be loaded is not reported as no schema."""
    source = tmp_path / "app.json"
    source.write_text(
        '{"$schema": "https://unavailable.example/a.json"}', encoding="utf-8"
    )

    result = data_schema("validate", str(source))

    assert result["schema_check"] == "not checked"
    assert "https://unavailable.example/a.json" in result["schema_message"]


@pytest.mark.integration
@pytest.mark.parametrize("body", [b"<html>login</html>", b"", b"\xff\xfe"])
def test_validate_when_schema_server_answers_without_json_then_says_so(
    tmp_path: Path, mocker: MockerFixture, body: bytes
) -> None:
    """A login page in place of the schema and the catalog is not taken for them."""
    answer_http(mocker, lambda _url: httpx.Response(200, content=body))
    mocker.patch(
        "mcp_json_yaml_toml.schemas.manager.get_ide_schema_locations", return_value=[]
    )
    with_schema = tmp_path / "app.json"
    with_schema.write_text('{"$schema": "https://portal.example/a.json", "port": 1}')
    plain = tmp_path / "plain.json"
    plain.write_text('{"port": 1}')

    result = data_schema("validate", str(with_schema))

    assert result["schema_check"] == "not checked"
    assert "https://portal.example/a.json" in result["schema_message"]
    assert "schema_info" not in data_schema("validate", str(plain))


def write_catalog(directory: Path, *, name: str, file_match: str) -> Path:
    """Write a catalog with one schema, which requires a ``port``."""
    schema = directory / f"{name}.schema.json"
    schema.write_text('{"required": ["port"]}', encoding="utf-8")
    catalog = directory / f"{name}.catalog.json"
    catalog.write_text(
        json.dumps({
            "version": 1,
            "schemas": [
                {
                    "name": name,
                    "description": "",
                    "url": f"file://{schema}",
                    "fileMatch": [file_match],
                }
            ],
        }),
        encoding="utf-8",
    )
    return catalog


@pytest.mark.integration
@pytest.mark.usefixtures("schemas_unavailable")
def test_custom_catalog_when_file_matches_then_its_schema_applies(
    tmp_path: Path,
) -> None:
    config = tmp_path / "acme.yaml"
    config.write_text("host: a\n", encoding="utf-8")
    manager = SchemaManager(cache_dir=tmp_path / "cache")
    assert get_schema(config, manager).schema_ is None

    manager.add_custom_catalog(
        "acme", str(write_catalog(tmp_path, name="acme", file_match="acme.yaml"))
    )

    assert get_schema(config, manager).schema_ == {"required": ["port"]}
    restarted = SchemaManager(cache_dir=tmp_path / "cache")
    assert get_schema(config, restarted).schema_ == {"required": ["port"]}


@pytest.mark.integration
@pytest.mark.usefixtures("schemas_unavailable")
@pytest.mark.parametrize(
    ("pattern", "file", "applies"),
    [
        ("appsettings.*.json", "app/appsettings.dev.json", True),
        ("appsettings.*.json", "app/old.appsettings.dev.json", False),
        ("evcc*.yaml", "evcc/app.yaml", False),
        (".config/tool-*.yaml", "app/.config/tool-a.yaml", True),
        (".config/tool-*.yaml", ".config/tool-a.yaml", True),
        (".config/tool-*.yaml", "app/tool-a.yaml", False),
        ("*.tool.yaml", "app/a.tool.yaml", True),
        ("**/tool/*.yaml", "app/tool/a.yaml", True),
        ("**/tool/*.yaml", "tool/a.yaml", True),
        ("**/tool/*.yaml", "tool/app/a.yaml", False),
        ("tool/**/*.yaml", "tool/a.yaml", True),
        ("tool/**/*.yaml", "app/tool/b/c/a.yaml", True),
        ("tool/**/*.yaml", "app/a.yaml", False),
        ("**/tool/**/*.yaml", "app/tool/a.yaml", True),
        ("/tool/*.yaml", "app/tool/a.yaml", True),
        ("**/forms/!(config).yml", "app/forms/bug.yml", True),
        ("**/forms/!(config).yml", "app/forms/config.yml", False),
        ("**/!(old|new)/a.json", "app/a.json", True),
        ("**/!(old|new)/a.json", "new/a.json", False),
        ("", "a.json", False),
        ("**/", "app/a.json", False),
        ("**/**/", "app/a.json", False),
        ("*/", "app/a.json", False),
    ],
)
def test_catalog_pattern_when_it_has_a_wildcard_then_matches_in_any_folder(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    pattern: str,
    file: str,
    applies: bool,
) -> None:
    manager = SchemaManager(cache_dir=tmp_path / "cache")
    manager.add_custom_catalog(
        "acme", str(write_catalog(tmp_path, name="acme", file_match=pattern))
    )

    config = tmp_path / file
    in_folder = manager.find_schemas(config).schemas
    monkeypatch.chdir(tmp_path)
    relative = manager.find_schemas(config.relative_to(tmp_path)).schemas

    assert bool(in_folder) is applies
    assert bool(relative) is applies


@pytest.mark.integration
def test_custom_catalog_when_given_as_url_then_is_downloaded_once(
    tmp_path: Path, mocker: MockerFixture
) -> None:
    catalog = write_catalog(tmp_path, name="acme", file_match="acme.yaml")
    requested: list[str] = []

    def respond(url: str) -> httpx.Response:
        requested.append(url)
        if url != "https://acme.example/catalog.json":
            raise httpx.ConnectError("offline")
        return httpx.Response(200, content=catalog.read_bytes())

    answer_http(mocker, respond)
    manager = SchemaManager(cache_dir=tmp_path / "cache")
    manager.add_custom_catalog("acme", "https://acme.example/catalog.json")

    for _ in range(2):
        [info] = manager.find_schemas(tmp_path / "acme.yaml").schemas
        assert info.name == "acme"
    assert requested == ["https://acme.example/catalog.json"]


@pytest.mark.integration
@pytest.mark.usefixtures("schemas_unavailable")
def test_custom_catalog_when_unreadable_then_other_catalogs_still_apply(
    tmp_path: Path,
) -> None:
    broken = tmp_path / "broken.json"
    broken.write_text("{", encoding="utf-8")
    manager = SchemaManager(cache_dir=tmp_path / "cache")
    manager.add_custom_catalog("broken", str(broken))
    manager.add_custom_catalog("missing", str(tmp_path / "missing.json"))
    manager.add_custom_catalog(
        "acme", str(write_catalog(tmp_path, name="acme", file_match="acme.yaml"))
    )

    [info] = manager.find_schemas(tmp_path / "acme.yaml").schemas

    assert info.name == "acme"


@pytest.mark.integration
@pytest.mark.usefixtures("schemas_unavailable")
def test_associate_when_schema_is_in_custom_catalog_then_finds_it_by_name(
    tmp_path: Path, mocker: MockerFixture
) -> None:
    manager = SchemaManager(cache_dir=tmp_path / "cache")
    mocker.patch("mcp_json_yaml_toml.tools.schema.schema_manager", manager)
    catalog = write_catalog(tmp_path, name="acme", file_match="other.yaml")
    config = tmp_path / "app.yaml"
    config.write_text("host: a\n", encoding="utf-8")

    data_schema("add_catalog", name="mine", uri=str(catalog))
    data_schema("associate", file_path=str(config), schema_name="acme")

    assert data_schema("validate", file_path=str(config))["schema_check"] == "invalid"


def add_catalog_of(tmp_path: Path, mocker: MockerFixture, names: list[str]) -> None:
    """Make a catalog with these schema names available."""
    manager = SchemaManager(cache_dir=tmp_path / "cache")
    mocker.patch("mcp_json_yaml_toml.tools.schema.schema_manager", manager)
    catalog = tmp_path / "names.json"
    schemas = [
        {"name": name, "url": f"https://a.example/{n}"} for n, name in enumerate(names)
    ]
    catalog.write_text(json.dumps({"schemas": schemas}), encoding="utf-8")
    data_schema("add_catalog", name="mine", uri=str(catalog))


@pytest.mark.integration
def test_find_when_several_match_then_the_one_with_most_words_is_first(
    tmp_path: Path, mocker: MockerFixture
) -> None:
    answer_http(mocker, lambda _: httpx.Response(200, json={"schemas": []}))
    add_catalog_of(tmp_path, mocker, ["Workflow", "Other", "GitHub Workflow"])

    response = data_schema("find", schema_name="github actions workflow")

    assert [(schema["name"], schema["url"]) for schema in response["schemas"]] == [
        ("GitHub Workflow", "https://a.example/2"),
        ("Workflow", "https://a.example/0"),
    ]
    only_projects = "The catalogs of a project: pass file_path to search them too"
    assert response["not_searched"] == only_projects


@pytest.mark.integration
def test_find_when_many_match_then_lists_only_some(
    tmp_path: Path, mocker: MockerFixture
) -> None:
    answer_http(mocker, lambda _: httpx.Response(200, json={"schemas": []}))
    add_catalog_of(tmp_path, mocker, [f"tool {n}" for n in range(500)])

    response = data_schema("find", schema_name="tool")

    assert len(response["schemas"]) == 10
    assert response["not_listed"] == 490


@pytest.mark.integration
@pytest.mark.parametrize(
    ("text", "names"),
    [
        ("github ci", ["GitHub Workflow", "CI"]),
        ("argocd", ["Argo CD"]),
        ('"Argo CD"', ["Argo CD"]),
        ("actions", []),
        ("argo cd 2.1", ["Argo CD"]),
    ],
)
def test_find_when_words_are_written_differently_then_finds_the_tool(
    tmp_path: Path, mocker: MockerFixture, text: str, names: list[str]
) -> None:
    answer_http(mocker, lambda _: httpx.Response(200, json={"schemas": []}))
    add_catalog_of(
        tmp_path,
        mocker,
        ["CI", "ProActions", "GitHub Workflow", "Argo CD", "sarif-2.1.0"],
    )

    response = data_schema("find", schema_name=text)

    assert [schema["name"] for schema in response["schemas"]] == names


@pytest.mark.integration
@pytest.mark.usefixtures("schemas_unavailable")
def test_find_when_a_catalog_cannot_be_loaded_then_names_it(
    tmp_path: Path, mocker: MockerFixture
) -> None:
    add_catalog_of(tmp_path, mocker, ["acme"])

    response = data_schema("find", schema_name="acme")

    assert [schema["name"] for schema in response["schemas"]] == ["acme"]
    assert "schemastore.org" in response["not_searched"]


@pytest.mark.integration
def test_validate_when_no_schema_matches_then_says_how_to_find_one(
    tmp_path: Path, mocker: MockerFixture
) -> None:
    answer_http(mocker, lambda _: httpx.Response(200, json={"schemas": []}))
    add_catalog_of(tmp_path, mocker, ["acme"])
    config = tmp_path / "app.yaml"
    config.write_text("port: 80\n", encoding="utf-8")

    message = data_schema("validate", str(config))["schema_message"]

    assert "not checked" in message
    assert 'action="find"' in message


@pytest.mark.integration
@pytest.mark.usefixtures("schemas_unavailable")
@pytest.mark.parametrize(
    "uri", ["missing.json", "https://unavailable.example/catalog.json"]
)
def test_add_catalog_when_it_cannot_be_loaded_then_says_so(
    tmp_path: Path, mocker: MockerFixture, uri: str
) -> None:
    manager = SchemaManager(cache_dir=tmp_path / "cache")
    mocker.patch("mcp_json_yaml_toml.tools.schema.schema_manager", manager)

    response = data_schema("add_catalog", name="mine", uri=uri)

    assert "could not be loaded" in response["message"]


@pytest.mark.integration
@pytest.mark.usefixtures("schemas_unavailable")
@pytest.mark.parametrize(
    ("address", "shown"),
    [
        ("https://user:hunter2@c.example/c.json", "https://...@c.example/c.json"),
        ("https://hunter2@c.example/c.json", "https://...@c.example/c.json"),
        ("HTTPS://user:hunter2@c.example/c.json", "https://...@c.example/c.json"),
        ("ftp://user:hunter2@c.example/c.json", "ftp://...@c.example/c.json"),
        ("https://c.example/c.json?token=hunter2", "https://c.example/c.json?..."),
        ("https://c.example/c.json?t=a@hunter2", "https://c.example/c.json?..."),
        ("https://c.example/c.json?t=a#hunter2", "https://c.example/c.json?...#..."),
        (
            "https://c.example:8443/c.json?t=hunter2",
            "https://c.example:8443/c.json?...",
        ),
        # A login with an unescaped "/"
        ("https://user:hunter2/?@c.example/c.json", "https://..."),
        ("https://hunter2/a@c.example/c.json", "https://..."),
        ("https://user.name:123/hunter2@c.example/c.json", "https://..."),
        # An unescaped "@" too
        ("https://user:a@hunter2.b/c@c.example/c.json", "https://..."),
        ("https://user:a@hunter2.b?c@c.example/c.json", "https://..."),
        ("https://c.example/@scope/a@1/c.json", "https://c.example/@scope/a@1/c.json"),
    ],
)
def test_catalog_when_its_address_has_a_secret_then_no_reply_or_output_shows_it(
    tmp_path: Path,
    mocker: MockerFixture,
    capsys: pytest.CaptureFixture[str],
    address: str,
    shown: str,
) -> None:
    manager = SchemaManager(cache_dir=tmp_path / "cache")
    mocker.patch("mcp_json_yaml_toml.tools.schema.schema_manager", manager)
    mocker.patch("mcp_json_yaml_toml.check.schema_manager", manager)
    path = tmp_path / "a.json"
    path.write_text("{}", encoding="utf-8")

    added = data_schema("add_catalog", name="team", uri=address)["uri"]
    checked = data_schema("validate", str(path))["schema_message"]
    searched = data_schema("find", schema_name="x")["not_searched"]
    listed = str(data_schema("list")["config"])
    check_files([str(path)])

    for text in (added, checked, searched, listed, capsys.readouterr().out):
        assert shown in text
        assert "hunter2" not in text


@pytest.mark.integration
def test_list_when_a_saved_address_has_one_slash_then_still_hides_the_login(
    tmp_path: Path, mocker: MockerFixture
) -> None:
    manager = SchemaManager(cache_dir=tmp_path / "cache")
    mocker.patch("mcp_json_yaml_toml.tools.schema.schema_manager", manager)
    with change_config(manager.config_path) as config:
        address = "https:/user:hunter2@c.example/c.json?next=https://d.example"
        config.custom_catalogs["team"] = address

    shown = data_schema("list")["config"].custom_catalogs["team"]

    assert shown == "https://..."


@pytest.mark.integration
def test_catalog_when_one_loads_then_still_says_that_a_similar_one_did_not(
    tmp_path: Path, mocker: MockerFixture
) -> None:
    def respond(url: str) -> httpx.Response:
        if url.endswith("path=b.json"):
            return httpx.Response(200, json={"schemas": []})
        raise httpx.ConnectError("offline")

    answer_http(mocker, respond)
    manager = SchemaManager(cache_dir=tmp_path / "cache")
    for name in ("a", "b"):
        manager.add_custom_catalog(name, f"https://git.example/raw?path={name}.json")

    for uri in ("a", "b"):
        manager.load_catalog(f"https://git.example/raw?path={uri}.json")

    missing = name_problems(manager.catalog_problems)
    assert missing == ["https://git.example/raw?...: offline"]


@pytest.mark.integration
def test_add_catalog_when_the_address_is_the_one_that_list_shows_then_keeps_the_login(
    tmp_path: Path, mocker: MockerFixture
) -> None:
    asked = []

    def respond(url: str) -> httpx.Response:
        asked.append(url)
        return httpx.Response(200, json={"schemas": []})

    answer_http(mocker, respond)
    manager = SchemaManager(cache_dir=tmp_path / "cache")
    mocker.patch("mcp_json_yaml_toml.tools.schema.schema_manager", manager)
    address = "https://c.example/c.json?token=hunter2"
    data_schema("add_catalog", name="team", uri=address)

    shown = data_schema("list")["config"].custom_catalogs["team"]
    data_schema("add_catalog", name="team", uri=shown)

    assert asked == [address, address]


@pytest.mark.integration
@pytest.mark.usefixtures("schemas_unavailable")
@pytest.mark.parametrize(
    ("uri", "problem"),
    [
        ("https://c.example/c.json?...", "stands for an address"),
        ("https://c.example/c.json?...&path=b.json", "stands for an address"),
        ("https://c.example/c.json?token=...", "stands for an address"),
        ("https://c.example/c.json?... ", "stands for an address"),
        ("https://user:...@c.example/c.json", "stands for an address"),
        ("https://...", "stands for an address"),
        ("https://new:hunter2@c.example/c.json?...", "stands for an address"),
        ("https:/new:hunter2@c.example/c.json?next=https://d.example", "https://"),
        ("https:/new:hunter2@c.example/c.json", "starts with https://"),
    ],
)
def test_add_catalog_when_the_address_cannot_be_one_then_keeps_the_saved_one(
    tmp_path: Path, mocker: MockerFixture, uri: str, problem: str
) -> None:
    saved = "https://new:hunter2@c.example/c.json"
    manager = SchemaManager(cache_dir=tmp_path / "cache")
    mocker.patch("mcp_json_yaml_toml.tools.schema.schema_manager", manager)
    manager.add_custom_catalog("team", saved)

    with pytest.raises(ToolError, match=problem) as error:
        data_schema("add_catalog", name="team", uri=uri)

    assert "hunter2" not in str(error.value)
    assert load_config(manager.config_path).custom_catalogs == {"team": saved}


@pytest.mark.integration
@pytest.mark.usefixtures("schemas_unavailable")
def test_add_catalog_when_a_path_looks_like_a_shown_address_then_loads_the_file(
    tmp_path: Path,
) -> None:
    catalog = write_catalog(tmp_path, name="acme", file_match="acme.yaml")
    named = catalog.rename(tmp_path / "catalog.json#...")
    manager = SchemaManager(cache_dir=tmp_path / "cache")

    saved = manager.add_custom_catalog("acme", str(named))

    assert manager.load_catalog(saved) is not None


@pytest.mark.integration
def test_add_catalog_when_only_the_scheme_was_corrected_then_saves_the_new_address(
    tmp_path: Path, mocker: MockerFixture
) -> None:
    answer_http(mocker, lambda _: httpx.Response(200, json={"schemas": []}))
    manager = SchemaManager(cache_dir=tmp_path / "cache")
    manager.add_custom_catalog("team", "HTTPS://c.example/c.json")

    saved = manager.add_custom_catalog("team", "https://c.example/c.json")

    assert manager.load_catalog(saved) is not None


@pytest.mark.integration
@pytest.mark.usefixtures("schemas_unavailable")
def test_custom_catalog_when_path_is_relative_then_works_from_another_folder(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    catalog = write_catalog(tmp_path, name="acme", file_match="acme.yaml")
    manager = SchemaManager(cache_dir=tmp_path / "cache")
    monkeypatch.chdir(tmp_path)
    manager.add_custom_catalog("acme", catalog.name)
    (tmp_path / "elsewhere").mkdir()
    monkeypatch.chdir(tmp_path / "elsewhere")

    [info] = manager.find_schemas(tmp_path / "acme.yaml").schemas

    assert info.name == "acme"


@pytest.mark.integration
@pytest.mark.usefixtures("schemas_unavailable")
@pytest.mark.parametrize("folder", ["my schemas", "100%25 mine"])
def test_custom_catalog_when_file_urls_are_escaped_then_finds_the_files(
    tmp_path: Path, folder: str
) -> None:
    directory = tmp_path / folder
    directory.mkdir()
    schema = directory / "rules.json"
    schema.write_text('{"required": ["port"]}', encoding="utf-8")
    catalog = directory / "catalog.json"
    entry = {"name": "acme", "url": schema.as_uri(), "fileMatch": ["acme.yaml"]}
    catalog.write_text(json.dumps({"schemas": [entry]}), encoding="utf-8")
    config = tmp_path / "acme.yaml"
    config.write_text("host: a\n", encoding="utf-8")
    manager = SchemaManager(cache_dir=tmp_path / "cache")

    manager.add_custom_catalog("acme", catalog.as_uri())

    assert get_schema(config, manager).schema_ == {"required": ["port"]}
    assert manager.get_schema_path(manager.find_schemas(config).schemas[0]) == schema


@pytest.mark.integration
@pytest.mark.usefixtures("schemas_unavailable")
@pytest.mark.parametrize(
    "uri",
    [
        "https://[acme.example/catalog.json",
        "http://[your-host]/catalog.json",
        f"file:///{'a' * 300}.json",
    ],
)
def test_custom_catalog_when_uri_is_bad_then_other_files_still_work(
    tmp_path: Path, mocker: MockerFixture, uri: str
) -> None:
    manager = SchemaManager(cache_dir=tmp_path / "cache")
    mocker.patch("mcp_json_yaml_toml.tools.schema.schema_manager", manager)
    config = tmp_path / "app.yaml"
    config.write_text("host: a\n", encoding="utf-8")

    response = data_schema("add_catalog", name="mine", uri=uri)
    result = data_schema("validate", str(config))

    assert "could not be loaded" in response["message"]
    assert result["parses"]


@pytest.mark.integration
@pytest.mark.usefixtures("schemas_unavailable")
def test_validate_when_associated_url_is_bad_then_says_so(
    tmp_path: Path, mocker: MockerFixture
) -> None:
    manager = SchemaManager(cache_dir=tmp_path / "cache")
    mocker.patch("mcp_json_yaml_toml.tools.schema.schema_manager", manager)
    config = tmp_path / "app.yaml"
    config.write_text("host: a\n", encoding="utf-8")
    manager.add_file_association(config, "https://[acme.example/schema.json")

    response = data_schema("validate", str(config))

    assert response["parses"]
    assert "https://[acme.example/schema.json" in response["schema_message"]


def check_with_schema(
    tmp_path: Path, mocker: MockerFixture, schema_url: str, content: str
) -> Any:
    """Validate a file that is associated with a schema."""
    manager = SchemaManager(cache_dir=tmp_path / "cache")
    mocker.patch("mcp_json_yaml_toml.tools.schema.schema_manager", manager)
    config = tmp_path / "app.yaml"
    config.write_text(content, encoding="utf-8")
    manager.add_file_association(config, schema_url)
    return data_schema("validate", str(config))


@pytest.mark.integration
@pytest.mark.parametrize(
    ("name", "schema", "reason"),
    [
        ("a.json", '{"properties": {"port": {"pattern": "(?<n>a)"}}}', "regex"),
        ("a.json", '{"$ref": "missing.json"}', "missing.json"),
        ("a.json", '{"$ref": "#"}', "references itself"),
        ("a.json", "[]", "is not a schema"),
        ("a.json", "{", "a.json"),
        (f"{'a' * 300}.json", None, "Failed to load schema"),
    ],
    ids=["regex", "dead-ref", "endless-ref", "list", "not-json", "file"],
)
def test_validate_when_schema_cannot_be_used_then_says_why(
    tmp_path: Path, mocker: MockerFixture, name: str, schema: str | None, reason: str
) -> None:
    schema_file = tmp_path / name
    if schema is not None:
        schema_file.write_text(schema, encoding="utf-8")

    result = check_with_schema(tmp_path, mocker, schema_file.as_uri(), "port: 1\n")

    assert result["schema_check"] == "not checked"
    assert "could not be used" in result["schema_message"]
    assert reason in result["schema_message"]


@pytest.mark.integration
@pytest.mark.parametrize(
    "linked", [{"pattern": "(?<n>a)"}, {"type": "nope"}], ids=["regex", "type"]
)
def test_validate_when_a_linked_schema_cannot_be_used_then_says_so(
    tmp_path: Path, mocker: MockerFixture, linked: dict[str, str]
) -> None:
    answer_http(mocker, lambda _url: httpx.Response(200, json=linked))
    schema_file = tmp_path / "a.json"
    schema_file.write_text(
        '{"properties": {"port": {"$ref": "https://a.example/port.json"}}}', "utf-8"
    )

    result = check_with_schema(tmp_path, mocker, schema_file.as_uri(), "port: a\n")

    assert result["schema_check"] == "not checked"
    assert "could not be used" in result["schema_message"]


@pytest.mark.integration
@pytest.mark.parametrize(
    ("link", "named"),
    [
        ("#/$defs/missing", "'/$defs/missing' does not exist"),
        ("#missing", "'missing' does not exist"),
        ("#$defs/missing", "'#$defs/missing' is not a valid anchor"),
        ("missing.json#/$defs/a", "missing.json#/$defs/a"),
        ("https://example.com/far.json#/$defs/missing", "'/$defs/missing' does not"),
        ("https://example.com/far.json#missing", "'missing' does not exist"),
    ],
    ids=["pointer", "anchor", "bad-anchor", "file", "far-pointer", "far-anchor"],
)
@pytest.mark.parametrize("before", [{}, {"unevaluatedProperties": False}])
def test_validate_when_a_link_leads_nowhere_then_names_it_without_the_document(
    tmp_path: Path,
    mocker: MockerFixture,
    link: str,
    named: str,
    before: dict[str, bool],
) -> None:
    definitions = {"$defs": {"a": {"description": "text of the document"}}}
    answer_http(mocker, lambda _url: httpx.Response(200, json=definitions))

    result = validate(tmp_path, {"a": 1}, {**before, "$ref": link, **definitions})

    assert result["schema_check"] == "not checked"
    assert named in result["schema_message"]
    assert "text of the document" not in result["schema_message"]


@pytest.mark.integration
def test_validate_when_a_large_part_of_a_schema_is_wrong_then_the_reason_is_short(
    tmp_path: Path,
) -> None:
    rules = {f"rule{number}": {"type": "string"} for number in range(1000)}

    result = validate(tmp_path, {"a": 1}, {"properties": [rules]})

    assert result["schema_check"] == "not checked"
    assert "is not of type 'object'" in result["schema_message"]
    assert len(result["schema_message"]) < 2000


@pytest.mark.integration
def test_validate_when_one_document_breaks_the_schema_then_a_dead_link_does_not_hide_it(
    tmp_path: Path, mocker: MockerFixture
) -> None:
    schema_file = tmp_path / "a.json"
    schema_file.write_text(
        '{"properties": {"port": {"type": "integer"}, "x": {"$ref": "missing.json"}}}',
        "utf-8",
    )
    content = "port: text\n---\nx: 1\n"

    result = check_with_schema(tmp_path, mocker, schema_file.as_uri(), content)

    assert "Document 0: $.port" in result["schema_message"]


@pytest.mark.integration
@pytest.mark.parametrize(
    ("answer", "reason"),
    [
        (httpx.Response(404), "404"),
        (httpx.Response(200, content=b"<html>"), "JSON"),
        (httpx.ConnectError("no route"), "no route"),
        (httpx.ReadTimeout(""), "too long"),
    ],
    ids=["status", "not-json", "connection", "timeout"],
)
def test_validate_when_schema_cannot_be_downloaded_then_says_why(
    tmp_path: Path,
    mocker: MockerFixture,
    answer: httpx.Response | httpx.HTTPError,
    reason: str,
) -> None:
    mocker.patch("httpx.HTTPTransport.handle_request", side_effect=[answer])

    result = check_with_schema(
        tmp_path, mocker, "https://a.example/s.json", "port: 1\n"
    )

    assert "https://a.example/s.json" in result["schema_message"]
    assert reason in result["schema_message"]


@pytest.mark.integration
def test_validate_when_schema_was_replaced_as_the_warning_says_then_is_checked(
    tmp_path: Path, mocker: MockerFixture
) -> None:
    """The way out that the warning names does work."""
    mocker.patch(
        "httpx.HTTPTransport.handle_request", side_effect=httpx.ConnectError("offline")
    )
    result = check_with_schema(
        tmp_path, mocker, "https://a.example/s.json", "port: a\n"
    )
    replacement = tmp_path / "replacement.json"
    replacement.write_text('{"properties": {"port": {"type": "integer"}}}', "utf-8")

    config = str(tmp_path / "app.yaml")
    assert f'action="find", file_path="{config}"' in result["schema_message"]
    step = data_schema("find", config)["next"]["assign_on_this_computer"]
    assert 'action="associate"' in step
    data_schema("associate", config, schema_url=replacement.as_uri())

    assert "$.port" in data_schema("validate", config)["schema_message"]


@pytest.mark.integration
@pytest.mark.usefixtures("catalog_tools")
def test_validate_when_the_found_schema_cannot_be_used_then_says_what_to_do(
    tmp_path: Path,
) -> None:
    schema = tmp_path / "a.json"
    schema.write_text('{"$ref": "missing.json"}', encoding="utf-8")
    config = tmp_path / "app.json"
    config.write_text(f'{{"$schema": "{schema.as_uri()}"}}', encoding="utf-8")

    result = data_schema("validate", str(config))

    assert result["schema_check"] == "not checked"
    assert "missing.json" in result["schema_message"]
    assert f'action="find", file_path="{config}"' in result["schema_message"]


@pytest.mark.integration
def test_add_catalog_when_the_server_was_corrected_then_loads_the_new_copy(
    tmp_path: Path, mocker: MockerFixture
) -> None:
    catalog = write_catalog(tmp_path, name="acme", file_match="acme.yaml")
    bodies = [b'{"unknown": 1}', catalog.read_bytes()]
    answer_http(mocker, lambda _url: httpx.Response(200, content=bodies.pop(0)))
    manager = SchemaManager(cache_dir=tmp_path / "cache")
    mocker.patch("mcp_json_yaml_toml.tools.schema.schema_manager", manager)
    uri = "https://acme.example/catalog.json"

    first = data_schema("add_catalog", name="mine", uri=uri)
    second = data_schema("add_catalog", name="mine", uri=uri)

    assert "could not be loaded" in first["message"]
    assert second["message"] == "Custom catalog added"


@pytest.mark.integration
@pytest.mark.parametrize(
    ("respond", "reason"),
    [
        (refuse_connection, "offline"),
        (lambda _: httpx.Response(503), "HTTP 503"),
        (lambda _: httpx.Response(200, json=[1]), "not a schema catalog"),
    ],
)
def test_validate_when_the_schema_list_cannot_be_loaded_then_says_why(
    tmp_path: Path,
    mocker: MockerFixture,
    respond: Callable[[str], httpx.Response],
    reason: str,
) -> None:
    answer_http(mocker, respond)
    manager = SchemaManager(cache_dir=tmp_path / "cache")
    mocker.patch("mcp_json_yaml_toml.tools.schema.schema_manager", manager)
    mocker.patch("mcp_json_yaml_toml.tools.data.schema_manager", manager)
    config = tmp_path / "app.yaml"
    config.write_text("port: 80\n", encoding="utf-8")

    checked = data_schema("validate", str(config))["schema_message"]
    read = data(str(config), data_type="schema")["message"]

    for message in (checked, read):
        assert reason in message
        assert "schemastore.org" in message


@pytest.mark.integration
def test_data_when_the_file_names_a_missing_schema_then_does_not_blame_the_catalog(
    tmp_path: Path, mocker: MockerFixture
) -> None:
    requested: list[str] = []

    def respond(url: str) -> httpx.Response:
        requested.append(url)
        return httpx.Response(503)

    answer_http(mocker, respond)
    manager = SchemaManager(cache_dir=tmp_path / "cache")
    mocker.patch("mcp_json_yaml_toml.tools.data.schema_manager", manager)
    config = tmp_path / "app.yaml"
    config.write_text("# yaml-language-server: $schema=./gone.json\n", "utf-8")

    message = data(str(config), data_type="schema")["message"]

    assert "schemastore.org" not in message
    assert requested == []


@pytest.mark.integration
@pytest.mark.parametrize("schema", ["gone.json", "whole.json#/part"])
def test_data_when_the_schema_cannot_be_used_then_gives_the_same_reason_as_validate(
    tmp_path: Path, schema: str
) -> None:
    (tmp_path / "whole.json").write_text("{}", encoding="utf-8")
    config = tmp_path / "app.yaml"
    config.write_text(f"# yaml-language-server: $schema=./{schema}\na: 1\n", "utf-8")

    message = data(str(config), data_type="schema")["message"]

    assert "could not be used" in message
    assert message == data_schema("validate", str(config))["schema_message"]


@pytest.mark.integration
def test_data_when_the_schema_is_broken_then_names_the_line(tmp_path: Path) -> None:
    (tmp_path / "broken.json").write_text('{\n"a": 1,\nbroken', encoding="utf-8")
    config = tmp_path / "app.yaml"
    config.write_text("# yaml-language-server: $schema=./broken.json\na: 1\n", "utf-8")

    read = data(str(config), data_type="schema")
    checked = data_schema("validate", str(config))["schema_message"]

    for message in (read["message"], checked):
        assert "could not be used or looked up: " in message
        assert "The file is not checked until that is corrected" in message
    assert not read["success"]
    assert "Line 3 cannot be read: expected a key in quotes." in read["message"]


@pytest.mark.integration
@pytest.mark.parametrize(
    ("name", "schema"),
    [
        ("rules.yaml", "required: [port]"),
        ("rules.jsonschema", '{"required": ["port"]}'),
        ("rules", '{"required": ["port"]}'),
    ],
)
def test_data_and_validate_when_schema_is_no_json_file_by_name_then_use_it(
    tmp_path: Path, name: str, schema: str
) -> None:
    (tmp_path / name).write_text(schema, encoding="utf-8")
    config = tmp_path / "app.yaml"
    config.write_text(f"# yaml-language-server: $schema=./{name}\na: 1\n", "utf-8")

    assert data(str(config), data_type="schema")["schema"] == {"required": ["port"]}
    message = data_schema("validate", str(config))["schema_message"]
    assert "'port' is a required property" in message


@pytest.mark.integration
def test_validate_when_the_cache_is_not_writable_then_loads_the_catalog_once(
    tmp_path: Path, mocker: MockerFixture
) -> None:
    requested: list[str] = []

    def respond(url: str) -> httpx.Response:
        requested.append(url)
        return httpx.Response(200, json={"schemas": []})

    answer_http(mocker, respond)
    blocker = tmp_path / "blocker"
    blocker.touch()
    manager = SchemaManager(cache_dir=blocker / "cache")
    mocker.patch("mcp_json_yaml_toml.tools.schema.schema_manager", manager)
    config = tmp_path / "app.yaml"
    config.write_text("port: 80\n", encoding="utf-8")

    data_schema("validate", str(config))

    assert len(requested) == 1


@pytest.mark.integration
def test_validate_when_only_a_local_catalog_is_missing_then_names_it(
    tmp_path: Path, mocker: MockerFixture
) -> None:
    answer_http(mocker, lambda _: httpx.Response(200, json={"schemas": []}))
    manager = SchemaManager(cache_dir=tmp_path / "cache")
    mocker.patch("mcp_json_yaml_toml.tools.schema.schema_manager", manager)
    missing = (tmp_path / "gone.json").as_uri()
    manager.add_custom_catalog("mine", missing)
    config = tmp_path / "app.yaml"
    config.write_text("port: 80\n", encoding="utf-8")

    message = data_schema("validate", str(config))["schema_message"]

    assert missing in message
    assert "schemastore.org" not in message


@pytest.mark.integration
@pytest.mark.parametrize("body", [None, b'{"unknown": 1}'])
def test_custom_catalog_when_server_has_none_then_only_adding_it_again_retries_at_once(
    tmp_path: Path, mocker: MockerFixture, body: bytes | None
) -> None:
    requested: list[str] = []

    def respond(url: str) -> httpx.Response:
        requested.append(url)
        if body is None:
            raise httpx.ConnectError("offline")
        return httpx.Response(200, content=body)

    answer_http(mocker, respond)
    uri = "https://acme.example/catalog.json"
    manager = SchemaManager(cache_dir=tmp_path / "cache")
    manager.add_custom_catalog("mine", uri)

    for _ in range(3):
        manager.find_schemas(tmp_path / "app.yaml")
    assert requested.count(uri) == 1

    manager.add_custom_catalog("mine", uri)
    manager.find_schemas(tmp_path / "app.yaml")
    assert requested.count(uri) == 2


@pytest.mark.integration
@pytest.mark.parametrize("version", [1, 1.0, 10**400])
def test_catalog_when_its_version_is_any_number_then_applies(
    tmp_path: Path, mocker: MockerFixture, version: float
) -> None:
    catalog = write_catalog(tmp_path, name="acme", file_match="acme.yaml")
    content = json.loads(catalog.read_text(encoding="utf-8"))
    content["version"] = version
    answer_http(mocker, lambda _url: httpx.Response(200, json=content))
    manager = SchemaManager(cache_dir=tmp_path / "cache")
    manager.add_custom_catalog("mine", "https://acme.example/catalog.json")

    [info] = manager.find_schemas(tmp_path / "acme.yaml").schemas

    assert info.name == "acme"


@pytest.fixture
def catalog_tools(tmp_path: Path, mocker: MockerFixture) -> None:
    """Give the tools a schema manager with no catalogs."""
    manager = SchemaManager(cache_dir=tmp_path / "cache")
    mocker.patch("mcp_json_yaml_toml.tools.schema.schema_manager", manager)
    mocker.patch(
        "mcp_json_yaml_toml.schemas.manager.get_ide_schema_locations", return_value=[]
    )


def check_host(directory: Path, name: str) -> dict[str, Any]:
    config = directory / name
    config.write_text("host: a\n", encoding="utf-8")
    return data_schema("validate", str(config))


@pytest.mark.integration
@pytest.mark.usefixtures("catalog_tools")
def test_add_catalog_when_a_wrong_pattern_was_corrected_then_the_new_one_applies(
    tmp_path: Path, mocker: MockerFixture
) -> None:
    bodies = [
        write_catalog(tmp_path, name="acme", file_match=pattern).read_bytes()
        for pattern in ("*.yaml", "acme.yaml")
    ]
    answer_http(mocker, lambda _url: httpx.Response(200, content=bodies[0]))
    uri = "https://acme.example/catalog.json"
    data_schema("add_catalog", name="mine", uri=uri)
    missing = "'port' is a required property"
    assert missing in check_host(tmp_path, "other.yaml")["schema_message"]

    del bodies[0]
    data_schema("add_catalog", name="mine", uri=uri)

    assert "schema_info" not in check_host(tmp_path, "other.yaml")
    assert missing in check_host(tmp_path, "acme.yaml")["schema_message"]


@pytest.mark.integration
@pytest.mark.usefixtures("catalog_tools")
def test_custom_catalog_when_reply_is_nested_too_deeply_then_other_files_still_work(
    tmp_path: Path, mocker: MockerFixture
) -> None:
    body = b"[" * 200_000 + b"]" * 200_000
    answer_http(mocker, lambda _url: httpx.Response(200, content=body))

    response = data_schema(
        "add_catalog", name="mine", uri="https://acme.example/catalog.json"
    )

    assert "could not be loaded" in response["message"]
    assert check_host(tmp_path, "app.yaml")["parses"]


class SlowBody(httpx.SyncByteStream):
    """Send a body in pieces, with a pause before each."""

    def __init__(self, body: bytes) -> None:
        self.body = body

    def __iter__(self) -> Iterator[bytes]:
        size = len(self.body) // 20 + 1
        for start in range(0, len(self.body), size):
            time.sleep(0.05)
            yield self.body[start : start + size]


@pytest.mark.integration
@pytest.mark.usefixtures("catalog_tools")
def test_custom_catalog_when_server_sends_it_slowly_then_the_download_is_given_up(
    tmp_path: Path, mocker: MockerFixture
) -> None:
    mocker.patch(
        "mcp_json_yaml_toml.schemas.manager.DOWNLOAD_SECONDS", 0.2, create=True
    )
    body = write_catalog(tmp_path, name="acme", file_match="*.yaml").read_bytes()
    answer_http(mocker, lambda _url: httpx.Response(200, stream=SlowBody(body)))

    response = data_schema(
        "add_catalog", name="mine", uri="https://acme.example/catalog.json"
    )

    assert "could not be loaded" in response["message"]
    assert check_host(tmp_path, "app.yaml")["parses"]


@pytest.mark.integration
@pytest.mark.usefixtures("catalog_tools")
def test_custom_catalogs_when_several_are_requested_then_they_do_not_wait_in_turn(
    tmp_path: Path, mocker: MockerFixture
) -> None:
    """Six servers that do not answer must not take six times as long as one."""
    hosts = [f"https://host{number}.example/catalog.json" for number in range(6)]
    all_requested = threading.Barrier(len(hosts))
    body = write_catalog(tmp_path, name="acme", file_match="acme.yaml").read_bytes()

    def respond(url: str) -> httpx.Response:
        if url not in hosts:
            return refuse_connection(url)
        try:
            all_requested.wait(timeout=2)
        except threading.BrokenBarrierError:
            return refuse_connection(url)
        return httpx.Response(200, content=body)

    answer_http(mocker, respond)
    manager = SchemaManager(cache_dir=tmp_path / "cache")
    for number, uri in enumerate(hosts):
        manager.add_custom_catalog(f"catalog{number}", uri)

    [info] = manager.find_schemas(tmp_path / "acme.yaml").schemas

    assert info.name == "acme"


@pytest.mark.integration
@pytest.mark.usefixtures("schemas_unavailable", "catalog_tools")
def test_custom_catalog_when_its_schema_file_is_missing_then_validate_says_so(
    tmp_path: Path,
) -> None:
    catalog = write_catalog(tmp_path, name="acme", file_match="acme.yaml")
    (tmp_path / "acme.schema.json").unlink()
    data_schema("add_catalog", name="mine", uri=str(catalog))

    response = check_host(tmp_path, "acme.yaml")

    assert "does not exist" in response["schema_message"]


@pytest.mark.integration
@pytest.mark.usefixtures("schemas_unavailable", "catalog_tools")
@pytest.mark.skipif(sys.platform == "win32", reason="Windows has no named pipes")
@pytest.mark.e2e
def test_custom_catalog_when_path_is_a_pipe_then_does_not_wait_for_it(
    tmp_path: Path,
) -> None:
    pipe = tmp_path / "catalog.json"
    os.mkfifo(pipe)
    # An open writer that sends nothing: a reader waits until it closes
    writer = os.open(pipe, os.O_RDWR)
    closer = threading.Timer(2, os.close, [writer])
    closer.start()

    started = time.monotonic()
    response = data_schema("add_catalog", name="mine", uri=str(pipe))

    assert "could not be loaded" in response["message"]
    assert time.monotonic() - started < 2
    closer.join()


@pytest.mark.integration
def test_validate_when_file_is_deeply_nested_then_applies_its_schema(
    tmp_path: Path,
) -> None:
    schema = tmp_path / "app.schema.json"
    schema.write_text('{"properties": {"port": {"type": "integer"}}}', "utf-8")
    config = tmp_path / "app.json"
    config.write_text(
        f'{{"$schema": "{schema.as_uri()}", "port": "a", "v": {"[" * 400 + "]" * 400}}}',
        encoding="utf-8",
    )

    assert "$.port" in data_schema("validate", str(config))["schema_message"]


@pytest.mark.integration
@pytest.mark.parametrize("cache_is_writable", [True, False])
def test_validate_when_downloaded_schema_is_not_json_then_says_so(
    tmp_path: Path, mocker: MockerFixture, *, cache_is_writable: bool
) -> None:
    answer_http(mocker, lambda _url: httpx.Response(200, content=b'{"maximum": NaN}'))
    cache = tmp_path / "cache"
    if not cache_is_writable:
        cache.touch()
    mocker.patch(
        "mcp_json_yaml_toml.tools.schema.schema_manager", SchemaManager(cache_dir=cache)
    )
    config = tmp_path / "app.json"
    config.write_text('{"$schema": "https://a.example/s.json", "a": 1}', "utf-8")

    result = data_schema("validate", str(config))

    assert "could not be used" in result["schema_message"]


@pytest.mark.integration
def test_validate_when_one_document_cannot_be_checked_then_still_reports_each(
    tmp_path: Path,
) -> None:
    schema = tmp_path / "a.json"
    schema.write_text(
        '{"properties": {"port": {"type": "integer"}, "x": {"$ref": "missing.json"}}}',
        encoding="utf-8",
    )
    config = tmp_path / "app.yaml"
    config.write_text("port: text\n---\nx: 1\n", encoding="utf-8")

    result = data_schema("validate", str(config), schema_path=str(schema))

    assert result["schema_check"] == "invalid"
    first, second = result["document_results"]
    assert "$.port" in first["message"]
    assert "missing.json" in second["message"]


@pytest.mark.integration
def test_validate_when_no_document_breaks_the_schema_then_still_names_the_unchecked(
    tmp_path: Path,
) -> None:
    schema = tmp_path / "a.json"
    schema.write_text(
        '{"properties": {"port": {"type": "integer"}, "x": {"$ref": "missing.json"}}}',
        encoding="utf-8",
    )
    config = tmp_path / "app.yaml"
    config.write_text("port: 1\n---\nx: 1\n", encoding="utf-8")

    result = data_schema("validate", str(config), schema_path=str(schema))

    assert [document["schema_check"] for document in result["document_results"]] == [
        "valid",
        "not checked",
    ]
    assert result["schema_check"] == "not checked"
    assert "missing.json" in result["document_results"][1]["message"]


@pytest.mark.integration
@pytest.mark.parametrize("days_old", [0, 365])
def test_validate_when_cached_schema_cannot_be_read_then_says_so(
    tmp_path: Path, mocker: MockerFixture, days_old: int
) -> None:
    answer_http(mocker, refuse_connection)
    url = "https://a.example/s.json"
    manager = SchemaManager(cache_dir=tmp_path / "cache")
    mocker.patch("mcp_json_yaml_toml.tools.schema.schema_manager", manager)
    unreadable = manager.get_cache_path_for_url(url)
    unreadable.mkdir(parents=True)
    changed = time.time() - days_old * 86400
    os.utime(unreadable, (changed, changed))
    config = tmp_path / "app.json"
    config.write_text(json.dumps({"$schema": url, "port": 1}), encoding="utf-8")

    result = data_schema("validate", str(config))

    assert "could not be used" in result["schema_message"]


DEAD_LINK_AFTER_PORT = """{
    "required": ["port"],
    "properties": {"port": {"type": "integer"}, "tool": {"$ref": "missing.json"}}
}"""


@pytest.mark.integration
@pytest.mark.parametrize("extension", ["yaml", "json", "toml"])
def test_validate_when_part_of_schema_is_unusable_then_still_reports_a_known_error(
    tmp_path: Path, mocker: MockerFixture, extension: str
) -> None:
    manager = SchemaManager(cache_dir=tmp_path / "cache")
    mocker.patch("mcp_json_yaml_toml.tools.schema.schema_manager", manager)
    schema = tmp_path / "s.json"
    schema.write_text(DEAD_LINK_AFTER_PORT, encoding="utf-8")
    config = tmp_path / f"app.{extension}"
    content = {
        "yaml": "port: text\ntool: 1\n",
        "json": '{"port": "text", "tool": 1}',
        "toml": 'port = "text"\ntool = 1\n',
    }[extension]
    config.write_text(content, encoding="utf-8")
    manager.add_file_association(config, schema.as_uri())

    result = data_schema("validate", str(config))
    assert "$.port: 'text' is not of type 'integer'" in result["schema_message"]

    config.write_text(content.replace("text", "2").replace('"2"', "2"), "utf-8")
    assert "missing.json" in data_schema("validate", str(config))["schema_message"]


@pytest.mark.integration
def test_validate_when_cached_schema_is_damaged_then_downloads_it_again(
    tmp_path: Path, mocker: MockerFixture
) -> None:
    answer_http(
        mocker,
        lambda _url: httpx.Response(
            200, json={"properties": {"n": {"type": "string"}}}
        ),
    )
    manager = SchemaManager(cache_dir=tmp_path / "cache")
    mocker.patch("mcp_json_yaml_toml.tools.schema.schema_manager", manager)
    url = "https://a.example/s.json"
    damaged = manager.get_cache_path_for_url(url)
    damaged.parent.mkdir()
    damaged.write_text('{"prop', encoding="utf-8")
    config = tmp_path / "app.json"
    config.write_text(json.dumps({"$schema": url, "n": 1}), encoding="utf-8")

    assert "$.n" in data_schema("validate", str(config))["schema_message"]


@pytest.mark.integration
@pytest.mark.parametrize(
    "dialect",
    [
        None,
        "https://json-schema.org/draft/2020-12/schema",
        "https://json-schema.org/draft/2019-09/schema",
        "http://json-schema.org/draft-07/schema#",
        "http://json-schema.org/draft-06/schema#",
        "http://json-schema.org/draft-04/schema#",
        "http://json-schema.org/draft-03/schema#",
    ],
)
def test_validate_when_prices_are_multiples_of_a_cent_then_none_is_blamed(
    tmp_path: Path, dialect: str | None
) -> None:
    rule = "divisibleBy" if dialect and "draft-03" in dialect else "multipleOf"
    schema: dict[str, Any] = {"items": {rule: 0.01}}
    if dialect:
        schema["$schema"] = dialect
    prices = [cents / 100 for cents in range(1, 10_001)]

    right = validate(tmp_path, prices, schema)
    wrong = validate(tmp_path, [19.99, 19.995], schema)

    assert right["schema_check"] == "valid"
    assert wrong["schema_message"] == "$[1]: 19.995 is not a multiple of 0.01"


@pytest.mark.integration
@pytest.mark.parametrize(
    ("number", "step", "result"),
    [
        ("0.00751", "0.0001", "invalid"),
        ("3e-7", "1e-7", "valid"),
        ("3.5e-7", "1e-7", "invalid"),
        ("-19.99", "0.01", "valid"),
        ("4.0", "2", "valid"),
        ("4.5", "2", "invalid"),
        ("0", "0.01", "valid"),
        ("1e308", "0.5", "valid"),
        ("1e308", "0.123456789", "valid"),
        ("1e308", "1e-308", "valid"),
        # No float holds the nearest multiple
        ("1.7976931348623157e308", "1e308", "invalid"),
        # Next to it is a multiple that a division of floats takes it for
        ("90071992547409930", "20", "invalid"),
        ("90071992547409920", "7", "invalid"),
        ("90071992547409930", "0.1", "valid"),
        # The file says more digits than a float keeps
        ("1999999999999999.75", "0.25", "valid"),
        ("1999999999999999.75", "1", "invalid"),
        ("98332048054025.91", "0.19", "valid"),
        ("808387432082368.05", "0.15", "valid"),
        ("6273650568532419.9", "0.3", "valid"),
        ("0.30000000000000004", "0.1", "invalid"),
        ("true", "2", "valid"),
        ('"19.995"', "0.01", "valid"),
    ],
)
def test_validate_when_a_number_must_be_a_multiple_then_reads_it_as_written(
    tmp_path: Path, number: str, step: str, result: str
) -> None:
    source = tmp_path / "source.json"
    source.write_text(number, encoding="utf-8")
    schema = tmp_path / "rules.json"
    schema.write_text(f'{{"multipleOf": {step}}}', encoding="utf-8")

    checked = data_schema("validate", str(source), schema_path=str(schema))

    assert checked["schema_check"] == result


@pytest.mark.integration
def test_validate_when_a_linked_schema_names_its_dialect_then_prices_are_exact_too(
    tmp_path: Path, mocker: MockerFixture
) -> None:
    linked = {"$schema": "http://json-schema.org/draft-07/schema#", "multipleOf": 0.01}
    answer_http(mocker, lambda _url: httpx.Response(200, json=linked))

    result = validate(
        tmp_path, [19.99, 19.995], {"items": {"$ref": "https://a.example/price.json"}}
    )

    assert result["schema_message"] == "$[1]: 19.995 is not a multiple of 0.01"


@pytest.mark.integration
@pytest.mark.parametrize(
    "linked",
    [
        "[]",
        '{"multipleOf": 0}',
        '{"multipleOf": "1"}',
        '{"anyOf": {"a": {}}}',
        '{"$ref": 7}',
    ],
)
def test_validate_when_linked_schema_is_malformed_then_says_so(
    tmp_path: Path, mocker: MockerFixture, linked: str
) -> None:
    answer_http(mocker, lambda _url: httpx.Response(200, text=linked))
    schema = tmp_path / "s.json"
    schema.write_text(
        '{"properties": {"port": {"$ref": "https://a.example/linked.json"}}}', "utf-8"
    )

    result = check_with_schema(tmp_path, mocker, schema.as_uri(), "port: 1\n")

    assert "could not be used" in result["schema_message"]


@pytest.mark.integration
def test_validate_when_named_schema_is_unusable_then_reports_that_schema_only(
    tmp_path: Path,
) -> None:
    """Associating another schema would not change a call that names its own."""
    schema = tmp_path / "s.json"
    schema.write_text('{"$ref": "missing.json"}', encoding="utf-8")
    config = tmp_path / "app.yaml"
    config.write_text("a: 1\n---\na: 2\n", encoding="utf-8")

    result = data_schema("validate", str(config), schema_path=str(schema))
    each = data_schema("validate", str(config), schema_paths=[str(schema)] * 2)

    assert result["schema_file"] == str(schema)
    assert "missing.json" in result["schema_message"]
    assert "associate" not in result["schema_message"]
    assert each["schema_check"] == "not checked"
    assert all("missing.json" in d["message"] for d in each["document_results"])


@pytest.mark.integration
def test_validate_when_repeated_then_a_linked_schema_is_downloaded_once(
    tmp_path: Path, mocker: MockerFixture
) -> None:
    requests: list[str] = []

    def respond(url: str) -> httpx.Response:
        requests.append(url)
        return httpx.Response(200, json={"type": "integer"})

    answer_http(mocker, respond)
    schema = tmp_path / "app.schema.json"
    schema.write_text(
        '{"properties": {"port": {"$ref": "https://a.example/port.json"}}}', "utf-8"
    )
    config = tmp_path / "app.json"
    config.write_text(
        json.dumps({"$schema": schema.as_uri(), "port": "a"}), encoding="utf-8"
    )

    for _ in range(2):
        result = data_schema("validate", str(config))
        assert "is not of type 'integer'" in result["schema_message"]

    assert requests == ["https://a.example/port.json"]


@pytest.mark.integration
def test_validate_when_a_download_failed_just_now_then_does_not_wait_for_it_again(
    tmp_path: Path, mocker: MockerFixture
) -> None:
    request = mocker.patch(
        "httpx.HTTPTransport.handle_request", side_effect=httpx.ReadTimeout("")
    )
    config = tmp_path / "app.json"
    url = "https://slow.example/app.json"
    config.write_text(json.dumps({"$schema": url, "port": 1}), encoding="utf-8")

    messages = [
        data_schema("validate", str(config))["schema_message"] for _ in range(2)
    ]

    assert all("too long" in message for message in messages)
    assert request.call_count == 1


@pytest.mark.integration
@pytest.mark.parametrize("has_id", [False, True])
def test_validate_when_a_local_file_has_the_linked_name_or_id_then_uses_the_download(
    tmp_path: Path, mocker: MockerFixture, monkeypatch: pytest.MonkeyPatch, has_id: bool
) -> None:
    url = "https://a.example/common.json"
    folder = tmp_path / "other project"
    folder.mkdir()
    copy = {"type": "integer"} | ({"$id": url} if has_id else {})
    (folder / "common.json").write_text(json.dumps(copy), "utf-8")
    monkeypatch.setenv("MCP_SCHEMA_CACHE_DIRS", str(folder))
    answer_http(mocker, lambda _url: httpx.Response(200, json={"type": "string"}))
    schema = tmp_path / "s.json"
    schema.write_text(json.dumps({"properties": {"port": {"$ref": url}}}), "utf-8")
    config = tmp_path / "app.json"
    content = {"$schema": schema.as_uri(), "port": 5}
    config.write_text(json.dumps(content), "utf-8")

    result = data_schema("validate", str(config))

    assert "is not of type 'string'" in result["schema_message"]


@pytest.mark.integration
def test_validate_when_an_old_linked_schema_cannot_be_refreshed_then_tries_only_once(
    tmp_path: Path, mocker: MockerFixture
) -> None:
    schema = tmp_path / "s.json"
    link = {"$ref": "https://a.example/port.json"}
    schema.write_text(json.dumps({"properties": {"ports": {"items": link}}}), "utf-8")
    config = tmp_path / "app.json"
    config.write_text(json.dumps({"$schema": schema.as_uri(), "ports": ["a"]}), "utf-8")
    answer_http(mocker, lambda _url: httpx.Response(200, json={"type": "integer"}))
    data_schema("validate", str(config))
    mocker.patch(
        "mcp_json_yaml_toml.schemas.manager.is_cache_valid", return_value=False
    )
    request = mocker.patch(
        "httpx.HTTPTransport.handle_request", side_effect=httpx.ReadTimeout("")
    )

    for _ in range(2):
        result = data_schema("validate", str(config))
        assert "is not of type 'integer'" in result["schema_message"]

    assert request.call_count == 1


@pytest.mark.integration
def test_validate_when_the_schema_has_moved_then_its_new_address_is_used(
    tmp_path: Path, mocker: MockerFixture
) -> None:
    moved = "https://new.example/app.json"
    answer_http(
        mocker,
        lambda url: (
            httpx.Response(200, json={"properties": {"port": {"type": "integer"}}})
            if url == moved
            else httpx.Response(301, headers={"location": moved})
        ),
    )
    config = tmp_path / "app.json"
    config.write_text(
        '{"$schema": "https://old.example/app.json", "port": "a"}', encoding="utf-8"
    )

    result = data_schema("validate", str(config))

    assert "is not of type 'integer'" in result["schema_message"]


@pytest.mark.integration
@pytest.mark.parametrize("link", ["common.json", "file:///missing/common.json"])
def test_validate_when_another_project_has_a_file_with_the_linked_name_then_ignores_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, link: str
) -> None:
    other = tmp_path / "other" / ".schemas"
    other.mkdir(parents=True)
    (other / "common.json").write_text('{"type": "integer"}', encoding="utf-8")
    monkeypatch.setenv("MCP_SCHEMA_CACHE_DIRS", str(other))
    schema = tmp_path / "app.schema.json"
    schema.write_text(json.dumps({"properties": {"port": {"$ref": link}}}), "utf-8")
    config = tmp_path / "app.json"
    config.write_text(
        json.dumps({"$schema": schema.as_uri(), "port": "x"}), encoding="utf-8"
    )

    result = data_schema("validate", str(config))

    assert "could not be used" in result["schema_message"]


@pytest.mark.integration
def test_validate_when_yaml_repeats_a_key_then_does_not_parse(tmp_path: Path) -> None:
    """yq accepts the file, but Python data cannot hold it."""
    config = tmp_path / "app.yaml"
    config.write_text("x: &x {a: 1}\ny: *x\nx: 2\n", encoding="utf-8")

    result = data_schema("validate", str(config))

    assert not result["parses"]
    assert "duplicate key" in result["parse_error"]
    assert result["schema_check"] == "not checked"


@pytest.mark.integration
def test_validate_when_one_document_is_asked_for_then_the_file_is_not_called_valid(
    tmp_path: Path,
) -> None:
    schema = tmp_path / "s.json"
    schema.write_text('{"properties": {"a": {"type": "integer"}}}', encoding="utf-8")
    config = tmp_path / "docker-compose.yml"
    config.write_text("a: 1\n---\na: x\n", encoding="utf-8")

    good, bad = (
        data_schema("validate", str(config), schema_path=str(schema), document_index=i)
        for i in (0, 1)
    )

    assert good["schema_check"] == "not checked"
    assert "Only document 0 was checked, and it is valid" in good["schema_message"]
    assert [d["schema_check"] for d in good["document_results"]] == ["valid"]
    assert bad["schema_check"] == "invalid"
    assert [d["document_index"] for d in bad["document_results"]] == [1]


@pytest.mark.integration
def test_validate_when_a_document_is_invalid_then_still_names_an_unchecked_one(
    tmp_path: Path,
) -> None:
    """An invalid document must not hide that no schema checked another one."""
    schema = tmp_path / "text.json"
    schema.write_text(json.dumps({"properties": {"a": {"type": "string"}}}), "utf-8")
    config = tmp_path / "app.yaml"
    config.write_text("a: 1\n---\na: 2\n", encoding="utf-8")

    validated = data_schema("validate", str(config), schema_paths=[str(schema)])

    assert validated["schema_check"] == "invalid"
    assert validated["schema_message"] == (
        "Document 0: $.a: 1 is not of type 'string'; "
        "Document 1: No schema path was given for it"
    )


@pytest.mark.integration
@pytest.mark.parametrize(
    ("wanted", "result"),
    [(["integer", "string"], "valid"), (["integer"], "not checked")],
)
def test_validate_when_documents_have_own_schemas_then_each_is_checked_against_its_own(
    tmp_path: Path, wanted: list[str], result: str
) -> None:
    schemas = []
    for kind in wanted:
        schema = tmp_path / f"{kind}.json"
        text = json.dumps({"properties": {"a": {"type": kind}}})
        schema.write_text(text, encoding="utf-8")
        schemas.append(str(schema))
    config = tmp_path / "app.yaml"
    config.write_text("a: 1\n---\na: x\n", encoding="utf-8")

    validated = data_schema("validate", str(config), schema_paths=schemas)

    assert validated["schema_check"] == result


@pytest.mark.integration
def test_read_validator_when_yq_is_missing_then_does_not_blame_the_schema(
    tmp_path: Path, mocker: MockerFixture
) -> None:
    schema = tmp_path / "s.yaml"
    schema.write_text("type: object\n", encoding="utf-8")
    mocker.patch(
        "mcp_json_yaml_toml.backends.yq_process.get_yq_binary_path",
        side_effect=YQBinaryNotFoundError("yq binary not found"),
    )

    with pytest.raises(YQBinaryNotFoundError):
        read_validator(schema)


@pytest.mark.integration
def test_validate_when_yq_is_missing_then_does_not_blame_the_file(
    tmp_path: Path, mocker: MockerFixture
) -> None:
    file = tmp_path / "a.yaml"
    file.write_text("v: 1\n", encoding="utf-8")
    mocker.patch(
        "mcp_json_yaml_toml.backends.yq_process.get_yq_binary_path",
        side_effect=YQBinaryNotFoundError("yq binary not found"),
    )

    with pytest.raises(YQBinaryNotFoundError):
        data_schema("validate", str(file))


@pytest.mark.integration
def test_validate_when_a_nested_value_fits_no_option_then_names_that_value(
    tmp_path: Path,
) -> None:
    lint = {"type": "object", "properties": {"fix": {"type": "boolean"}}}
    schema = {"properties": {"lint": {"anyOf": [lint, {"type": "null"}]}}}
    content = {"lint": {"fix": "yes", "select": ["rule"] * 1000}}

    message = validate(tmp_path, content, schema)["schema_message"]

    assert (
        "$.lint.fix: closest match of 2 allowed forms: 'yes' is not of type 'boolean'"
        in message
    )
    assert "rule" not in message


SHAPES = {
    "items": {
        "anyOf": [
            {"properties": {"kind": {"const": "circle"}, "size": {"type": "integer"}}},
            {"properties": {"kind": {"const": "square"}, "size": {"type": "integer"}}},
        ]
    }
}


@pytest.mark.integration
def test_validate_when_every_form_refuses_a_value_then_names_it_once(
    tmp_path: Path,
) -> None:
    message = validate(tmp_path, [{"size": "big"}], SHAPES)["schema_message"]

    assert message == f"$[0].size: {CLOSEST}'big' is not of type 'integer'"


@pytest.mark.integration
def test_validate_when_a_constant_tells_which_option_is_meant_then_names_its_error(
    tmp_path: Path,
) -> None:
    content = [{"kind": "circle", "size": "big"}]

    message = validate(tmp_path, content, SHAPES)["schema_message"]

    assert message == f"$[0].size: {CLOSEST}'big' is not of type 'integer'"


@pytest.mark.integration
@pytest.mark.parametrize("command_first", [True, False])
def test_validate_when_a_misspelled_constant_fits_a_loose_option_then_names_it(
    tmp_path: Path, command_first: bool
) -> None:
    options = [
        {
            "properties": {"type": {"const": "command"}, "command": {}},
            "required": ["command"],
        },
        {
            "properties": {"type": {"type": "string"}, "handler": {}},
            "required": ["handler"],
        },
    ]
    schema = {"anyOf": options if command_first else options[::-1]}

    message = validate(tmp_path, {"type": "comand", "command": "x"}, schema)[
        "schema_message"
    ]

    assert message == (
        "$.type: closest match of 2 allowed forms: 'command' was expected"
    )


@pytest.mark.integration
def test_validate_when_the_options_are_links_then_follows_them_to_the_constant(
    tmp_path: Path,
) -> None:
    circle, square = SHAPES["items"]["anyOf"]
    schema = {
        "$defs": {
            "circle": circle,
            "square": {"$ref": "#/$defs/a~1b%20c"},
            "a/b c": square,
        },
        "items": {"anyOf": [{"$ref": "#/$defs/circle"}, {"$ref": "#/$defs/square"}]},
    }

    message = validate(tmp_path, [{"kind": "square", "size": "big"}], schema)[
        "schema_message"
    ]

    assert message == f"$[0].size: {CLOSEST}'big' is not of type 'integer'"


def needs(*keys: str, **rules: Any) -> dict[str, Any]:
    return {"type": "object", "properties": rules, "required": list(keys)}


TEXT = {"type": "string"}
NOTHING = {"type": "null"}
INFO = {"const": "info"}
PART = {"allOf": [needs("b", a={})]}
CLOSEST = "closest match of 2 allowed forms: "


@pytest.mark.integration
@pytest.mark.parametrize("reverse", [False, True], ids=["in order", "reversed"])
@pytest.mark.parametrize(
    ("forms", "value", "problem"),
    [
        pytest.param(
            [needs("a", a=TEXT), needs("b", b={"type": "integer"})],
            {"a": 1},
            f"$.v.a: {CLOSEST}1 is not of type 'string'",
            id="more known keys",
        ),
        pytest.param(
            [
                needs("user", mode={"enum": ["ssh", "scp"]}, host=TEXT),
                needs(mode=TEXT, host={"type": "integer"}),
            ],
            {"mode": "ssh", "host": "h"},
            f"$.v: {CLOSEST}'user' is a required property",
            id="a listed value",
        ),
        pytest.param(
            [
                needs("user", at=needs("host", host=TEXT)),
                needs("token", at=needs("path", path=TEXT, host=TEXT)),
            ],
            {"at": {"host": "h"}},
            f"$.v: {CLOSEST}'user' is a required property",
            id="a value inside that fits",
        ),
        pytest.param(
            [
                {"$ref": "#/$defs/job"},
                needs("uses", uses=TEXT) | {"additionalProperties": False},
            ],
            {"steps": [{"run": 5}], "name": "n"},
            f"$.v.steps[0].run: {CLOSEST}5 is not of type 'string'",
            id="a link, a list and a pattern",
        ),
        pytest.param(
            [needs("id"), needs("host", "port")],
            {},
            f"$.v: {CLOSEST}'id' is a required property",
            id="fewer things to correct",
        ),
        pytest.param(
            [
                needs("a", x={"anyOf": [needs("p", p=TEXT, q=TEXT), {"type": "null"}]}),
                needs(x={"maxProperties": 1}),
            ],
            {"x": {"p": "1", "q": "2"}},
            f"$.v: {CLOSEST}'a' is a required property",
            id="a union inside that fits",
        ),
        pytest.param(
            [
                needs(x={"anyOf": [needs("p"), needs("q", "r"), needs("s", "t")]}),
                needs("a", "b"),
            ],
            {"x": {}},
            "$.v.x: closest match of 3 allowed forms: 'p' is a required property",
            id="a union inside with more forms",
        ),
        pytest.param(
            [{"anyOf": [needs("a", x=INFO), needs("c", "d")]}, needs("b", x=TEXT)],
            {"x": "info"},
            f"$.v: {CLOSEST}'a' is a required property",
            id="a union inside, by the value that fits there",
        ),
        pytest.param(
            [needs("a", x={"items": needs(q={})}), needs("b", x={})],
            {"x": [{"q": 1}]},
            f"$.v: {CLOSEST}'a' is a required property",
            id="a list that fits",
        ),
        pytest.param(
            [needs("a", x={"patternProperties": {"^q": {}}}), needs("b", x={})],
            {"x": {"q1": 1}},
            f"$.v: {CLOSEST}'a' is a required property",
            id="a key that fits a pattern",
        ),
        pytest.param(
            [
                {"anyOf": [needs("a", x=needs(y=TEXT)), needs("c", "d")]},
                needs("b", x={}),
            ],
            {"x": {"y": 1}},
            f"$.v: {CLOSEST}'b' is a required property",
            id="a union inside, without the value that breaks it",
        ),
        pytest.param(
            [needs("b", a={"oneOf": [INFO, NOTHING]}), needs("c", a=TEXT)],
            {"a": "info"},
            f"$.v: {CLOSEST}'b' is a required property",
            id="a listed value in a union inside",
        ),
        pytest.param(
            [needs("b", a={"enum": [1]}), needs("c", a={"type": "boolean"})],
            {"a": True},
            f"$.v: {CLOSEST}'c' is a required property",
            id="true is not 1",
        ),
        pytest.param(
            [{"$ref": "#/$defs/job/allOf/1", "required": ["a", "b"]}, needs("c")],
            {"name": "n"},
            f"$.v: {CLOSEST}'a' is a required property; "
            f"$.v: {CLOSEST}'b' is a required property",
            id="a link through a list",
        ),
    ],
)
def test_validate_when_forms_disagree_then_names_the_closest_one(
    tmp_path: Path, forms: list[Any], value: Any, problem: str, reverse: bool
) -> None:
    job = {
        "allOf": [
            {"patternProperties": {"^st": {"items": needs("run", run=TEXT)}}},
            {"properties": {"name": TEXT}},
        ]
    }
    schema = {
        "$defs": {"job": job},
        "properties": {"v": {"oneOf": forms[::-1] if reverse else forms}},
    }

    message = validate(tmp_path, {"v": value}, schema)["schema_message"]

    assert message == problem


@pytest.mark.integration
@pytest.mark.parametrize(
    ("rule", "value", "problem"),
    [
        pytest.param(
            {"anyOf": [{"anyOf": [{"type": "object"}, {"type": "array"}]}, NOTHING]},
            "a.B",
            ": closest match of 3 allowed forms: 'a.B' is not of type 'object', "
            "or 'a.B' is not of type 'array', or 'a.B' is not of type 'null'",
            id="a list, in a union inside",
        ),
        pytest.param(
            {"anyOf": [{"$ref": "#/$defs/entry"}, {"type": "array"}]},
            {"import": 3},
            ".import: closest match of 3 allowed forms: 3 is not of type 'string', "
            "or 3 is not of type 'object', or 3 is not of type 'array'",
            id="text, in a link to the same schema",
        ),
        pytest.param(
            {"oneOf": [{"const": "off"}, {"oneOf": [{"const": "debug"}, INFO]}]},
            "inf",
            ": closest match of 3 allowed forms: "
            "'off' was expected, or 'debug' was expected, or 'info' was expected",
            id="a constant, in a union inside",
        ),
        pytest.param(
            {"anyOf": [{"type": "string", "enum": ["2021"]}, {"type": "object"}]},
            2021,
            ": closest match of 2 allowed forms: 2021 is not one of ['2021'], "
            "or 2021 is not of type 'object'",
            id="text, in a form that a number breaks twice",
        ),
        pytest.param(
            {"anyOf": [needs("a", b={"anyOf": [TEXT, NOTHING]}), needs("c", b=INFO)]},
            {"b": 1},
            f": {CLOSEST}b: (1 is not of type 'string', "
            "or 1 is not of type 'null') and 'a' is a required property, "
            "or b: 'info' was expected and 'c' is a required property",
            id="one of two, where one has a union inside",
        ),
        pytest.param(
            {"anyOf": [needs("name", kind={"const": kind}) for kind in "ab"]},
            {"kind": "c"},
            f": {CLOSEST}'name' is a required property; "
            f"$.v.kind: {CLOSEST}'a' was expected, or 'b' was expected",
            id="a value inside, beside a key that every form wants",
        ),
        pytest.param(
            {
                "anyOf": [
                    needs(w={"anyOf": [needs(x=needs(**{key: TEXT})) for key in "ab"]}),
                    needs(u=TEXT),
                ]
            },
            {"w": {"x": {"a": 1, "b": 2}}, "u": 3},
            ": closest match of 3 allowed forms: w.x.a: 1 is not of type 'string', "
            "or w.x.b: 2 is not of type 'string', or u: 3 is not of type 'string'",
            id="a key deep in a union inside",
        ),
        pytest.param(
            {"anyOf": [{"pattern": f"^{key * 40}$"} for key in "abcde"]},
            "x",
            ": closest match of 5 allowed forms: "
            f"'x' does not match '^{'a' * 40}$', "
            f"or 'x' does not match '^{'b' * 40}$', "
            f"or 'x' does not match '^{'c' * 40}$', or 2 more",
            id="one of a list that is too long to show",
        ),
    ],
)
def test_validate_when_a_value_fits_no_form_then_leaves_out_no_form_silently(
    tmp_path: Path, rule: dict[str, Any], value: Any, problem: str
) -> None:
    link = {"$ref": "#/$defs/either"}
    either = {"anyOf": [{"$ref": "#/$defs/entry"}, {"type": "array"}]}
    entry = {"anyOf": [TEXT, {"type": "object", "properties": {"import": link}}]}
    schema = {"$defs": {"entry": entry, "either": either}, "properties": {"v": rule}}

    message = validate(tmp_path, {"v": value}, schema)["schema_message"]

    assert message == f"$.v{problem}"


@pytest.mark.integration
@pytest.mark.parametrize(
    ("rules", "value", "problem"),
    [
        pytest.param(
            {"additionalProperties": False},
            {"extra": 1, "other": 2},
            f"$: {CLOSEST}Additional properties are not allowed "
            "('extra', 'other' were unexpected)",
            id="unknown keys",
        ),
        pytest.param(
            {
                "allOf": [{"properties": {"name": {}, "port": {"type": "integer"}}}],
                "unevaluatedProperties": False,
            },
            {"name": "x", "port": "bad"},
            f"$.port: {CLOSEST}'bad' is not of type 'integer'",
            id="a value in a part of each form",
        ),
    ],
)
def test_validate_when_close_forms_share_an_error_then_says_it_once_before_the_others(
    tmp_path: Path, rules: dict[str, Any], value: Any, problem: str
) -> None:
    forms = [needs(key, **{key: {}}) | rules for key in ("run", "uses")]

    message = validate(tmp_path, value, {"anyOf": forms})["schema_message"]

    assert message == (
        f"{problem}; "
        f"$: {CLOSEST}'run' is a required property, or 'uses' is a required property"
    )


@pytest.mark.integration
def test_validate_when_forms_name_other_keys_then_does_not_contradict_itself(
    tmp_path: Path,
) -> None:
    forms = [{"propertyNames": {"enum": keys}} for keys in (["push"], ["cron"])]

    message = validate(tmp_path, {"push": 1, "cron": 2}, {"anyOf": forms})[
        "schema_message"
    ]

    assert message == (
        f"$: {CLOSEST}'cron' is not one of ['push'], or 'push' is not one of ['cron']"
    )


@pytest.mark.integration
def test_validate_when_a_value_and_one_inside_it_are_wrong_then_names_both(
    tmp_path: Path,
) -> None:
    port = {"properties": {"port": {"type": "integer"}}}
    schema = {
        "properties": {"list": {"items": port}},
        "anyOf": [needs("a", "b"), needs("c")],
    }

    message = validate(tmp_path, {"list": [{"port": "x"}]}, schema)["schema_message"]

    assert message == (
        f"$: {CLOSEST}'c' is a required property; "
        "$.list[0].port: 'x' is not of type 'integer'"
    )


@pytest.mark.integration
def test_validate_when_forms_are_equally_close_then_shows_some_and_counts_the_rest(
    tmp_path: Path,
) -> None:
    forms = [needs(**{key: TEXT}) for key in "bcdef"]
    value = {key: [key * 400] for key in "bcdef"}
    schema = {"properties": {"v": {"anyOf": forms}}}

    message = validate(tmp_path, {"v": value}, schema)["schema_message"]

    assert message == (
        "$.v: closest match of 5 allowed forms: "
        "b: ['bbbbbbbb [...] bbbbbbbb'] is not of type 'string', "
        "or c: ['cccccccc [...] cccccccc'] is not of type 'string', "
        "or d: ['dddddddd [...] dddddddd'] is not of type 'string', "
        "or e: ['eeeeeeee [...] eeeeeeee'] is not of type 'string', or 1 more"
    )


@pytest.mark.integration
@pytest.mark.parametrize(
    "form",
    [
        pytest.param({"$ref": "other.json#/form"}, id="in another file"),
        pytest.param({"$ref": "#/$defs/loose"}, id="with a broken part"),
    ],
)
def test_validate_when_a_form_cannot_be_compared_then_names_what_each_one_wants(
    tmp_path: Path, mocker: MockerFixture, form: dict[str, Any]
) -> None:
    other = needs("b", a={"type": "object"}, b=TEXT)
    mocker.patch(
        "mcp_json_yaml_toml.services.schema_validation.retrieve_linked_schema",
        return_value=Resource.from_contents(
            {"form": other}, default_specification=DRAFT202012
        ),
    )
    schema = {
        "$defs": {
            # jsonschema stops at the first, which fits
            "loose": needs(
                "b", a={"anyOf": [{"type": "object"}, {"$ref": "#/x-parts/broken"}]}
            )
        },
        "x-parts": {"broken": {"patternProperties": [1]}},
        "properties": {"v": {"anyOf": [needs(a=TEXT, d=TEXT), form]}},
    }

    message = validate(tmp_path, {"v": {"a": {"k": 1}, "d": "1"}}, schema)[
        "schema_message"
    ]

    assert message == (
        f"$.v: {CLOSEST}a: {{'k': 1}} is not of type 'string', or 'b' is a required property"
    )


@pytest.mark.integration
def test_validate_when_a_skipped_form_is_empty_or_too_deep_then_still_names_the_key(
    tmp_path: Path,
) -> None:
    value: Any = "x"
    for _ in range(100):
        value = {"n": value}
    skipped = {"allOf": [{"anyOf": [{"properties": {"n": {"$ref": "#/$defs/deep"}}}]}]}
    schema = {
        # jsonschema stops at the first, which fits
        "$defs": {"deep": {"anyOf": [{}, {"$ref": "#/x-empty"}, skipped]}},
        "x-empty": {"anyOf": []},
        "properties": {
            "v": {
                "anyOf": [
                    needs("a", v={"$ref": "#/$defs/deep"}),
                    needs("b", "c", v={"$ref": "#/$defs/deep"}),
                ]
            }
        },
    }

    message = validate(tmp_path, {"v": {"v": value}}, schema)["schema_message"]

    assert message == f"$.v: {CLOSEST}'a' is a required property"


@pytest.mark.integration
def test_validate_when_a_form_links_to_itself_then_still_names_what_is_missing(
    tmp_path: Path,
) -> None:
    link = {"$ref": "#/$defs/n"}
    schema = {
        "$defs": {"n": {"anyOf": [TEXT, link]}},
        "properties": {"v": {"anyOf": [needs("b", a=link), needs("c", "d", a=link)]}},
    }

    message = validate(tmp_path, {"v": {"a": "x"}}, schema)["schema_message"]

    assert message == f"$.v: {CLOSEST}'b' is a required property"


@pytest.mark.integration
def test_validate_when_two_rules_find_the_same_error_then_says_it_once(
    tmp_path: Path,
) -> None:
    ports = {"properties": {"port": {"type": "integer"}}}

    message = validate(tmp_path, {"port": "x"}, {**ports, "allOf": [ports]})[
        "schema_message"
    ]

    assert message == "$.port: 'x' is not of type 'integer'"


@pytest.mark.integration
@pytest.mark.parametrize("sure_first", [True, False])
def test_validate_when_a_form_repeats_a_sure_error_then_does_not_call_it_a_guess(
    tmp_path: Path, sure_first: bool
) -> None:
    rules = [("required", ["a"]), ("anyOf", [needs("a"), needs("b", "c")])]
    schema = dict(rules if sure_first else rules[::-1])

    message = validate(tmp_path, {}, schema)["schema_message"]

    assert message == "$: 'a' is a required property"


@pytest.mark.integration
def test_validate_when_one_option_has_several_errors_then_names_each(
    tmp_path: Path,
) -> None:
    numbers = {"type": "object", "additionalProperties": {"type": "integer"}}
    schema = {"properties": {"limits": {"oneOf": [{"type": "string"}, numbers]}}}

    message = validate(tmp_path, {"limits": {"cpu": "a", "ram": "b"}}, schema)[
        "schema_message"
    ]

    assert f"$.limits.cpu: {CLOSEST}'a' is not of type 'integer'" in message
    assert f"$.limits.ram: {CLOSEST}'b' is not of type 'integer'" in message


@pytest.mark.integration
@pytest.mark.parametrize("optional", [True, False])
@pytest.mark.parametrize(
    ("port", "place", "problem"),
    [
        ("80", "$.app.port", "'80' is not of type 'integer'"),
        (
            80,
            "$.app",
            "Unevaluated properties are not allowed ('extra' was unexpected)",
        ),
    ],
)
def test_validate_when_a_schema_extends_another_then_blames_only_the_mistake(
    tmp_path: Path, port: object, place: str, problem: str, optional: bool
) -> None:
    app: dict[str, Any] = {
        "type": "object",
        "allOf": [
            {"properties": {"image": {"type": "string"}, "port": {"type": "integer"}}}
        ],
        "unevaluatedProperties": False,
    }
    if optional:
        app = {"anyOf": [app, {"type": "null"}]}
    config = {"image": "web", "port": port} | ({"extra": 1} if port == 80 else {})

    message = validate(tmp_path, {"app": config}, {"properties": {"app": app}})[
        "schema_message"
    ]

    assert message == f"{place}: {CLOSEST if optional else ''}{problem}"


@pytest.mark.integration
@pytest.mark.parametrize(
    ("rules", "value", "problem"),
    [
        pytest.param(
            {"anyOf": [needs("b", "c", a={}), needs("d", d={})]},
            {"a": 1},
            f"$: {CLOSEST}'b' is a required property; "
            f"$: {CLOSEST}'c' is a required property",
            id="correct ones, after a mistake in a part of the schema",
        ),
        pytest.param(
            {"additionalProperties": TEXT},
            {"env": {"a": 1}, "host": "h"},
            "$.env: {'a': 1} is not of type 'string'",
            id="a correct one, after a mistake in the value of a key without a rule",
        ),
        *(
            pytest.param(
                rules | {"$defs": {"part": {"$dynamicAnchor": "part", **PART}}},
                {"a": 1},
                "$: 'b' is a required property",
                id=f"a correct one, after a mistake in {next(reversed(rules))}",
            )
            for rules in (
                {"if": {}, "then": PART},
                {"if": {"not": {}}, "else": PART},
                {"dependentSchemas": {"a": PART}},
                {"$dynamicRef": "#part"},
            )
        ),
        pytest.param(
            PART
            | {
                "$schema": "https://json-schema.org/draft/2019-09/schema",
                "$recursiveAnchor": True,
                "properties": {
                    "b": {},
                    "c": {"$recursiveRef": "#", "unevaluatedProperties": False},
                },
            },
            {"b": 1, "c": {"a": 1}},
            "$.c: 'b' is a required property",
            id="a correct one, after a mistake in a part behind a recursive link",
        ),
        pytest.param(
            {
                "$defs": {"part": {"$dynamicAnchor": "part", **needs(a=TEXT)}},
                "$dynamicRef": "#part",
            },
            {"a": 1, "extra": 2},
            "$: Unevaluated properties are not allowed ('extra' was unexpected); "
            "$.a: 1 is not of type 'string'",
            id="an unknown one beside a mistake behind a link",
        ),
        pytest.param(
            {"contains": INFO, "unevaluatedItems": False},
            ["inf"],
            "$: ['inf'] does not contain items matching the given schema",
            id="a list without the item that it must contain",
        ),
        pytest.param(
            needs("name", name={}),
            {"nme": 1},
            "$: 'name' is a required property; "
            "$: Unevaluated properties are not allowed ('nme' was unexpected)",
            id="an unknown one beside another mistake",
        ),
    ],
)
def test_validate_when_jsonschema_calls_keys_unexpected_then_names_only_wrong_ones(
    tmp_path: Path, rules: dict[str, Any], value: Any, problem: str
) -> None:
    schema = {**rules, "unevaluatedProperties": False}

    message = validate(tmp_path, value, schema)["schema_message"]

    assert message == problem


@pytest.mark.integration
@pytest.mark.parametrize(
    ("rules", "value", "problem"),
    [
        pytest.param(
            {"properties": {"build": False}},
            {"build": "."},
            "$.build: False schema does not allow '.'",
            id="a key",
        ),
        pytest.param(
            {"patternProperties": {"^b": False}},
            {"build": "."},
            "$.build: False schema does not allow '.'",
            id="a key by a pattern",
        ),
        pytest.param(
            {"prefixItems": [{}, False]},
            ["a", "b"],
            "$[1]: False schema does not allow 'b'",
            id="an item",
        ),
        pytest.param(
            {
                "$schema": "http://json-schema.org/draft-07/schema#",
                "properties": {"build": False},
            },
            {"build": "."},
            "$.build: False schema does not allow '.'",
            id="a key, in another draft",
        ),
    ],
)
def test_validate_when_a_schema_forbids_a_part_of_a_value_then_names_its_place(
    tmp_path: Path, rules: dict[str, Any], value: Any, problem: str
) -> None:
    message = validate(tmp_path, value, rules)["schema_message"]

    assert message == problem


@pytest.mark.integration
def test_validate_when_the_closest_form_forbids_a_key_then_does_not_blame_another_form(
    tmp_path: Path,
) -> None:
    image = {"properties": {"image": TEXT, "build": False}}
    schema = {"properties": {"v": {"anyOf": [image, needs("command")]}}}

    message = validate(tmp_path, {"v": {"image": "a", "build": "."}}, schema)[
        "schema_message"
    ]

    assert message == f"$.v.build: {CLOSEST}False schema does not allow '.'"


@pytest.mark.integration
def test_validate_when_a_condition_says_which_form_is_meant_then_blames_no_other_form(
    tmp_path: Path,
) -> None:
    def kind(name: str, *keys: str) -> dict[str, Any]:
        is_meant = {"properties": {"type": {"const": name}}}
        return {"if": is_meant, "then": {"required": [*keys]}, "else": False}

    schema = {"oneOf": [kind("command", "id"), kind("panel", "id", "label")]}

    message = validate(tmp_path, {"type": "panel"}, schema)["schema_message"]

    assert "'label' is a required property" in message
    assert "False schema" not in message


@pytest.mark.integration
def test_validate_when_forms_forbid_the_keys_of_each_other_then_names_the_extra_key(
    tmp_path: Path,
) -> None:
    run = needs("run", run=TEXT, shell=TEXT, uses=False)
    uses = needs("uses", uses=TEXT, run=False, shell=False, env=False)
    step = {"run": "make", "shell": "bash", "env": {}, "uses": "actions/checkout@v6"}

    message = validate(tmp_path, step, {"oneOf": [uses, run]})["schema_message"]

    assert message == (
        f"$.uses: {CLOSEST}False schema does not allow 'actions/checkout@v6'"
    )


@pytest.mark.integration
def test_validate_when_a_form_allows_a_key_but_not_what_is_in_it_then_keeps_the_form(
    tmp_path: Path,
) -> None:
    build = {"properties": {"image": TEXT}, "dependentSchemas": {"image": False}}
    schema = {"anyOf": [{"properties": {"build": build}}, needs("command")]}

    message = validate(tmp_path, {"build": {"image": "a"}}, schema)["schema_message"]

    assert message == (
        f"$.build: {CLOSEST}False schema does not allow {{'image': 'a'}}"
    )


@pytest.mark.integration
@pytest.mark.parametrize("turn", [1, -1], ids=["in order", "turned"])
def test_validate_when_forms_share_a_part_then_their_order_changes_nothing(
    tmp_path: Path, turn: int
) -> None:
    shared = {"$ref": "#/$defs/shared"}
    ref = {"properties": {"with": {"properties": {"ref": False}}}}
    names = needs("name", name=TEXT, uses=TEXT)
    schema = {
        "$defs": {"shared": {"properties": {"with": {"properties": {"ref": TEXT}}}}},
        "oneOf": [{"allOf": [shared], **ref}, {"allOf": [shared], **names}][::turn],
    }

    message = validate(tmp_path, {"with": {"ref": "a"}}, schema)["schema_message"]

    assert message == f"$: {CLOSEST}'name' is a required property"


@pytest.mark.integration
def test_validate_when_an_option_allows_nothing_then_names_the_cause_in_the_other(
    tmp_path: Path,
) -> None:
    schema = {"items": {"anyOf": [False, {"items": {"type": "string"}}]}}

    message = validate(tmp_path, [[42]], schema)["schema_message"]

    assert message == "$[0][0]: 42 is not of type 'string'"


@pytest.mark.integration
def test_validate_when_no_option_allows_anything_then_names_the_value(
    tmp_path: Path,
) -> None:
    message = validate(tmp_path, [42], {"items": {"anyOf": [False, False]}})[
        "schema_message"
    ]

    assert message == "$[0]: 42 is not valid under any of the given schemas"


@pytest.mark.integration
def test_validate_when_a_value_is_long_then_still_names_the_broken_rule(
    tmp_path: Path,
) -> None:
    options = "|".join(f"option{number}" for number in range(100))
    schema = {"items": {"pattern": f"^({options})$"}}

    message = validate(tmp_path, ["x" * 400], schema)["schema_message"]

    assert "does not match '^(option0|" in message
    assert len(message) < 1000


@pytest.mark.integration
def test_validate_when_the_allowed_values_are_many_then_the_message_stays_short(
    tmp_path: Path,
) -> None:
    schema = {"items": {"enum": [f"R{number}" for number in range(5000)]}}

    message = validate(tmp_path, ["R1", "TCH"], schema)["schema_message"]

    assert "$[1]: 'TCH' is not one of ['R0', 'R1'" in message
    assert len(message) < 1000


@pytest.mark.integration
@pytest.mark.parametrize("value", ["inf", "nan", "0b11", "18446744073709551616"])
def test_validate_when_yq_cannot_read_a_toml_value_then_the_file_still_parses(
    tmp_path: Path, value: str
) -> None:
    config = tmp_path / "app.toml"
    config.write_text(f"x = {value}\n", encoding="utf-8")

    assert data_schema("validate", str(config))["parses"]


# A table that a key earlier in the file filled, a form feed, and a lone return
BROKEN_TOML = [
    pytest.param(b"a.b = 1\n[a.c]\nx = 0\n[a]\ny = 0\n", "twice", id="table-twice"),
    pytest.param(
        b"a.b = 80\n[a.c]\nx = 0\n[a.b]\ny = 0\n", "overwrite", id="key-twice"
    ),
    pytest.param(b"a = 1\x0c\n", "line 1", id="form-feed"),
    pytest.param(b"a = 1\rb = 2\n", "line 1", id="lone-return"),
]


@pytest.mark.integration
@pytest.mark.parametrize(("content", "expected"), BROKEN_TOML)
def test_validate_when_toml_is_broken_then_it_does_not_parse(
    tmp_path: Path, content: bytes, expected: str
) -> None:
    """tomlkit reads TOML that no other program does, so tomllib judges the text."""
    config = tmp_path / "app.toml"
    config.write_bytes(content)
    rules = tmp_path / "rules.json"
    rules.write_text(json.dumps({"type": "object"}), encoding="utf-8")

    result = data_schema("validate", str(config), schema_path=str(rules))

    assert result["parses"] is False
    assert expected in result["parse_error"]
    assert result["schema_check"] == "not checked"


@pytest.mark.integration
@pytest.mark.parametrize("name", ["app.toml", "app.json", "app.yaml"])
def test_validate_when_a_file_is_not_utf_8_then_it_does_not_parse(
    tmp_path: Path, name: str
) -> None:
    config = tmp_path / name
    config.write_bytes(
        b'{"name": "caf\xe9"}\n' if "json" in name else b'name = "caf\xe9"'
    )

    result = data_schema("validate", str(config))

    assert result["parses"] is False
    assert result["schema_check"] == "not checked"


@pytest.mark.integration
def test_validate_when_tomllib_stops_at_toml_1_0_then_only_syntax_is_its_word(
    tmp_path: Path, mocker: MockerFixture
) -> None:
    """Python reads TOML 1.1 from 3.15. Before that, a 1.1 file is not broken."""
    mocker.patch("mcp_json_yaml_toml.toml_utils.reads_toml_1_1", return_value=False)
    config = tmp_path / "app.toml"

    config.write_bytes(b"a = {b = 1,}\nc = 07:32\n")
    assert data_schema("validate", str(config))["parses"] is True
    config.write_bytes(b"a.b = 1\n[a.c]\nx = 0\n[a]\ny = 0\n")
    assert data_schema("validate", str(config))["parses"] is False
