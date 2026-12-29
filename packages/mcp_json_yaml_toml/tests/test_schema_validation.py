"""Tests for schema validation through the ``data_schema`` tool."""

from __future__ import annotations

import json
import os
import sys
import threading
import time
from pathlib import Path
from typing import TYPE_CHECKING, Any, Literal

import httpx
import pytest
from fastmcp.exceptions import ToolError

from mcp_json_yaml_toml.backends.base import YQBinaryNotFoundError
from mcp_json_yaml_toml.schemas import SchemaManager
from mcp_json_yaml_toml.schemas.loading import narrowest_matches
from mcp_json_yaml_toml.schemas.models import SchemaInfo
from mcp_json_yaml_toml.server import data, data_schema

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator

    from pytest_mock import MockerFixture


def answer_http(
    mocker: MockerFixture, respond: Callable[[str], httpx.Response]
) -> None:
    """Answer every HTTP request with the response for its URL."""
    mocker.patch(
        "httpx.HTTPTransport.handle_request",
        side_effect=lambda request: respond(str(request.url)),
    )


def refuse_connection(url: str) -> httpx.Response:
    raise httpx.ConnectError(f"offline: {url}")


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

    assert result["overall_valid"] is False
    assert "$.name: 1 is not of type 'string'" in result["schema_message"]
    assert "$.server.port: 'x' is not of type 'integer'" in result["schema_message"]
    assert "$: 'version' is a required property" in result["schema_message"]


@pytest.mark.integration
@pytest.mark.parametrize(
    ("schema", "message"),
    [
        ({"$ref": "#"}, "references itself"),
        ({"$ref": "#/$defs/missing"}, "Cannot resolve schema reference"),
        ({"type": "nope"}, "Invalid schema"),
        ([], "is not a schema"),
        (False, "should not be valid"),
    ],
    ids=["endless-reference", "missing-reference", "bad-type", "list", "false"],
)
def test_validate_when_schema_is_unusable_then_reports_why(
    tmp_path: Path, schema: Any, message: str
) -> None:
    """A broken schema gives a failed validation with a reason, not a crash."""
    result = validate(tmp_path, {"a": 1}, schema)

    assert result["overall_valid"] is False
    assert message in result["schema_message"]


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

    assert result["overall_valid"] is is_valid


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
        schema = manager.get_schema_for_file(config)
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
    schema_path = manager.get_schema_path_for_file(config)

    assert manager.get_schema_for_file(config) == {"title": "ok"}
    # Edits are validated through the path, and skip validation without one
    assert schema_path is not None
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

    schema_path = SchemaManager(tmp_path / "cache").get_schema_path_for_file(config)

    assert schema_path is not None
    assert schema_path.parent == tmp_path / "cache"


@pytest.mark.integration
def test_ide_index_when_extension_installed_later_then_finds_its_schema(
    tmp_path: Path, mocker: MockerFixture
) -> None:
    """The saved index is rebuilt after an extension is installed."""
    extensions = tmp_path / "extensions"
    extensions.mkdir()
    module = "mcp_json_yaml_toml.schemas.ide_cache"
    mocker.patch(f"{module}.expand_ide_patterns", return_value=[extensions])
    mocker.patch(
        f"{module}.get_ide_schema_index_path", return_value=tmp_path / "index.json"
    )
    config = tmp_path / "tool.config.json"
    before = SchemaManager(cache_dir=tmp_path / "cache").ide_provider
    assert before.lookup_schemas(config) == []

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

    assert [s.name for s in after.lookup_schemas(config)] == ["acme.tool"]


@pytest.fixture
def schemas_unavailable(mocker: MockerFixture) -> None:
    answer_http(mocker, refuse_connection)
    mocker.patch(
        "mcp_json_yaml_toml.schemas.manager.get_ide_schema_locations", return_value=[]
    )


