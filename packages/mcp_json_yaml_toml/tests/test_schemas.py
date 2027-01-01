"""Tests for schema management module."""

from __future__ import annotations

import json
import os
import time
import tracemalloc
from pathlib import Path
from unittest.mock import patch

import httpx
import pytest

from mcp_json_yaml_toml.schemas import IDESchemaProvider, SchemaManager
from mcp_json_yaml_toml.schemas.ide_cache import build_ide_schema_index
from mcp_json_yaml_toml.schemas.loading import schema_url_in
from mcp_json_yaml_toml.schemas.scanning import (
    expand_ide_patterns,
    get_user_schema_dirs,
    load_default_ide_patterns,
)
from mcp_json_yaml_toml.services.get_operations import get_schema
from mcp_json_yaml_toml.tests.search import find_schemas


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

    def test_expand_ide_patterns_when_path_missing_then_returns_empty_list(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Paths that do not exist are left out."""
        monkeypatch.setattr(
            "mcp_json_yaml_toml.schemas.scanning.load_default_ide_patterns",
            lambda: [str(tmp_path / "missing")],
        )

        assert expand_ide_patterns() == []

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

    def test_expand_ide_patterns_when_wildcard_then_matches_multiple(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Verify wildcard patterns match multiple directories."""
        for name in ["schema1", "schema2", "schema3"]:
            (tmp_path / name).mkdir()

        test_pattern = str(tmp_path / "schema*")
        monkeypatch.setattr(
            "mcp_json_yaml_toml.schemas.scanning.load_default_ide_patterns",
            lambda: [test_pattern],
        )

        locations = expand_ide_patterns()

        assert len(locations) == 3


class TestGetUserSchemaDirs:
    def test_get_user_schema_dirs_when_env_var_set_then_includes_paths(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Verify MCP_SCHEMA_CACHE_DIRS paths are included."""
        schema_dir = tmp_path / "custom_schemas"
        schema_dir.mkdir()

        monkeypatch.setenv("MCP_SCHEMA_CACHE_DIRS", str(schema_dir))

        locations = get_user_schema_dirs()

        assert schema_dir in locations

    def test_get_user_schema_dirs_when_multiple_env_paths_then_includes_all(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Verify multiple paths separated by os.pathsep are all included."""
        dir1 = tmp_path / "schemas1"
        dir2 = tmp_path / "schemas2"
        dir1.mkdir()
        dir2.mkdir()

        # os.pathsep is : on Unix, ; on Windows
        monkeypatch.setenv("MCP_SCHEMA_CACHE_DIRS", f"{dir1}{os.pathsep}{dir2}")

        locations = get_user_schema_dirs()

        assert dir1 in locations
        assert dir2 in locations

    def test_get_user_schema_dirs_when_nonexistent_path_then_ignores(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Verify nonexistent paths from env var are ignored."""
        nonexistent = tmp_path / "does_not_exist"

        monkeypatch.setenv("MCP_SCHEMA_CACHE_DIRS", str(nonexistent))

        locations = get_user_schema_dirs()

        assert nonexistent not in locations

    def test_get_user_schema_dirs_when_config_file_exists_then_loads_paths(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Verify paths are loaded from schema_config.json."""
        cache_dir = tmp_path / ".cache" / "mcp-json-yaml-toml" / "schemas"
        cache_dir.mkdir(parents=True)

        custom_dir = tmp_path / "my_schemas"
        custom_dir.mkdir()

        config = {"custom_cache_dirs": [str(custom_dir)], "discovered_dirs": []}
        config_path = cache_dir / "schema_config.json"
        config_path.write_text(json.dumps(config))

        monkeypatch.setattr(Path, "home", lambda: tmp_path)
        monkeypatch.delenv("MCP_SCHEMA_CACHE_DIRS", raising=False)

        locations = get_user_schema_dirs()

        assert custom_dir in locations


class TestDefaultCacheLocation:
    def test_schema_manager_when_default_cache_then_saves_where_earlier_releases_did(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(Path, "home", lambda: tmp_path)

        manager = SchemaManager()
        manager.add_custom_dir(tmp_path)
        manager.ide_provider.get_index()

        saved = tmp_path / ".cache" / "mcp-json-yaml-toml" / "schemas"
        assert {path.name for path in saved.iterdir()} == {
            "ide_schema_index.json",
            "schema_config.json",
            "schema_config.json.lock",
        }


class TestParseExtensionSchemas:
    """Tests for extension schema parsing through build_ide_schema_index public API."""

    def test_build_ide_schema_index_when_json_validation_then_parses_correctly(
        self, tmp_path: Path
    ) -> None:
        """Verify jsonValidation entries are parsed correctly via build_ide_schema_index."""
        ext_dir = tmp_path / "my.extension-1.0.0"
        ext_dir.mkdir()

        schema_file = ext_dir / "my-schema.json"
        schema_file.write_text('{"type": "object"}')

        package_json = ext_dir / "package.json"
        package_json.write_text(
            json.dumps({
                "name": "my-extension",
                "publisher": "testpub",
                "contributes": {
                    "jsonValidation": [
                        {"fileMatch": ".myconfig.json", "url": "./my-schema.json"}
                    ]
                },
            })
        )

        index = build_ide_schema_index([tmp_path])

        assert len(index.mappings) == 1
        assert index.mappings[0].file_match == [".myconfig.json"]
        assert index.mappings[0].schema_path == str(schema_file.resolve())
        assert index.mappings[0].extension_id == "testpub.my-extension"

    def test_build_ide_schema_index_when_array_file_match_then_preserves_array(
        self, tmp_path: Path
    ) -> None:
        """Verify fileMatch arrays are preserved via build_ide_schema_index."""
        ext_dir = tmp_path / "ext"
        ext_dir.mkdir()
        (ext_dir / "schema.json").write_text("{}")
        (ext_dir / "package.json").write_text(
            json.dumps({
                "name": "ext",
                "publisher": "pub",
                "contributes": {
                    "jsonValidation": [
                        {
                            "fileMatch": [".config1.json", ".config2.json"],
                            "url": "./schema.json",
                        }
                    ]
                },
            })
        )

        index = build_ide_schema_index([tmp_path])

        assert len(index.mappings) == 1
        assert index.mappings[0].file_match == [".config1.json", ".config2.json"]

    def test_build_ide_schema_index_when_missing_schema_file_then_skips(
        self, tmp_path: Path
    ) -> None:
        """Verify mappings to non-existent schema files are skipped via build_ide_schema_index."""
        ext_dir = tmp_path / "ext"
        ext_dir.mkdir()
        (ext_dir / "package.json").write_text(
            json.dumps({
                "name": "ext",
                "publisher": "pub",
                "contributes": {
                    "jsonValidation": [
                        {"fileMatch": ".config.json", "url": "./missing-schema.json"}
                    ]
                },
            })
        )

        index = build_ide_schema_index([tmp_path])

        assert len(index.mappings) == 0

    def test_build_ide_schema_index_when_yaml_validation_then_parses_correctly(
        self, tmp_path: Path
    ) -> None:
        """Verify yamlValidation entries are also parsed via build_ide_schema_index."""
        ext_dir = tmp_path / "ext"
        ext_dir.mkdir()
        (ext_dir / "schema.json").write_text("{}")
        (ext_dir / "package.json").write_text(
            json.dumps({
                "name": "ext",
                "publisher": "pub",
                "contributes": {
                    "yamlValidation": [
                        {"fileMatch": ".myconfig.yaml", "url": "./schema.json"}
                    ]
                },
            })
        )

        index = build_ide_schema_index([tmp_path])

        assert len(index.mappings) == 1
        assert index.mappings[0].file_match == [".myconfig.yaml"]


class TestLookupIdeSchema:
    """Tests for IDESchemaProvider.schemas method."""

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
    def test_schemas_when_manifest_has_no_publisher_then_names_folder_extension(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        folder: str,
        extension_id: str,
    ) -> None:
        monkeypatch.setattr(Path, "home", lambda: tmp_path)
        extension = tmp_path / ".vscode" / "extensions" / folder
        extension.mkdir(parents=True)
        (extension / "tool.schema.json").write_text("{}")
        (extension / "package.json").write_text(
            json.dumps({
                "name": "tool",
                "contributes": {
                    "jsonValidation": [
                        {"fileMatch": "tool.json", "url": "./tool.schema.json"}
                    ]
                },
            })
        )

        [(found, _)] = IDESchemaProvider().schemas()

        assert found.name == extension_id


class TestIdeSchemaIntegration:
    """Integration tests for IDE schema discovery with SchemaManager."""

    def test_get_schema_info_when_ide_mapping_exists_then_finds_schema(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Verify IDE schema is found in the search for a schema."""
        from mcp_json_yaml_toml.schemas import (
            ExtensionSchemaMapping,
            IDESchemaIndex,
            IDESchemaProvider,
        )

        # No $schema in content, so the IDE index is used
        test_file = tmp_path / ".myconfig.json"
        test_file.write_text('{"key": "value"}')

        mock_index = IDESchemaIndex(
            mappings=[
                ExtensionSchemaMapping(
                    file_match=[".myconfig.json"],
                    schema_path="/path/to/schema.json",
                    extension_id="test.ext",
                )
            ]
        )
        monkeypatch.setattr(IDESchemaProvider, "get_index", lambda self: mock_index)
        monkeypatch.setattr(SchemaManager, "load_catalog", lambda *_: None)

        manager = SchemaManager(cache_dir=tmp_path / "cache")
        [result] = find_schemas(manager, test_file).schemas

        assert result.source == "ide"
        assert result.name == "test.ext"
        assert result.url == "file:///path/to/schema.json"
        assert "file://" in result.url


class TestSchemaUrlIn:
    """Tests for how the check after an edit finds the schema that a version names."""

    @pytest.mark.parametrize("name", ["app.jsonc", ".jsonc", ".lint.JSONC"])
    def test_extract_schema_url_when_jsonc_name_then_returns_url(
        self, tmp_path: Path, name: str
    ) -> None:
        """A dotfile named after its extension is still recognized as JSONC."""
        file_path = tmp_path / name
        file_path.write_text('// comment\n{"$schema": "https://example.com/s.json"}')

        assert (
            schema_url_in(file_path.read_bytes(), file_path.name)
            == "https://example.com/s.json"
        )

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
            url = schema_url_in(file_path.read_bytes(), file_path.name)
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
        file_path = tmp_path / name
        file_path.write_text(content.replace("URL", "https://example.com/s.json"))

        assert (
            schema_url_in(file_path.read_bytes(), file_path.name)
            == "https://example.com/s.json"
        )

    def test_extract_schema_url_when_string_is_unterminated_then_returns_quickly(
        self, tmp_path: Path
    ) -> None:
        """A long broken string is scanned once, not once per escaped quote."""
        file_path = tmp_path / "broken.json"
        file_path.write_text('{"value": "' + r"\"" * 50_000, encoding="utf-8")

        started = time.perf_counter()
        url = schema_url_in(file_path.read_bytes(), file_path.name)

        assert url is None
        assert time.perf_counter() - started < 5


def test_get_schema_when_settings_and_editor_files_are_not_utf8_then_finds_none(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    not_utf8 = b'{"$id": "https://example.com/s.json", "title": "\xff"}'
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    server_cache = tmp_path / ".cache" / "mcp-json-yaml-toml" / "schemas"
    server_cache.mkdir(parents=True)
    (server_cache / "schema_config.json").write_bytes(not_utf8)
    editor_cache = tmp_path / "editor"
    editor_cache.mkdir()
    (editor_cache / "0a1b2c").write_bytes(not_utf8)
    monkeypatch.setenv("MCP_SCHEMA_CACHE_DIRS", str(editor_cache))
    config = tmp_path / "app.json"
    config.write_text('{"$schema": "https://example.com/s.json"}', encoding="utf-8")

    with patch.object(
        httpx.HTTPTransport, "handle_request", side_effect=httpx.ConnectError("offline")
    ):
        schema = get_schema(config, SchemaManager(cache_dir=tmp_path / "cache")).schema_

    assert schema is None


def test_get_schema_when_config_file_holds_nan_then_finds_none(tmp_path: Path) -> None:
    config = tmp_path / "app.json"
    config.write_text('{"$schema": "https://example.com/s.json", "v": NaN}', "utf-8")

    served = httpx.Response(200, json={"type": "object"})

    with patch.object(httpx.HTTPTransport, "handle_request", return_value=served):
        schema = get_schema(config, SchemaManager(cache_dir=tmp_path)).schema_

    assert schema is None
