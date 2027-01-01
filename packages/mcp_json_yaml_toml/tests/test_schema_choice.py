"""Tests for which schema a file gets, and what an implied one may do."""

from __future__ import annotations

import json
from pathlib import Path
from typing import TYPE_CHECKING, Any

import httpx
import pytest
from fastmcp.exceptions import ToolError

from mcp_json_yaml_toml.schemas import SCHEMA_STORE_CATALOG_URL, SchemaManager
from mcp_json_yaml_toml.server import data, data_schema
from mcp_json_yaml_toml.tools.hook import check_changed_files

if TYPE_CHECKING:
    from collections.abc import Callable

    from pytest_mock import MockerFixture

pytestmark = pytest.mark.integration

# Each schema wants another type for "v", so an error shows which one was used
STORE = {
    "text": (["one.json", "one.yaml", "shared.json"], "string"),
    "number": (["shared.json"], "integer"),
    "part": (["**/parts/*/shared.json"], "boolean"),
}


OWN_CATALOG_URL = "https://acme.example/catalog.json"


def write_catalog(folder: Path, schemas: dict[str, tuple[list[str], str]]) -> Path:
    entries = []
    for name, (patterns, value_type) in schemas.items():
        schema = folder / f"{name}.schema.json"
        schema.write_text(
            json.dumps({"properties": {"v": {"type": value_type}}}), "utf-8"
        )
        entries.append({"name": name, "url": schema.as_uri(), "fileMatch": patterns})
    catalog = folder / "catalog.json"
    catalog.write_text(json.dumps({"schemas": entries}), "utf-8")
    return catalog


@pytest.fixture(autouse=True)
def store(tmp_path: Path, extensions: Path, mocker: MockerFixture) -> Path:
    """Serve STORE as Schema Store, and return the folder of its schemas."""
    folder = tmp_path / "store"
    folder.mkdir()
    catalog = write_catalog(folder, STORE)
    own = {
        "name": "own",
        "url": "https://acme.example/own.json",
        "description": "Files of acme",
        "fileMatch": ["one.json", "**/data/one.json"],
    }
    served = {
        SCHEMA_STORE_CATALOG_URL: catalog.read_bytes(),
        OWN_CATALOG_URL: json.dumps({"schemas": [own]}).encode(),
        own["url"]: b"{}",
    }
    mocker.patch(
        "httpx.HTTPTransport.handle_request",
        side_effect=lambda request: httpx.Response(
            200, content=served[str(request.url)]
        ),
    )
    manager = SchemaManager(cache_dir=tmp_path / "cache")
    for tool in ("data", "schema", "hook"):
        mocker.patch(f"mcp_json_yaml_toml.tools.{tool}.schema_manager", manager)
    return folder


def install_extension(folder: Path, version: str, *patterns: str) -> None:
    extension = folder / f"acme.tool-{version}"
    extension.mkdir()
    (extension / "tool.schema.json").write_text(
        '{"properties": {"v": {"type": "array"}}}', "utf-8"
    )
    rules = [{"fileMatch": name, "url": "./tool.schema.json"} for name in patterns]
    (extension / "package.json").write_text(
        json.dumps({
            "publisher": "acme",
            "name": "tool",
            "contributes": {"jsonValidation": rules},
        }),
        "utf-8",
    )


def write(path: Path, content: str) -> str:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, "utf-8")
    return str(path)


def hook_report(path: str) -> str:
    result: dict[str, Any] = json.loads(check_changed_files("/", file_path=path))
    return result["hookSpecificOutput"]["additionalContext"] if result else ""


def test_validate_and_hook_when_an_implied_schema_is_broken_then_call_it_implied(
    tmp_path: Path,
) -> None:
    path = write(tmp_path / "one.json", '{"v": 5}')

    validated = data_schema("validate", path)

    assert validated["schema_info"]["implied"]
    assert "only implied" in validated["schema_message"]
    told = hook_report(path)
    assert "one.json breaks its implied schema" in told
    assert "action=" not in told
    for text in (validated["schema_message"], told):
        assert "5 is not of type 'string'" in text


def in_the_file(tmp_path: Path, schema: str) -> None:
    write(tmp_path / "one.json", json.dumps({"$schema": schema, "v": "a"}))


def associated(tmp_path: Path, schema: str) -> None:
    data_schema("associate", str(tmp_path / "one.json"), schema_url=schema)


