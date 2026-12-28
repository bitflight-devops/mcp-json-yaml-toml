"""Tests for schema validation through the ``data_schema`` tool."""

from __future__ import annotations

import json
from typing import TYPE_CHECKING, Any, Literal

import httpx
import pytest

from mcp_json_yaml_toml.schemas import SchemaManager
from mcp_json_yaml_toml.server import data, data_schema

if TYPE_CHECKING:
    from pathlib import Path

    from pytest_mock import MockerFixture


def _validate(tmp_path: Path, content: Any, schema: Any) -> dict[str, Any]:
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
    result = _validate(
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
    result = _validate(tmp_path, {"a": 1}, schema)

    assert result["overall_valid"] is False
    assert message in result["schema_message"]


@pytest.mark.integration
@pytest.mark.parametrize(("value", "is_valid"), [(5, False), (6, True)])
def test_validate_when_schema_is_draft_4_then_uses_its_rules(
    tmp_path: Path, value: int, is_valid: bool
) -> None:
    """In Draft 4, exclusiveMinimum is a flag that modifies minimum."""
    result = _validate(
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

    def respond(url: str, **_: object) -> httpx.Response:
        return httpx.Response(
            200, json={"title": url}, request=httpx.Request("GET", url)
        )

    mocker.patch("httpx.get", side_effect=respond)
    mocker.patch(
        "mcp_json_yaml_toml.schemas.manager._get_ide_schema_locations", return_value=[]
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
    mocker.patch(
        "httpx.get",
        return_value=httpx.Response(
            200, json={"title": "ok"}, request=httpx.Request("GET", "https://x")
        ),
    )
    mocker.patch(
        "mcp_json_yaml_toml.schemas.manager._get_ide_schema_locations", return_value=[]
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
    mocker.patch(
        "httpx.get",
        return_value=httpx.Response(
            200, json={"title": "ok"}, request=httpx.Request("GET", "https://x")
        ),
    )
    mocker.patch(
        "mcp_json_yaml_toml.schemas.manager._get_ide_schema_locations", return_value=[]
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
    mocker.patch(f"{module}._expand_ide_patterns", return_value=[extensions])
    mocker.patch(
        f"{module}._get_ide_schema_index_path", return_value=tmp_path / "index.json"
    )
    config = tmp_path / "tool.config.json"
    before = SchemaManager(cache_dir=tmp_path / "cache").get_ide_provider()
    assert before.lookup_schema(config.name, config) is None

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
    after = SchemaManager(cache_dir=tmp_path / "cache").get_ide_provider()

    found = after.lookup_schema(config.name, config)
    assert found is not None
    assert found.name == "acme.tool"


@pytest.fixture
def schemas_unavailable(mocker: MockerFixture) -> None:
    mocker.patch("httpx.get", side_effect=httpx.ConnectError("offline"))
    mocker.patch(
        "mcp_json_yaml_toml.schemas.manager._get_ide_schema_locations", return_value=[]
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
    mocker.patch(
        "httpx.get",
        side_effect=lambda url, **_: httpx.Response(
            200, content=body, request=httpx.Request("GET", url)
        ),
    )
    mocker.patch(
        "mcp_json_yaml_toml.schemas.manager._get_ide_schema_locations", return_value=[]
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