@pytest.mark.integration
@pytest.mark.usefixtures("schemas_unavailable")
@pytest.mark.parametrize("operation", ["set", "delete"])
@pytest.mark.parametrize(
    ("name", "content"),
    [
        ("app.json", '{"$schema": "https://unavailable.example/a.json", "port": 1}'),
        ("app.yaml", "$schema: https://unavailable.example/a.json\nport: 1\n"),
        ("app.toml", '"$schema" = "https://unavailable.example/a.json"\nport = 1\n'),
    ],
)
def test_edit_when_schema_is_unavailable_then_says_it_was_not_validated(
    tmp_path: Path, name: str, content: str, operation: Literal["set", "delete"]
) -> None:
    """The edit goes through, but does not look like a validated one."""
    source = tmp_path / name
    source.write_text(content, encoding="utf-8")
    value = "2" if operation == "set" else None

    result = data(str(source), operation, key_path="port", value=value)

    assert result["success"] is True
    assert "Not validated" in result["message"]
    assert "https://unavailable.example/a.json" in result["message"]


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

    assert result["schema_validated"] is False
    assert "https://unavailable.example/a.json" in result["schema_message"]


@pytest.mark.integration
@pytest.mark.parametrize("body", [b"<html>login</html>", b"", b"\xff\xfe"])
def test_edit_when_schema_server_answers_without_json_then_edits(
    tmp_path: Path, mocker: MockerFixture, body: bytes
) -> None:
    """A login page in place of the schema and the catalog does not block an edit."""
    answer_http(mocker, lambda _url: httpx.Response(200, content=body))
    mocker.patch(
        "mcp_json_yaml_toml.schemas.manager.get_ide_schema_locations", return_value=[]
    )
    with_schema = tmp_path / "app.json"
    with_schema.write_text('{"$schema": "https://portal.example/a.json", "port": 1}')
    plain = tmp_path / "plain.json"
    plain.write_text('{"port": 1}')

    result = data(str(with_schema), "set", key_path="port", value="2")
    data(str(plain), "set", key_path="port", value="2")

    assert "Not validated" in result["message"]
    assert json.loads(with_schema.read_text())["port"] == 2
    assert json.loads(plain.read_text()) == {"port": 2}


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
    assert manager.get_schema_for_file(config) is None

    manager.add_custom_catalog(
        "acme", str(write_catalog(tmp_path, name="acme", file_match="acme.yaml"))
    )

    assert manager.get_schema_for_file(config) == {"required": ["port"]}
    restarted = SchemaManager(cache_dir=tmp_path / "cache")
    assert restarted.get_schema_for_file(config) == {"required": ["port"]}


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
    in_folder = manager.get_schema_info_for_file(config)
    monkeypatch.chdir(tmp_path)
    relative = manager.get_schema_info_for_file(config.relative_to(tmp_path))

    assert (in_folder is not None) is applies
    assert (relative is not None) is applies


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
        info = manager.get_schema_info_for_file(tmp_path / "acme.yaml")
        assert info is not None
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

    info = manager.get_schema_info_for_file(tmp_path / "acme.yaml")

    assert info is not None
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

    assert data_schema("validate", file_path=str(config))["overall_valid"] is False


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
def test_custom_catalog_when_path_is_relative_then_works_from_another_folder(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    catalog = write_catalog(tmp_path, name="acme", file_match="acme.yaml")
    manager = SchemaManager(cache_dir=tmp_path / "cache")
    monkeypatch.chdir(tmp_path)
    manager.add_custom_catalog("acme", catalog.name)
    (tmp_path / "elsewhere").mkdir()
    monkeypatch.chdir(tmp_path / "elsewhere")

    info = manager.get_schema_info_for_file(tmp_path / "acme.yaml")

    assert info is not None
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

    assert manager.get_schema_for_file(config) == {"required": ["port"]}
    assert manager.get_schema_path_for_file(config) == schema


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
    mocker.patch("mcp_json_yaml_toml.tools.data.schema_manager", manager)
    config = tmp_path / "app.yaml"
    config.write_text("host: a\n", encoding="utf-8")

    response = data_schema("add_catalog", name="mine", uri=uri)
    data(str(config), "set", key_path="host", value="b", value_type="string")

    assert "could not be loaded" in response["message"]
    assert config.read_text(encoding="utf-8") == "host: b\n"


@pytest.mark.integration
@pytest.mark.usefixtures("schemas_unavailable")
def test_associated_schema_when_url_is_bad_then_the_file_can_still_be_edited(
    tmp_path: Path, mocker: MockerFixture
) -> None:
    manager = SchemaManager(cache_dir=tmp_path / "cache")
    mocker.patch("mcp_json_yaml_toml.tools.data.schema_manager", manager)
    config = tmp_path / "app.yaml"
    config.write_text("host: a\n", encoding="utf-8")
    manager.add_file_association(config, "https://[acme.example/schema.json")

    response = data(str(config), "set", key_path="host", value="b", value_type="string")

    assert response["success"] is True
    assert config.read_text(encoding="utf-8") == "host: b\n"


def edit_with_schema(
    tmp_path: Path, mocker: MockerFixture, schema_url: str, content: str, value: str
) -> Any:
    """Set ``port`` in a file that is associated with a schema."""
    manager = SchemaManager(cache_dir=tmp_path / "cache")
    mocker.patch("mcp_json_yaml_toml.tools.data.schema_manager", manager)
    config = tmp_path / "app.yaml"
    config.write_text(content, encoding="utf-8")
    manager.add_file_association(config, schema_url)
    return data(str(config), "set", key_path="port", value=value)


@pytest.mark.integration
@pytest.mark.parametrize(
    ("name", "schema", "reason"),
    [
        ("a.json", '{"properties": {"port": {"pattern": "(?<n>a)"}}}', "regex"),
        ("a.json", '{"$ref": "missing.json"}', "missing.json"),
        ("a.json", '{"$ref": "#"}', "references itself"),
        ("a.json", "[]", "is not a schema"),
        ("a.json", "{", "a.json"),
        ("a.jsonschema", "{}", ".jsonschema"),
        (f"{'a' * 300}.json", None, "Failed to load schema"),
    ],
    ids=["regex", "dead-ref", "endless-ref", "list", "not-json", "extension", "file"],
)
def test_edit_when_schema_cannot_be_used_then_edits_and_says_why(
    tmp_path: Path, mocker: MockerFixture, name: str, schema: str | None, reason: str
) -> None:
    schema_file = tmp_path / name
    if schema is not None:
        schema_file.write_text(schema, encoding="utf-8")

    result = edit_with_schema(tmp_path, mocker, schema_file.as_uri(), "port: 1\n", "2")

    assert (tmp_path / "app.yaml").read_text(encoding="utf-8") == "port: 2\n"
    assert "Not validated" in result["message"]
    assert reason in result["message"]


@pytest.mark.integration
@pytest.mark.parametrize(
    "linked", [{"pattern": "(?<n>a)"}, {"type": "nope"}], ids=["regex", "type"]
)
def test_edit_when_a_linked_schema_cannot_be_used_then_edits_and_says_why(
    tmp_path: Path, mocker: MockerFixture, linked: dict[str, str]
) -> None:
    answer_http(mocker, lambda _url: httpx.Response(200, json=linked))
    schema_file = tmp_path / "a.json"
    schema_file.write_text(
        '{"properties": {"port": {"$ref": "https://a.example/port.json"}}}', "utf-8"
    )

    result = edit_with_schema(
        tmp_path, mocker, schema_file.as_uri(), "port: a\n", '"b"'
    )

    assert (tmp_path / "app.yaml").read_text(encoding="utf-8") == "port: b\n"
    assert "Not validated" in result["message"]


@pytest.mark.integration
def test_edit_when_one_document_breaks_the_schema_then_a_dead_link_does_not_hide_it(
    tmp_path: Path, mocker: MockerFixture
) -> None:
    schema_file = tmp_path / "a.json"
    schema_file.write_text(
        '{"properties": {"port": {"type": "integer"}, "x": {"$ref": "missing.json"}}}',
        "utf-8",
    )
    content = "port: 1\n---\nx: 1\n"

    with pytest.raises(ToolError, match="Schema validation failed"):
        edit_with_schema(tmp_path, mocker, schema_file.as_uri(), content, '"text"')

    assert (tmp_path / "app.yaml").read_text(encoding="utf-8") == content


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
def test_edit_when_schema_cannot_be_downloaded_then_says_why(
    tmp_path: Path,
    mocker: MockerFixture,
    answer: httpx.Response | httpx.HTTPError,
    reason: str,
) -> None:
    mocker.patch("httpx.HTTPTransport.handle_request", side_effect=[answer])

    result = edit_with_schema(
        tmp_path, mocker, "https://a.example/s.json", "port: 1\n", "2"
    )

    assert "https://a.example/s.json" in result["message"]
    assert reason in result["message"]


@pytest.mark.integration
def test_edit_when_schema_was_replaced_as_the_warning_says_then_is_checked(
    tmp_path: Path, mocker: MockerFixture
) -> None:
    """The way out that the warning names does work."""
    mocker.patch(
        "httpx.HTTPTransport.handle_request", side_effect=httpx.ConnectError("offline")
    )
    result = edit_with_schema(
        tmp_path, mocker, "https://a.example/s.json", "port: 1\n", "2"
    )
    assert 'action="associate"' in result["message"]
    replacement = tmp_path / "replacement.json"
    replacement.write_text('{"properties": {"port": {"type": "integer"}}}', "utf-8")

    with pytest.raises(ToolError, match=r"\$\.port"):
        edit_with_schema(tmp_path, mocker, replacement.as_uri(), "port: 1\n", '"text"')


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

    assert result["overall_valid"] is False
    assert "missing.json" in result["schema_message"]
    assert 'action="associate"' in result["schema_message"]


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
        manager.get_schema_info_for_file(tmp_path / "app.yaml")
    assert requested.count(uri) == 1

    manager.add_custom_catalog("mine", uri)
    manager.get_schema_info_for_file(tmp_path / "app.yaml")
    assert requested.count(uri) == 2


@pytest.mark.integration
def test_catalog_when_it_holds_a_huge_integer_then_still_applies(
    tmp_path: Path, mocker: MockerFixture
) -> None:
    catalog = write_catalog(tmp_path, name="acme", file_match="acme.yaml")
    content = json.loads(catalog.read_text(encoding="utf-8"))
    content["version"] = 2**70
    answer_http(mocker, lambda _url: httpx.Response(200, json=content))
    manager = SchemaManager(cache_dir=tmp_path / "cache")
    manager.add_custom_catalog("mine", "https://acme.example/catalog.json")

    info = manager.get_schema_info_for_file(tmp_path / "acme.yaml")

    assert info is not None
    assert info.name == "acme"


@pytest.fixture
def catalog_tools(tmp_path: Path, mocker: MockerFixture) -> None:
    """Give the tools a schema manager with no catalogs."""
    manager = SchemaManager(cache_dir=tmp_path / "cache")
    mocker.patch("mcp_json_yaml_toml.tools.schema.schema_manager", manager)
    mocker.patch("mcp_json_yaml_toml.tools.data.schema_manager", manager)
    mocker.patch(
        "mcp_json_yaml_toml.schemas.manager.get_ide_schema_locations", return_value=[]
    )


def edit_host(directory: Path, name: str) -> dict[str, Any]:
    config = directory / name
    config.write_text("host: a\n", encoding="utf-8")
    response: Any = data(
        str(config), "set", key_path="host", value="b", value_type="string"
    )
    return response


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
    with pytest.raises(ToolError, match="'port' is a required property"):
        edit_host(tmp_path, "other.yaml")

    del bodies[0]
    data_schema("add_catalog", name="mine", uri=uri)

    assert edit_host(tmp_path, "other.yaml")["success"] is True
    with pytest.raises(ToolError, match="'port' is a required property"):
        edit_host(tmp_path, "acme.yaml")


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
    assert edit_host(tmp_path, "app.yaml")["success"] is True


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
    assert edit_host(tmp_path, "app.yaml")["success"] is True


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

    info = manager.get_schema_info_for_file(tmp_path / "acme.yaml")

    assert info is not None
    assert info.name == "acme"


@pytest.mark.integration
@pytest.mark.usefixtures("schemas_unavailable", "catalog_tools")
def test_custom_catalog_when_its_schema_file_is_missing_then_the_edit_says_so(
    tmp_path: Path,
) -> None:
    catalog = write_catalog(tmp_path, name="acme", file_match="acme.yaml")
    (tmp_path / "acme.schema.json").unlink()
    data_schema("add_catalog", name="mine", uri=str(catalog))

    response = edit_host(tmp_path, "acme.yaml")

    assert response["success"] is True
    assert "does not exist" in response["message"]


@pytest.mark.integration
@pytest.mark.usefixtures("schemas_unavailable", "catalog_tools")
@pytest.mark.skipif(sys.platform == "win32", reason="Windows has no named pipes")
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
def test_edit_when_file_is_deeper_than_a_value_may_be_then_applies_its_schema(
    tmp_path: Path,
) -> None:
    schema = tmp_path / "app.schema.json"
    schema.write_text('{"properties": {"port": {"type": "integer"}}}', "utf-8")
    config = tmp_path / "app.json"
    config.write_text(
        f'{{"$schema": "{schema.as_uri()}", "port": 1, "v": {"[" * 400 + "]" * 400}}}',
        encoding="utf-8",
    )

    with pytest.raises(ToolError, match=r"\$\.port"):
        data(str(config), "set", key_path="port", value='"text"')

    data(str(config), "set", key_path="port", value="2")
    assert '"port": 2' in config.read_text(encoding="utf-8")


@pytest.mark.integration
@pytest.mark.parametrize("cache_is_writable", [True, False])
def test_edit_when_downloaded_schema_is_not_json_then_says_it_was_not_validated(
    tmp_path: Path, mocker: MockerFixture, *, cache_is_writable: bool
) -> None:
    answer_http(mocker, lambda _url: httpx.Response(200, content=b'{"maximum": NaN}'))
    cache = tmp_path / "cache"
    if not cache_is_writable:
        cache.touch()
    mocker.patch(
        "mcp_json_yaml_toml.tools.data.schema_manager", SchemaManager(cache_dir=cache)
    )
    config = tmp_path / "app.json"
    config.write_text('{"$schema": "https://a.example/s.json", "a": 1}', "utf-8")

    result = data(str(config), "set", key_path="a", value="4")

    assert "Not validated" in result["message"]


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

    assert result["overall_valid"] is False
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

    assert [document["valid"] for document in result["document_results"]] == [
        True,
        False,
    ]
    assert "missing.json" in result["document_results"][1]["message"]


@pytest.mark.integration
@pytest.mark.parametrize("days_old", [0, 365])
def test_edit_when_cached_schema_cannot_be_read_then_is_still_made(
    tmp_path: Path, mocker: MockerFixture, days_old: int
) -> None:
    answer_http(mocker, refuse_connection)
    url = "https://a.example/s.json"
    manager = SchemaManager(cache_dir=tmp_path / "cache")
    mocker.patch("mcp_json_yaml_toml.tools.data.schema_manager", manager)
    unreadable = manager.get_cache_path_for_url(url)
    unreadable.mkdir(parents=True)
    changed = time.time() - days_old * 86400
    os.utime(unreadable, (changed, changed))
    config = tmp_path / "app.json"
    config.write_text(json.dumps({"$schema": url, "port": 1}), encoding="utf-8")

    result = data(str(config), "set", key_path="port", value="2")

    assert "Not validated" in result["message"]
    assert json.loads(config.read_bytes())["port"] == 2


DEAD_LINK_AFTER_PORT = """{
    "required": ["port"],
    "properties": {"port": {"type": "integer"}, "tool": {"$ref": "missing.json"}}
}"""


@pytest.mark.integration
@pytest.mark.parametrize("extension", ["yaml", "json", "toml"])
def test_edit_when_part_of_schema_is_unusable_then_still_refuses_a_known_error(
    tmp_path: Path, mocker: MockerFixture, extension: str
) -> None:
    manager = SchemaManager(cache_dir=tmp_path / "cache")
    mocker.patch("mcp_json_yaml_toml.tools.data.schema_manager", manager)
    schema = tmp_path / "s.json"
    schema.write_text(DEAD_LINK_AFTER_PORT, encoding="utf-8")
    config = tmp_path / f"app.{extension}"
    content = {
        "yaml": "port: 1\ntool: 1\n",
        "json": '{"port": 1, "tool": 1}',
        "toml": "port = 1\ntool = 1\n",
    }[extension]
    config.write_text(content, encoding="utf-8")
    manager.add_file_association(config, schema.as_uri())

    with pytest.raises(ToolError, match=r"\$\.port: 'text' is not of type 'integer'"):
        data(str(config), "set", key_path="port", value='"text"')
    with pytest.raises(ToolError, match="'port' is a required property"):
        data(str(config), "delete", key_path="port")
    assert config.read_text(encoding="utf-8") == content

    result = data(str(config), "set", key_path="port", value="2")
    assert "missing.json" in result["message"]


@pytest.mark.integration
def test_edit_when_yq_is_missing_then_does_not_blame_the_schema(
    tmp_path: Path, mocker: MockerFixture
) -> None:
    """A TOML edit needs no yq, but the check of its schema does."""
    manager = SchemaManager(cache_dir=tmp_path / "cache")
    mocker.patch("mcp_json_yaml_toml.tools.data.schema_manager", manager)
    mocker.patch(
        "mcp_json_yaml_toml.backends.yq_process.get_yq_binary_path",
        side_effect=YQBinaryNotFoundError("yq binary not found"),
    )
    schema = tmp_path / "s.json"
    schema.write_text('{"properties": {"port": {"type": "integer"}}}', "utf-8")
    config = tmp_path / "app.toml"
    config.write_text("port = 1\n", encoding="utf-8")
    manager.add_file_association(config, schema.as_uri())

    with pytest.raises(ToolError, match="yq binary not found") as error:
        data(str(config), "set", key_path="port", value='"text"')

    assert "associate" not in str(error.value)
    assert config.read_text(encoding="utf-8") == "port = 1\n"


@pytest.mark.integration
def test_edit_when_cached_schema_is_damaged_then_downloads_it_again(
    tmp_path: Path, mocker: MockerFixture
) -> None:
    answer_http(
        mocker,
        lambda _url: httpx.Response(
            200, json={"properties": {"n": {"type": "string"}}}
        ),
    )
    manager = SchemaManager(cache_dir=tmp_path / "cache")
    mocker.patch("mcp_json_yaml_toml.tools.data.schema_manager", manager)
    url = "https://a.example/s.json"
    damaged = manager.get_cache_path_for_url(url)
    damaged.parent.mkdir()
    damaged.write_text('{"prop', encoding="utf-8")
    config = tmp_path / "app.json"
    config.write_text(json.dumps({"$schema": url, "n": "a"}), encoding="utf-8")

    with pytest.raises(ToolError, match=r"\$\.n"):
        data(str(config), "set", key_path="n", value="1")


@pytest.mark.integration
@pytest.mark.parametrize(
    "linked", ["[]", '{"multipleOf": 0}', '{"anyOf": {"a": {}}}', '{"$ref": 7}']
)
def test_edit_when_linked_schema_is_malformed_then_edits_and_warns(
    tmp_path: Path, mocker: MockerFixture, linked: str
) -> None:
    answer_http(mocker, lambda _url: httpx.Response(200, text=linked))
    schema = tmp_path / "s.json"
    schema.write_text(
        '{"properties": {"port": {"$ref": "https://a.example/linked.json"}}}', "utf-8"
    )

    result = edit_with_schema(tmp_path, mocker, schema.as_uri(), "port: 1\n", "2")

    assert "Not validated" in result["message"]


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
    assert each["overall_valid"] is False
    assert all("missing.json" in d["message"] for d in each["document_results"])


@pytest.fixture
def shared_name(tmp_path: Path, mocker: MockerFixture) -> tuple[Path, dict[str, str]]:
    """Make a manifest.json that two schemas claim, and a third by its folder."""
    schemas = {
        "browser": ("manifest.json", '{"properties": {"v": {"type": "integer"}}}'),
        "server": ("manifest.json", '{"properties": {"v": {"type": "string"}}}'),
        "home": ("**/parts/*/manifest.json", '{"required": ["domain"]}'),
    }
    entries = []
    urls = {}
    for name, (pattern, schema) in schemas.items():
        path = tmp_path / f"{name}.schema.json"
        path.write_text(schema, encoding="utf-8")
        urls[name] = path.as_uri()
        entries.append({
            "name": name,
            "description": f"A {name} manifest",
            "url": urls[name],
            "fileMatch": [pattern],
        })
    catalog = tmp_path / "catalog.json"
    catalog.write_text(json.dumps({"schemas": entries}), encoding="utf-8")
    manager = SchemaManager(cache_dir=tmp_path / "cache")
    manager.add_custom_catalog("mine", catalog.as_uri())
    for tool in ("data", "schema"):
        mocker.patch(f"mcp_json_yaml_toml.tools.{tool}.schema_manager", manager)
    config = tmp_path / "manifest.json"
    config.write_text('{"v": 1}', encoding="utf-8")
    return config, urls


@pytest.mark.integration
@pytest.mark.usefixtures("schemas_unavailable")
def test_edit_when_schemas_share_a_file_name_then_lists_them_without_a_check(
    shared_name: tuple[Path, dict[str, str]],
) -> None:
    config, urls = shared_name

    edited = data(str(config), "set", key_path="v", value="[]")
    read = data(str(config), "get", key_path="v")
    validated = data_schema("validate", file_path=str(config))
    schema = data(str(config), "get", data_type="schema")

    assert json.loads(config.read_text()) == {"v": []}
    assert "Not validated: 2 schemas" in edited["message"]
    assert edited["schema_info"] is None
    assert not validated["schema_validated"]
    assert not schema["success"]
    for response in (edited, read, validated, schema):
        assert [
            (candidate.name, candidate.url, candidate.description)
            for candidate in response["schema_candidates"]
        ] == [
            ("browser", urls["browser"], "A browser manifest"),
            ("server", urls["server"], "A server manifest"),
        ]


@pytest.mark.integration
@pytest.mark.usefixtures("schemas_unavailable")
def test_schema_url_when_given_in_a_call_then_only_that_call_uses_it(
    shared_name: tuple[Path, dict[str, str]],
) -> None:
    config, urls = shared_name

    with pytest.raises(ToolError, match="is not of type 'integer'"):
        data(str(config), "set", key_path="v", value='"a"', schema_url=urls["browser"])
    validated = data_schema(
        "validate", file_path=str(config), schema_url=urls["server"]
    )
    skipped = data(str(config), "set", key_path="v", value='"b"', schema_url="none")

    assert "is not of type 'string'" in validated["schema_message"]
    assert skipped["message"] is None
    assert data(str(config), "get", key_path="v")["schema_candidates"]


@pytest.mark.integration
@pytest.mark.usefixtures("schemas_unavailable")
def test_associate_when_schemas_share_a_file_name_then_the_choice_is_kept(
    shared_name: tuple[Path, dict[str, str]],
) -> None:
    config, urls = shared_name

    data_schema("associate", file_path=str(config), schema_url=urls["browser"])
    with pytest.raises(ToolError, match="is not of type 'integer'"):
        data(str(config), "set", key_path="v", value='"a"')
    data_schema("associate", file_path=str(config), schema_url="none")
    edited = data(str(config), "set", key_path="v", value='"a"')

    assert edited["message"] is None
    assert edited["schema_candidates"] is None


@pytest.mark.integration
@pytest.mark.usefixtures("schemas_unavailable")
def test_schema_when_a_pattern_names_the_folder_too_then_it_wins(
    shared_name: tuple[Path, dict[str, str]],
) -> None:
    config, _ = shared_name
    part = config.parent / "parts" / "lamp" / "manifest.json"
    part.parent.mkdir(parents=True)
    part.write_text('{"domain": "lamp"}', encoding="utf-8")

    with pytest.raises(ToolError, match="'domain' is a required property"):
        data(str(part), "delete", key_path="domain")


@pytest.fixture
def claimed_name(
    tmp_path: Path, mocker: MockerFixture, schemas_unavailable: None
) -> Path:
    """Name a project.json, a file name that one schema of Schema Store claims."""
    catalog = write_catalog(tmp_path, name="acme", file_match="project.json")
    answer_http(mocker, lambda _url: httpx.Response(200, content=catalog.read_bytes()))
    manager = SchemaManager(cache_dir=tmp_path / "cache")
    for tool in ("data", "schema"):
        mocker.patch(f"mcp_json_yaml_toml.tools.{tool}.schema_manager", manager)
    return tmp_path / "project.json"


@pytest.mark.integration
def test_edit_when_the_file_never_fit_a_guessed_schema_then_it_is_not_blocked(
    claimed_name: Path,
) -> None:
    claimed_name.write_text('{"host": "a"}', encoding="utf-8")

    edited = data(str(claimed_name), "set", key_path="host", value='"b"')

    assert json.loads(claimed_name.read_text(encoding="utf-8")) == {"host": "b"}
    assert "Not validated: the file did not fit its schema" in edited["message"]
    assert "'port' is a required property" in edited["message"]
    assert 'The schema is "acme"' in edited["message"]


@pytest.mark.integration
def test_edit_when_it_breaks_a_guessed_schema_then_the_error_says_how_to_go_on(
    claimed_name: Path,
) -> None:
    claimed_name.write_text('{"port": 1, "host": "a"}', encoding="utf-8")

    edited = data(str(claimed_name), "set", key_path="host", value='"b"')
    with pytest.raises(ToolError) as refused:
        data(str(claimed_name), "delete", key_path="port")
    data(str(claimed_name), "delete", key_path="port", schema_url="none")
    validated = data_schema("validate", file_path=str(claimed_name))

    assert 'the schema "acme", found by the file name' in edited["message"]
    for text in (str(refused.value), validated["schema_message"]):
        assert "'port' is a required property" in text
        assert 'The schema is "acme"' in text
        assert '"none" if it has no schema' in text


@pytest.mark.integration
def test_edit_when_the_file_never_fit_a_chosen_schema_then_it_is_refused(
    claimed_name: Path,
) -> None:
    claimed_name.write_text('{"host": "a"}', encoding="utf-8")
    schema = (claimed_name.parent / "acme.schema.json").as_uri()

    data_schema("associate", file_path=str(claimed_name), schema_url=schema)

    with pytest.raises(ToolError, match="'port' is a required property"):
        data(str(claimed_name), "set", key_path="host", value='"b"')


@pytest.mark.parametrize(
    ("patterns", "expected"),
    [
        (["*.json", "app.json"], ["app.json"]),
        (["*.yaml", "*.flow.json", "*.json"], ["*.flow.json"]),
        (["**/bin/**.json", "app.json"], ["**/bin/**.json", "app.json"]),
        (["app.json", "**/app.json"], ["app.json", "**/app.json"]),
    ],
)
def test_narrowest_matches_when_patterns_overlap_then_drops_only_looser_ones(
    patterns: list[str], expected: list[str]
) -> None:
    name = "a.flow.json" if "*.flow.json" in patterns else "app.json"

    found = narrowest_matches(
        Path("/r/bin") / name,
        [(SchemaInfo(name=p, url=p, source="catalog"), [p]) for p in patterns],
    )

    assert [schema.name for schema in found] == expected