def in_an_added_catalog(tmp_path: Path, _schema: str) -> None:
    folder = tmp_path / "mine"
    folder.mkdir()
    catalog = write_catalog(folder, {"mine": (["one.json"], "integer")})
    data_schema("add_catalog", name="mine", uri=str(catalog))


def test_validate_when_an_implied_schema_checked_a_part_then_does_not_call_it_a_fit(
    tmp_path: Path, store: Path
) -> None:
    path = write(tmp_path / "one.yaml", "v: a\n---\nv: 1\n")

    validated = data_schema("validate", path, document_index=0)

    assert validated["schema_check"] == "not checked"
    assert "Only document 0 was checked" in validated["schema_message"]
    assert "only implied" in validated["schema_message"]
    assert "fits" not in validated["schema_message"]


def test_validate_when_a_file_fits_an_implied_schema_then_still_calls_it_implied(
    tmp_path: Path, store: Path
) -> None:
    path = write(tmp_path / "one.json", '{"v": "a"}')

    validated = data_schema("validate", path)

    assert validated["schema_check"] == "valid"
    assert "only implied" in validated["schema_message"]


@pytest.mark.parametrize("choose", [in_the_file, associated, in_an_added_catalog])
def test_validate_when_a_schema_is_explicit_then_no_implied_one_is_used(
    tmp_path: Path, extensions: Path, store: Path, choose: Callable[[Path, str], None]
) -> None:
    """The implied schemas for the same name, which want other types, do not count."""
    install_extension(extensions, "1.0.0", "one.json")
    path = write(tmp_path / "one.json", '{"v": "a"}')
    choose(tmp_path, (store / "number.schema.json").as_uri())

    validated = data_schema("validate", path)

    assert "'a' is not of type 'integer'" in validated["schema_message"]
    assert "only implied" not in validated["schema_message"]
    assert not validated["schema_info"]["implied"]


def in_the_call(path: Path, own: dict[str, Any], _extensions: Path) -> dict[str, Any]:
    result: dict[str, Any] = data_schema("validate", str(path), schema_url=own["url"])
    return result


def by_the_user(path: Path, own: dict[str, Any], _extensions: Path) -> dict[str, Any]:
    data_schema("associate", str(path), schema_url=own["url"])
    return data_schema("validate", str(path))


def in_the_file(path: Path, own: dict[str, Any], _extensions: Path) -> dict[str, Any]:
    write(path, json.dumps({"$schema": own["url"]}))
    return data_schema("validate", str(path))


def in_the_project(
    path: Path, own: dict[str, Any], _extensions: Path
) -> dict[str, Any]:
    write(path.parents[1] / ".schemas/catalog.json", json.dumps({"schemas": [own]}))
    return data_schema("validate", str(path))


def in_an_added_file(
    path: Path, own: dict[str, Any], _extensions: Path
) -> dict[str, Any]:
    added = write(path.parents[1] / "added.json", json.dumps({"schemas": [own]}))
    data_schema("add_catalog", name="own", uri=Path(added).as_uri())
    return data_schema("validate", str(path))


def in_an_added_list(
    path: Path, _own: dict[str, Any], _extensions: Path
) -> dict[str, Any]:
    data_schema("add_catalog", name="own", uri=OWN_CATALOG_URL)
    return data_schema("validate", str(path))


def in_the_store(path: Path, _own: dict[str, Any], _extensions: Path) -> dict[str, Any]:
    return data_schema("validate", str(path))


def in_an_extension(
    path: Path, _own: dict[str, Any], extensions: Path
) -> dict[str, Any]:
    install_extension(extensions, "1.0.0", "**/data/one.json")
    return data_schema("validate", str(path))


