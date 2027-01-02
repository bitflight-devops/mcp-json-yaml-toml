"""Tests for schema management module."""

from __future__ import annotations

import json
import os
import time
import tracemalloc
from typing import TYPE_CHECKING, Any

import pytest
from pydantic_core import to_jsonable_python

from mcp_json_yaml_toml.schemas.loading import extract_schema_url_from_content
from mcp_json_yaml_toml.schemas.scanning import (
    expand_ide_patterns,
    load_default_ide_patterns,
)
from mcp_json_yaml_toml.server import data, data_schema
from mcp_json_yaml_toml.tests.surroundings import cache

if TYPE_CHECKING:
    from pathlib import Path

    from mcp_json_yaml_toml.tests.surroundings import Web

pytestmark = pytest.mark.usefixtures("new_computer")

URL = "https://example.com/s.json"


def install_extension(
    folder: Path, *rules: dict[str, Any], key: str = "jsonValidation", **manifest: str
) -> None:
    """Install an extension that gives files a schema beside its manifest."""
    folder.mkdir()
    (folder / "schema.json").write_text('{"type": "object"}', "utf-8")
    content = {**manifest, "contributes": {key: rules}}
    (folder / "package.json").write_text(json.dumps(content), "utf-8")


def schemas_for(file: Path) -> list[dict[str, Any]]:
    """Get the schemas that fit a file, which can be an empty object."""
    file.write_text("{}", "utf-8")
    return data_schema("find", str(file))["schemas"]


def schema_info(file: Path, content: str) -> dict[str, Any] | None:
    file.write_text(content, "utf-8")
    return data_schema("validate", str(file)).get("schema_info")


class TestLoadDefaultIdePatterns:
    """Tests for load_default_ide_patterns function."""

    def test_load_default_ide_patterns_when_called_then_contains_home_expansion(
        self,
    ) -> None:
        """Verify patterns use ~ for home directory."""
        patterns = load_default_ide_patterns()

        home_patterns = [p for p in patterns if p.startswith("~")]
        assert len(home_patterns) > 0


