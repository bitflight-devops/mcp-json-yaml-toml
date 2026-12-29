"""Tests for schema management module."""

from __future__ import annotations

import json
import os
import time
from pathlib import Path
from unittest.mock import patch

import httpx
import pytest

from mcp_json_yaml_toml.schemas import IDESchemaProvider, SchemaManager
from mcp_json_yaml_toml.schemas.ide_cache import build_ide_schema_index
from mcp_json_yaml_toml.schemas.loading import extract_schema_url_from_content
from mcp_json_yaml_toml.schemas.models import SchemaConfig
from mcp_json_yaml_toml.schemas.scanning import (
    expand_ide_patterns,
    get_ide_schema_locations,
    load_default_ide_patterns,
)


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


class TestGetIdeSchemaLocations:
    def test_get_ide_schema_locations_when_env_var_set_then_includes_paths(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Verify MCP_SCHEMA_CACHE_DIRS paths are included."""
        schema_dir = tmp_path / "custom_schemas"
        schema_dir.mkdir()

        monkeypatch.setenv("MCP_SCHEMA_CACHE_DIRS", str(schema_dir))
        # Clear IDE patterns to isolate env var behavior
        monkeypatch.setattr(
            "mcp_json_yaml_toml.schemas.scanning.expand_ide_patterns", list
        )

        locations = get_ide_schema_locations()

        assert schema_dir in locations

    def test_get_ide_schema_locations_when_multiple_env_paths_then_includes_all(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Verify multiple paths separated by os.pathsep are all included."""
        dir1 = tmp_path / "schemas1"
        dir2 = tmp_path / "schemas2"
        dir1.mkdir()
        dir2.mkdir()

        # os.pathsep is : on Unix, ; on Windows
        monkeypatch.setenv("MCP_SCHEMA_CACHE_DIRS", f"{dir1}{os.pathsep}{dir2}")
        monkeypatch.setattr(
            "mcp_json_yaml_toml.schemas.scanning.expand_ide_patterns", list
        )

        locations = get_ide_schema_locations()

        assert dir1 in locations
        assert dir2 in locations

    def test_get_ide_schema_locations_when_nonexistent_path_then_ignores(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Verify nonexistent paths from env var are ignored."""
        nonexistent = tmp_path / "does_not_exist"

        monkeypatch.setenv("MCP_SCHEMA_CACHE_DIRS", str(nonexistent))
        monkeypatch.setattr(
            "mcp_json_yaml_toml.schemas.scanning.expand_ide_patterns", list
        )

        locations = get_ide_schema_locations()

        assert nonexistent not in locations

    def test_get_ide_schema_locations_when_config_file_exists_then_loads_paths(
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
        monkeypatch.setattr(
            "mcp_json_yaml_toml.schemas.scanning.expand_ide_patterns", list
        )

        locations = get_ide_schema_locations()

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
    """Tests for IDESchemaProvider.lookup_schemas method."""

    def test_lookup_schema_when_exact_filename_then_returns_match(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Verify exact filename matching works."""
        from mcp_json_yaml_toml.schemas import (
            ExtensionSchemaMapping,
            IDESchemaIndex,
            IDESchemaProvider,
        )

        mock_index = IDESchemaIndex(
            mappings=[
                ExtensionSchemaMapping(
                    file_match=[".myconfig.json"],
                    schema_path="/path/to/schema.json",
                    extension_id="test.extension",
                )
            ]
        )
        monkeypatch.setattr(IDESchemaProvider, "get_index", lambda self: mock_index)

        provider = IDESchemaProvider()
        [result] = provider.lookup_schemas(tmp_path / ".myconfig.json")

        assert result.name == "test.extension"
        assert result.url == "file:///path/to/schema.json"
        assert result.source == "ide"

    def test_lookup_schema_when_no_match_then_returns_nothing(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Verify nothing is returned when no patterns match."""
        from mcp_json_yaml_toml.schemas import (
            ExtensionSchemaMapping,
            IDESchemaIndex,
            IDESchemaProvider,
        )

        mapping = ExtensionSchemaMapping(
            file_match=[".myconfig.json"],
            schema_path="/path/to/schema.json",
            extension_id="test.extension",
        )
        mock_index = IDESchemaIndex(mappings=[mapping])
        monkeypatch.setattr(IDESchemaProvider, "get_index", lambda self: mock_index)

        provider = IDESchemaProvider()
        assert provider.lookup_schemas(tmp_path / "unknown.json") == []

    def test_lookup_schemas_when_two_versions_are_installed_then_lists_one(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        from mcp_json_yaml_toml.schemas import (
            ExtensionSchemaMapping,
            IDESchemaIndex,
            IDESchemaProvider,
        )

        index = IDESchemaIndex(
            mappings=[
                ExtensionSchemaMapping(
                    file_match=["tool.json"],
                    schema_path=f"/ext/acme.tool-{version}/tool.schema.json",
                    extension_id="acme.tool",
                )
                for version in ("1.0.0", "1.1.0")
            ]
        )
        monkeypatch.setattr(IDESchemaProvider, "get_index", lambda self: index)

        assert len(IDESchemaProvider().lookup_schemas(tmp_path / "tool.json")) == 1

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
    def test_lookup_schema_when_manifest_has_no_publisher_then_names_folder_extension(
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

        [found] = IDESchemaProvider().lookup_schemas(tmp_path / "tool.json")

        assert found.name == extension_id


class TestIdeSchemaIntegration:
    """Integration tests for IDE schema discovery with SchemaManager."""

    def test_get_schema_info_when_ide_mapping_exists_then_finds_schema(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Verify IDE schema is found in get_schema_info_for_file lookup chain."""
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

        manager = SchemaManager(cache_dir=tmp_path / "cache")
        result = manager.get_schema_info_for_file(test_file)

        assert result is not None
        assert result.source == "ide"
        assert result.name == "test.ext"
        assert "file://" in result.url


class TestExtractSchemaUrlFromContent:
    """Tests for extract_schema_url_from_content function."""

    @pytest.mark.parametrize("name", ["app.jsonc", ".jsonc", ".lint.JSONC"])
    def test_extract_schema_url_when_jsonc_name_then_returns_url(
        self, tmp_path: Path, name: str
    ) -> None:
        """A dotfile named after its extension is still recognized as JSONC."""
        file_path = tmp_path / name
        file_path.write_text('// comment\n{"$schema": "https://example.com/s.json"}')

        assert (
            extract_schema_url_from_content(file_path) == "https://example.com/s.json"
        )

    def test_extract_schema_url_when_string_is_unterminated_then_returns_quickly(
        self, tmp_path: Path
    ) -> None:
        """A long broken string is scanned once, not once per escaped quote."""
        file_path = tmp_path / "broken.json"
        file_path.write_text('{"value": "' + r"\"" * 50_000, encoding="utf-8")

        started = time.perf_counter()
        url = extract_schema_url_from_content(file_path)

        assert url is None
        assert time.perf_counter() - started < 5


def test_schema_manager_when_config_is_not_utf8_then_starts_with_defaults(
    tmp_path: Path,
) -> None:
    config = tmp_path / "schema_config.json"
    config.write_bytes(b'{"custom_cache_dirs": ["\xff"]}')

    assert SchemaManager(cache_dir=tmp_path).config == SchemaConfig()


@pytest.mark.parametrize("reference", ["https://example.com/s.json", "local.json"])
def test_get_schema_when_schema_and_editor_files_are_not_utf8_then_finds_none(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, reference: str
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
    local_schema = tmp_path / "local.json"
    local_schema.write_bytes(not_utf8)
    config = tmp_path / "app.json"
    url = local_schema.as_uri() if reference == "local.json" else reference
    config.write_text(json.dumps({"$schema": url}), encoding="utf-8")

    with patch.object(
        httpx.HTTPTransport, "handle_request", side_effect=httpx.ConnectError("offline")
    ):
        schema = SchemaManager(cache_dir=tmp_path / "cache").get_schema_for_file(config)

    assert schema is None


def test_get_schema_when_config_file_holds_nan_then_finds_none(tmp_path: Path) -> None:
    config = tmp_path / "app.json"
    config.write_text('{"$schema": "https://example.com/s.json", "v": NaN}', "utf-8")

    served = httpx.Response(200, json={"type": "object"})

    with patch.object(httpx.HTTPTransport, "handle_request", return_value=served):
        schema = SchemaManager(cache_dir=tmp_path).get_schema_for_file(config)

    assert schema is None