@pytest.mark.parametrize(
    ("assign", "source", "place", "pattern"),
    [
        (in_the_call, "call", None, None),
        (by_the_user, "user", None, None),
        (in_the_file, "content", Path("data/one.json"), None),
        (in_the_project, "project", Path(".schemas/catalog.json"), "**/data/one.json"),
        (in_an_added_file, "added", Path("added.json"), "**/data/one.json"),
        (in_an_added_list, "added", OWN_CATALOG_URL, "**/data/one.json"),
        (in_the_store, "schemastore", SCHEMA_STORE_CATALOG_URL, "one.json"),
        (in_an_extension, "ide", "acme.tool", "**/data/one.json"),
    ],
)
def test_schema_info_when_a_schema_is_assigned_then_says_where_that_is_written(
    tmp_path: Path,
    extensions: Path,
    assign: Callable[[Path, dict[str, Any], Path], dict[str, Any]],
    source: str,
    place: Path | str | None,
    pattern: str | None,
) -> None:
    folder = tmp_path / "project"
    path = folder / "data/one.json"
    write(path, "{}")
    own = {
        "name": "own",
        "url": Path(write(folder / "own.schema.json", "{}")).as_uri(),
        "description": "Files of acme",
        "fileMatch": ["one.json", "**/data/one.json"],
    }

    info = assign(path, own, extensions)["schema_info"]

    assert info["source"] == source
    assert info["implied"] == (source in {"schemastore", "ide"})
    named_by = str(folder / place) if isinstance(place, Path) else place
    assert info.get("named_by") == named_by
    assert info.get("pattern") == pattern
    described = "Files of acme" if source in {"project", "added"} else None
    assert info.get("description") == described


def test_schema_url_when_given_then_decides_for_that_call_only(
    tmp_path: Path, store: Path
) -> None:
    path = write(tmp_path / "shared.json", '{"v": 1}')
    text, number = (
        (store / f"{name}.schema.json").as_uri() for name in ("text", "number")
    )

    assert data_schema("validate", path, schema_url=number)["schema_check"] == "valid"
    wrong = data_schema("validate", path, schema_url=text)
    assert wrong["schema_message"].endswith("1 is not of type 'string'")

    assert "schema_info" not in data_schema("validate", path)


def test_validate_when_given_a_schema_url_and_a_path_then_refuses_to_choose(
    tmp_path: Path, store: Path
) -> None:
    path = write(tmp_path / "one.json", '{"v": 1}')
    schema = store / "number.schema.json"

    with pytest.raises(ToolError, match="not both"):
        data_schema(
            "validate", path, schema_path=str(schema), schema_url=schema.as_uri()
        )


def test_file_when_several_schemas_fit_equally_then_each_reply_lists_them_unused(
    tmp_path: Path, store: Path
) -> None:
    path = write(tmp_path / "shared.json", '{"v": 1}')

    validated = data_schema("validate", path)
    schema = data(path, data_type="schema")

    assert validated["schema_check"] == "not checked"
    assert not schema["success"]
    for text in (validated["schema_message"], schema["message"], hook_report(path)):
        for name in ("text", "number"):
            address = (store / f"{name}.schema.json").as_uri()
            assert f"{name} ({address}, named by {SCHEMA_STORE_CATALOG_URL})" in text
        assert "schema_url" in text
        assert 'action="associate"' in text


def test_file_when_a_pattern_also_names_its_folder_then_that_schema_wins(
    tmp_path: Path, extensions: Path
) -> None:
    install_extension(extensions, "1.0.0", "shared.json")
    path = write(tmp_path / "parts/lamp/shared.json", '{"v": 5}')

    result = data_schema("validate", path)

    assert "5 is not of type 'boolean'" in result["schema_message"]


def test_file_when_an_extension_and_the_store_fit_equally_then_lists_both_once(
    tmp_path: Path, extensions: Path
) -> None:
    install_extension(extensions, "1.0.0", "one.json")
    install_extension(extensions, "1.1.0", "one.json")
    path = write(tmp_path / "one.json", '{"v": 5}')

    message = data_schema("validate", path)["schema_message"]

    assert message.startswith("2 schemas fit")
    assert "acme.tool (" in message
    assert "text (" in message


def test_file_when_an_extension_has_one_schema_for_several_names_then_each_gets_it(
    tmp_path: Path, extensions: Path
) -> None:
    install_extension(extensions, "1.0.0", "a.json", "b.json")
    install_extension(extensions, "1.1.0", "a.json", "c.json")

    for name in ("a.json", "b.json", "c.json"):
        path = write(tmp_path / name, '{"v": 1}')
        message = data_schema("validate", path)["schema_message"]
        assert "1 is not of type 'array'" in message