class TestExpandIdePatterns:
    """Tests for expand_ide_patterns function."""

    def test_find_when_no_editor_has_extensions_then_lists_no_schema(
        self, tmp_path: Path
    ) -> None:
        """Paths that do not exist are left out."""
        assert schemas_for(tmp_path / "app.json") == []

    def test_expand_ide_patterns_when_direct_path_then_returns_it(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Verify a path without a wildcard is returned as it is."""
        schema_dir = tmp_path / "schemas"
        schema_dir.mkdir()

        test_pattern = str(tmp_path / "schemas")
        monkeypatch.setattr(
            "mcp_json_yaml_toml.schemas.scanning.load_default_ide_patterns",
            lambda: [test_pattern],
        )

        locations = expand_ide_patterns()

        assert schema_dir in locations

    def test_find_when_an_editor_has_several_extensions_then_looks_in_each_of_them(
        self, tmp_path: Path, extensions: Path
    ) -> None:
        for name in ("a", "b", "c"):
            rule = {"fileMatch": "app.json", "url": "./schema.json"}
            install_extension(extensions / name, rule, name=name, publisher="pub")

        found = schemas_for(tmp_path / "app.json")

        assert {schema["name"] for schema in found} == {"pub.a", "pub.b", "pub.c"}


class TestGetUserSchemaDirs:
    """Where a schema is looked for that a file names without a folder."""

    @pytest.fixture
    def app(self, tmp_path: Path) -> Path:
        app = tmp_path / "app.json"
        app.write_text('{"$schema": "app.schema.json"}', "utf-8")
        return app

    @pytest.mark.parametrize("place", [0, 1])
    def test_validate_when_the_variable_names_folders_then_looks_in_all_of_them(
        self, tmp_path: Path, app: Path, monkeypatch: pytest.MonkeyPatch, place: int
    ) -> None:
        folders = [tmp_path / "schemas1", tmp_path / "schemas2"]
        for folder in folders:
            folder.mkdir()
        schema = folders[place] / "app.schema.json"
        schema.write_text("{}", "utf-8")
        named = os.pathsep.join(map(str, folders))
        monkeypatch.setenv("MCP_SCHEMA_CACHE_DIRS", named)

        assert data_schema("validate", str(app))["schema_file"] == str(schema)

    def test_validate_when_the_variable_names_no_folder_then_ignores_it(
        self, tmp_path: Path, app: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv("MCP_SCHEMA_CACHE_DIRS", str(tmp_path / "does_not_exist"))

        checked = data_schema("validate", str(app))

        assert checked["schema_check"] == "not checked"
        assert "there is no such file" in checked["schema_message"]

    def test_validate_when_the_saved_settings_name_a_folder_then_looks_there(
        self, tmp_path: Path, app: Path
    ) -> None:
        schema = tmp_path / "my_schemas" / "app.schema.json"
        schema.parent.mkdir()
        schema.write_text("{}", "utf-8")
        config = {"custom_cache_dirs": [str(schema.parent)], "discovered_dirs": []}
        cache().mkdir(parents=True)
        (cache() / "schema_config.json").write_text(json.dumps(config), "utf-8")

        assert data_schema("validate", str(app))["schema_file"] == str(schema)


class TestDefaultCacheLocation:
    def test_files_when_something_is_saved_then_are_where_earlier_releases_had_them(
        self, home: Path, web: Web
    ) -> None:
        web.is_down = True

        data_schema("add_dir", path=str(home))
        data_schema("find", schema_name="anything")

        saved = home / ".cache" / "mcp-json-yaml-toml" / "schemas"
        assert {path.name for path in saved.iterdir()} == {
            "ide_schema_index.json",
            "schema_config.json",
            "schema_config.json.lock",
        }


class TestParseExtensionSchemas:
    """Tests for the schemas that extensions of an editor give to files."""

    @pytest.mark.parametrize(
        ("key", "name"),
        [("jsonValidation", ".myconfig.json"), ("yamlValidation", ".myconfig.yaml")],
    )
    def test_validate_when_an_extension_has_a_pattern_then_its_schema_counts(
        self, tmp_path: Path, extensions: Path, key: str, name: str
    ) -> None:
        folder = extensions / "my.extension-1.0.0"
        rule = {"fileMatch": name, "url": "./schema.json"}
        install_extension(
            folder, rule, key=key, name="my-extension", publisher="testpub"
        )

        info = schema_info(tmp_path / name, "{}")

        assert info is not None
        assert info["source"] == "ide"
        assert info["pattern"] == name
        assert info["url"] == (folder / "schema.json").as_uri()
        assert info["name"] == "testpub.my-extension"

    def test_validate_when_an_extension_has_several_patterns_then_each_counts(
        self, tmp_path: Path, extensions: Path
    ) -> None:
        names = [".config1.json", ".config2.json"]
        rule = {"fileMatch": names, "url": "./schema.json"}
        install_extension(extensions / "ext", rule, name="ext", publisher="pub")

        for name in names:
            [found] = schemas_for(tmp_path / name)
            assert found["pattern"] == name

    def test_find_when_the_schema_of_an_extension_is_missing_then_leaves_it_out(
        self, tmp_path: Path, extensions: Path
    ) -> None:
        rule = {"fileMatch": ".config.json", "url": "./missing-schema.json"}
        install_extension(extensions / "ext", rule, name="ext", publisher="pub")

        assert schemas_for(tmp_path / ".config.json") == []

    @pytest.mark.parametrize(
        ("folder", "extension_id"),
        [
            ("davidanson.vscode-markdownlint-0.60.0", "davidanson.vscode-markdownlint"),
            ("ms-python.python-2026.1.0", "ms-python.python"),
            ("ms-python.python-2026.1.0-linux-x64", "ms-python.python"),
            ("ms-python.python-2026.1.0-win32-arm64", "ms-python.python"),
            ("redhat.vscode-yaml", "redhat.vscode-yaml"),
        ],
    )
    def test_find_when_a_manifest_has_no_publisher_then_names_the_extension_of_the_folder(
        self, tmp_path: Path, extensions: Path, folder: str, extension_id: str
    ) -> None:
        rule = {"fileMatch": "tool.json", "url": "./schema.json"}
        install_extension(extensions / folder, rule, name="tool")

        [found] = schemas_for(tmp_path / "tool.json")

        assert found["name"] == extension_id


class TestExtractSchemaUrlFromContent:
    """Tests for extract_schema_url_from_content function."""

    @pytest.mark.parametrize("name", ["app.jsonc", ".jsonc", ".lint.JSONC"])
    def test_extract_schema_url_when_jsonc_name_then_returns_url(
        self, tmp_path: Path, name: str
    ) -> None:
        """A dotfile named after its extension is still recognized as JSONC."""
        file_path = tmp_path / name
        file_path.write_text(f'// comment\n{{"$schema": "{URL}"}}', "utf-8")

        [found] = data_schema("find", str(file_path))["schemas"]

        assert found["url"] == URL

    @pytest.mark.parametrize(
        ("name", "line"),
        [
            ("a.json", '{"id": 1, "path": "C:\\\\data", "note": "caf\\u00e9"},\n'),
            ("a.yaml", '- {id: 1, path: "C:\\\\data"}\n'),
            ("a.toml", '[[row]]\nid = 1\npath = "C:\\\\data"\n'),
        ],
    )
    def test_extract_schema_url_when_a_large_file_names_none_then_does_not_parse_it(
        self, tmp_path: Path, name: str, line: str
    ) -> None:
        file_path = tmp_path / name
        text = line * 2_000
        if name == "a.json":
            text = f"[{text.rstrip().rstrip(',')}]"
        file_path.write_text(text, encoding="utf-8")
        tracemalloc.start()
        try:
            url = extract_schema_url_from_content(file_path)
            _, peak = tracemalloc.get_traced_memory()
        finally:
            tracemalloc.stop()

        assert url is None
        assert peak < file_path.stat().st_size * 2

    @pytest.mark.parametrize(
        ("name", "content"),
        [
            ("a.json", '{"rows": [1, 2], "$schema": "URL"}'),
            ("a.json", r'{"\u0024schema": "URL"}'),
            ("a.json", r'{"$s\u0063hema": "URL"}'),
            ("a.json", r'{"$sche\u006Da": "URL"}'),
            ("a.toml", 'rows = [1, 2]\n"$schema" = "URL"\n'),
            ("a.toml", '"\\u0024schema" = "URL"\n'),
            ("a.toml", '"$schem\\U00000061" = "URL"\n'),
            ("a.toml", "#:schema URL\nrows = 1\n"),
            ("a.yaml", 'rows: [1, 2]\n$schema: "URL"\n'),
            ("a.yaml", '"\\x24schema": "URL"\n'),
            ("a.yaml", '? "$sch\\\n  ema"\n: "URL"\n'),
            ("a.yaml", "#\t$schema: URL\nrows: 1\n"),
        ],
    )
    def test_extract_schema_url_when_named_in_an_unusual_way_then_returns_url(
        self, tmp_path: Path, name: str, content: str
    ) -> None:
        info = schema_info(tmp_path / name, content.replace("URL", URL))

        assert info is not None
        assert info["url"] == URL

    def test_extract_schema_url_when_string_is_unterminated_then_returns_quickly(
        self, tmp_path: Path
    ) -> None:
        """A long broken string is scanned once, not once per escaped quote."""
        file_path = tmp_path / "broken.json"
        file_path.write_text('{"value": "' + r"\"" * 50_000, encoding="utf-8")
        started = time.perf_counter()
        found = data_schema("find", str(file_path))

        assert found["schemas"] == []
        assert time.perf_counter() - started < 5


def test_schema_when_settings_and_editor_files_are_not_utf8_then_finds_none(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    not_utf8 = b'{"$id": "https://example.com/s.json", "title": "\xff"}'
    cache().mkdir(parents=True)
    (cache() / "schema_config.json").write_bytes(not_utf8)
    editor_cache = tmp_path / "editor"
    editor_cache.mkdir()
    (editor_cache / "0a1b2c").write_bytes(not_utf8)
    monkeypatch.setenv("MCP_SCHEMA_CACHE_DIRS", str(editor_cache))
    config = tmp_path / "app.json"
    config.write_text(f'{{"$schema": "{URL}"}}', encoding="utf-8")

    assert to_jsonable_python(data(str(config), data_type="schema"))["schema"] is None


def test_schema_when_config_file_holds_nan_then_finds_none(
    tmp_path: Path, web: Web
) -> None:
    web.texts[URL] = '{"type": "object"}'
    config = tmp_path / "app.json"
    config.write_text(f'{{"$schema": "{URL}", "v": NaN}}', "utf-8")

    assert to_jsonable_python(data(str(config), data_type="schema"))["schema"] is None