def test_file_when_an_added_catalog_has_several_that_fit_equally_then_lists_them(
    tmp_path: Path,
) -> None:
    folder = tmp_path / "mine"
    folder.mkdir()
    catalog = write_catalog(
        folder, {"new": (["one.json"], "integer"), "old": (["one.json"], "array")}
    )
    data_schema("add_catalog", name="mine", uri=str(catalog))
    path = write(tmp_path / "one.json", '{"v": 1}')

    message = data_schema("validate", path)["schema_message"]

    assert message.startswith("2 schemas fit")
    assert "new (" in message
    assert "old (" in message
    assert "commit ID" not in message


def test_file_when_two_addresses_serve_the_same_schema_then_it_counts_once(
    tmp_path: Path,
) -> None:
    entries = [
        {"name": host, "url": f"https://{host}/a.json", "fileMatch": ["one.json"]}
        for host in ("json.schemastore.org", "www.schemastore.org")
    ]
    catalog = write(tmp_path / "mine.json", json.dumps({"schemas": entries}))
    manager = SchemaManager(cache_dir=tmp_path / "cache")
    manager.add_custom_catalog("mine", catalog)

    assert len(manager.find_schemas(tmp_path / "one.json").schemas) == 1


def write_project_catalog(project: Path, pattern: str, schema: str) -> None:
    entry = {"name": "mine", "url": schema, "fileMatch": [pattern]}
    write(project / ".schemas" / "catalog.json", json.dumps({"schemas": [entry]}))


def test_file_when_two_projects_hold_it_then_the_closest_catalog_wins(
    tmp_path: Path,
) -> None:
    inner = tmp_path / "outer" / "inner"
    write_project_catalog(inner.parent, "**/*.yaml", "outer.json")
    write_project_catalog(inner, "app.yaml", "inner.json")
    manager = SchemaManager(cache_dir=tmp_path / "cache")

    def schemas(path: Path) -> list[str]:
        return [Path(schema.url).name for schema in manager.find_schemas(path).schemas]

    assert schemas(inner / "app.yaml") == ["inner.json"]
    assert schemas(inner / "other.yaml") == ["outer.json"]
    (inner / ".git").mkdir()
    assert schemas(inner / "other.yaml") == []


@pytest.mark.parametrize(
    ("pattern", "file", "applies"),
    [
        ("app.yaml", "app.yaml", True),
        ("app.yaml", "web/app.yaml", False),
        ("config/app.yaml", "web/config/app.yaml", False),
        ("project/app.yaml", "app.yaml", False),
        ("./config/app.yaml", "config/app.yaml", True),
        ("/config/app.yaml", "config/app.yaml", True),
        ("services/*/app.yaml", "services/a/app.yaml", True),
        ("services/*/app.yaml", "services/a/b/app.yaml", False),
        ("**/app.yaml", "app.yaml", True),
        ("services/**/app.yaml", "services/a/b/app.yaml", True),
        ("services/**", "services/a/app.yaml", True),
        ("**/", "app.yaml", False),
        ("**/**/", "services/a/app.yaml", False),
        ("services/", "services/a/app.yaml", False),
    ],
)
def test_project_association_when_a_pattern_names_a_path_then_it_starts_at_the_top(
    tmp_path: Path, pattern: str, file: str, applies: bool
) -> None:
    project = tmp_path / "project"
    write_project_catalog(project, pattern, "mine.json")
    manager = SchemaManager(cache_dir=tmp_path / "cache")

    assert bool(manager.find_schemas(project / file).schemas) is applies


def test_file_when_it_or_the_user_names_other_schemas_then_the_project_is_between(
    tmp_path: Path,
) -> None:
    write_project_catalog(tmp_path, "*.yaml", "in-project.json")
    folder = tmp_path / "mine"
    folder.mkdir()
    manager = SchemaManager(cache_dir=tmp_path / "cache")
    added = write_catalog(folder, {"added": (["*.yaml"], "integer")})
    manager.add_custom_catalog("mine", str(added))
    plain = write(tmp_path / "plain.yaml", "v: 1\n")
    named = write(
        tmp_path / "named.yaml", "# yaml-language-server: $schema=named.json\nv: 1\n"
    )

    in_project = (tmp_path / ".schemas/in-project.json").as_uri()
    assert manager.find_schemas(Path(plain)).schemas[0].url == in_project
    assert manager.find_schemas(Path(named)).schemas[0].url == "named.json"


def test_file_when_the_project_catalog_has_comments_then_its_schema_is_found(
    tmp_path: Path,
) -> None:
    entry = '{"name": "mine", "url": "mine.json", "fileMatch": ["one.json"]}'
    text = f'{{\n  // Our own files\n  "schemas": [{entry}],\n}}'
    write(tmp_path / ".schemas" / "catalog.json", text)
    manager = SchemaManager(cache_dir=tmp_path / "cache")

    [schema] = manager.find_schemas(tmp_path / "one.json").schemas

    assert schema.name == "mine"


def test_validate_when_the_project_catalog_is_broken_then_no_other_schema_is_used(
    tmp_path: Path,
) -> None:
    project = tmp_path / "outer" / "project"
    write_project_catalog(project.parent, "**/*.json", "outer.json")
    write(project / ".schemas" / "catalog.json", '{"schemas": [')
    path = write(project / "one.json", '{"v": 5}')

    result = data_schema("validate", path)

    assert result["schema_check"] == "not checked"
    assert "/project/.schemas/catalog.json" in result["schema_message"]


@pytest.mark.parametrize("none", ["none", "None"])
def test_file_when_it_turns_its_schema_off_then_no_schema_is_used_or_offered(
    tmp_path: Path, none: str
) -> None:
    write_project_catalog(tmp_path, "*.yaml", "missing.json")
    path = write(
        tmp_path / "app.yaml", f"# yaml-language-server: $schema={none}\nv: x\n"
    )

    result = data_schema("validate", path)

    assert result["schema_check"] == "not checked"
    assert "turns its schema off" in result["schema_message"]
    assert "associate" not in result["schema_message"]
    assert hook_report(path) == ""


@pytest.mark.parametrize(
    ("name", "content"),
    [
        (
            "w.yaml",
            (
                "run: |\n  cat > app.yaml <<'EOF'\n"
                "  # yaml-language-server: $schema=./other.json\n  EOF\n"
            ),
        ),
        ("t.toml", "doc = '''\n#:schema ./other.json\n'''\n"),
    ],
)
def test_file_when_a_text_in_it_has_a_schema_comment_then_it_does_not_count(
    tmp_path: Path, name: str, content: str
) -> None:
    write(tmp_path / "other.json", '{"required": ["port"]}')
    path = write(tmp_path / name, content)

    assert data_schema("validate", path)["schema_check"] == "not checked"
    assert hook_report(path) == ""


@pytest.mark.parametrize(
    "above",
    [
        "# Copyright\n\n",
        "%YAML 1.2\n---\n",
        "\ufeff",
        "---\n# Ours\n",
        "--- # Ours\n",
        "--- ",
    ],
)
def test_file_when_a_schema_comment_is_among_the_first_lines_then_it_counts(
    tmp_path: Path, above: str
) -> None:
    comment = "# yaml-language-server: $schema=named.json\n"
    path = write(tmp_path / "a.yaml", f"{above}{comment}v: 1\n")
    manager = SchemaManager(cache_dir=tmp_path / "cache")

    assert manager.find_schemas(Path(path)).schemas[0].url == "named.json"


def test_validate_when_the_call_names_none_then_says_that_it_is_no_schema(
    tmp_path: Path,
) -> None:
    path = write(tmp_path / "a.yaml", "v: 1\n")

    result = data_schema("validate", path, schema_url="none")

    assert "(none)" in result["schema_message"]


@pytest.mark.parametrize(
    "comment",
    [
        "# $schema: ./named.json",
        "# yaml-language-server: $schema: ./named.json",
        "# Ours\n# $schema: ./named.json",
    ],
)
def test_file_when_a_short_schema_comment_names_a_schema_then_it_is_checked_with_it(
    tmp_path: Path, comment: str
) -> None:
    write(tmp_path / "named.json", '{"required": ["port"]}')
    path = write(tmp_path / "docker-compose.yml", f"{comment}\nv: 1\n")

    assert data_schema("validate", path)["schema_check"] == "invalid"
    assert "'port' is a required property" in hook_report(path)


def test_file_when_a_short_schema_comment_says_none_then_no_schema_is_used(
    tmp_path: Path,
) -> None:
    path = write(tmp_path / "docker-compose.yml", "# $schema: none\nservices: 1\n")

    result = data_schema("validate", path)

    assert result["schema_check"] == "not checked"
    assert "turns its schema off" in result["schema_message"]
