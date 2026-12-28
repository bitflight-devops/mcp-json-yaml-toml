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
from mcp_json_yaml_toml.schemas.ide_cache import _build_ide_schema_index
from mcp_json_yaml_toml.schemas.loading import _extract_schema_url_from_content
from mcp_json_yaml_toml.schemas.models import SchemaConfig
from mcp_json_yaml_toml.schemas.scanning import (
    _expand_ide_patterns,
    _load_default_ide_patterns,
    get_ide_schema_locations,
)


class TestLoadDefaultIdePatterns:
    """Tests for _load_default_ide_patterns function."""

    def test_load_default_ide_patterns_when_called_then_contains_home_expansion(
        self,
    ) -> None:
        """Verify patterns use ~ for home directory."""
        patterns = _load_default_ide_patterns()

        home_patterns = [p for p in patterns if p.startswith("~")]
        assert len(home_patterns) > 0


class TestExpandIdePatterns:
    """Tests for _expand_ide_patterns function."""

    def test_expand_ide_patterns_when_path_missing_then_returns_empty_list(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Paths that do not exist are left out."""
        monkeypatch.setattr(
            "mcp_json_yaml_toml.schemas.scanning._load_default_ide_patterns",
            lambda: [str(tmp_path / "missing")],
        )

        assert _expand_ide_patterns() == []

    def test_expand_ide_patterns_when_direct_path_then_returns_it(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Verify a path without a wildcard is returned as it is."""
        schema_dir = tmp_path / "schemas"
        schema_dir.mkdir()

        test_pattern = str(tmp_path / "schemas")
        monkeypatch.setattr(
            "mcp_json_yaml_toml.schemas.scanning._load_default_ide_patterns",
            lambda: [test_pattern],
        )

        locations = _expand_ide_patterns()

        assert schema_dir in locations

    def test_expand_ide_patterns_when_wildcard_then_matches_multiple(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Verify wildcard patterns match multiple directories."""
        for name in ["schema1", "schema2", "schema3"]:
            (tmp_path / name).mkdir()

        test_pattern = str(tmp_path / "schema*")
        monkeypatch.setattr(
            "mcp_json_yaml_toml.schemas.scanning._load_default_ide_patterns",
            lambda: [test_pattern],
        )

        locations = _expand_ide_patterns()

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
            "mcp_json_yaml_toml.schemas.scanning._expand_ide_patterns", list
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
            "mcp_json_yaml_toml.schemas.scanning._expand_ide_patterns", list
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
            "mcp_json_yaml_toml.schemas.scanning._expand_ide_patterns", list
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
            "mcp_json_yaml_toml.schemas.scanning._expand_ide_patterns", list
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
        manager.get_ide_provider().get_index()

        saved = tmp_path / ".cache" / "mcp-json-yaml-toml" / "schemas"
        assert {path.name for path in saved.iterdir()} == {
            "ide_schema_index.json",
            "schema_config.json",
        }


class TestSchemaManagerFetchFromIdeCache:
    """Tests for SchemaManager._fetch_from_ide_cache method."""

    def test_fetch_from_ide_cache_when_schema_present_then_returns_schema(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Verify schema is found when present in IDE cache."""
        cache_dir = tmp_path / "ide_cache"
        cache_dir.mkdir()

        schema_data = {"type": "object", "properties": {"name": {"type": "string"}}}
        schema_file = cache_dir / "test.schema.json"
        schema_file.write_text(json.dumps(schema_data))

        monkeypatch.setattr(
            "mcp_json_yaml_toml.schemas.manager.get_ide_schema_locations",
            lambda: [cache_dir],
        )

        manager = SchemaManager(cache_dir=tmp_path / "manager_cache")
        result = manager._fetch_from_ide_cache("test.schema.json")

        assert result is not None
        assert result["type"] == "object"

    def test_fetch_from_ide_cache_when_schema_missing_then_returns_none(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Verify None returned when schema not in any cache."""
        cache_dir = tmp_path / "empty_cache"
        cache_dir.mkdir()

        monkeypatch.setattr(
            "mcp_json_yaml_toml.schemas.manager.get_ide_schema_locations",
            lambda: [cache_dir],
        )

        manager = SchemaManager(cache_dir=tmp_path / "manager_cache")
        result = manager._fetch_from_ide_cache("nonexistent.schema.json")

        assert result is None

    def test_fetch_from_ide_cache_when_invalid_json_then_returns_none(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Verify invalid JSON files are skipped gracefully."""
        cache_dir = tmp_path / "bad_cache"
        cache_dir.mkdir()

        bad_schema = cache_dir / "bad.schema.json"
        bad_schema.write_text("{ not valid json")

        monkeypatch.setattr(
            "mcp_json_yaml_toml.schemas.manager.get_ide_schema_locations",
            lambda: [cache_dir],
        )

        manager = SchemaManager(cache_dir=tmp_path / "manager_cache")
        result = manager._fetch_from_ide_cache("bad.schema.json")

        assert result is None

    def test_fetch_from_ide_cache_when_multiple_dirs_then_searches_all(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Verify all cache directories are searched."""
        cache1 = tmp_path / "cache1"
        cache1.mkdir()

        cache2 = tmp_path / "cache2"
        cache2.mkdir()
        schema_data = {"type": "string"}
        (cache2 / "found.schema.json").write_text(json.dumps(schema_data))

        monkeypatch.setattr(
            "mcp_json_yaml_toml.schemas.manager.get_ide_schema_locations",
            lambda: [cache1, cache2],
        )

        manager = SchemaManager(cache_dir=tmp_path / "manager_cache")
        result = manager._fetch_from_ide_cache("found.schema.json")

        assert result is not None
        assert result["type"] == "string"

    def test_fetch_from_ide_cache_when_domain_variant_then_finds_by_id(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Verify schema found when $id uses different domain than query URL."""
        # Hash-based cache directory (vscode-yaml style)
        cache_dir = tmp_path / "ide_cache"
        cache_dir.mkdir()

        schema_data = {
            "$id": "https://json.schemastore.org/github-workflow.json",
            "type": "object",
            "properties": {"name": {"type": "string"}},
        }
        schema_file = cache_dir / "abc123hash"
        schema_file.write_text(json.dumps(schema_data))

        monkeypatch.setattr(
            "mcp_json_yaml_toml.schemas.manager.get_ide_schema_locations",
            lambda: [cache_dir],
        )

        manager = SchemaManager(cache_dir=tmp_path / "manager_cache")

        # The catalog URL uses www.schemastore.org
        result = manager._fetch_from_ide_cache(
            "github-workflow.json",
            schema_url="https://www.schemastore.org/github-workflow.json",
        )

        assert result is not None
        assert result["$id"] == "https://json.schemastore.org/github-workflow.json"
        assert result["type"] == "object"

    def test_fetch_from_ide_cache_when_different_domain_then_finds_by_filename(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Verify schema found by filename when domains differ completely."""
        cache_dir = tmp_path / "ide_cache"
        cache_dir.mkdir()

        schema_data = {
            "$id": "https://example.com/schemas/my-schema.json",
            "type": "boolean",
        }
        schema_file = cache_dir / "xyz789hash"
        schema_file.write_text(json.dumps(schema_data))

        monkeypatch.setattr(
            "mcp_json_yaml_toml.schemas.manager.get_ide_schema_locations",
            lambda: [cache_dir],
        )

        manager = SchemaManager(cache_dir=tmp_path / "manager_cache")

        result = manager._fetch_from_ide_cache(
            "my-schema.json", schema_url="https://other-domain.org/my-schema.json"
        )

        assert result is not None
        assert result["type"] == "boolean"


class TestParseExtensionSchemas:
    """Tests for extension schema parsing through _build_ide_schema_index public API."""

    def test_build_ide_schema_index_when_json_validation_then_parses_correctly(
        self, tmp_path: Path
    ) -> None:
        """Verify jsonValidation entries are parsed correctly via _build_ide_schema_index."""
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

        index = _build_ide_schema_index([tmp_path])

        assert len(index.mappings) == 1
        assert index.mappings[0].file_match == [".myconfig.json"]
        assert index.mappings[0].schema_path == str(schema_file.resolve())
        assert index.mappings[0].extension_id == "testpub.my-extension"

    def test_build_ide_schema_index_when_array_file_match_then_preserves_array(
        self, tmp_path: Path
    ) -> None:
        """Verify fileMatch arrays are preserved via _build_ide_schema_index."""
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

        index = _build_ide_schema_index([tmp_path])

        assert len(index.mappings) == 1
        assert index.mappings[0].file_match == [".config1.json", ".config2.json"]

    def test_build_ide_schema_index_when_missing_schema_file_then_skips(
        self, tmp_path: Path
    ) -> None:
        """Verify mappings to non-existent schema files are skipped via _build_ide_schema_index."""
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

        index = _build_ide_schema_index([tmp_path])

        assert len(index.mappings) == 0

    def test_build_ide_schema_index_when_yaml_validation_then_parses_correctly(
        self, tmp_path: Path
    ) -> None:
        """Verify yamlValidation entries are also parsed via _build_ide_schema_index."""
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

        index = _build_ide_schema_index([tmp_path])

        assert len(index.mappings) == 1
        assert index.mappings[0].file_match == [".myconfig.yaml"]


class TestLookupIdeSchema:
    """Tests for IDESchemaProvider.lookup_schema method."""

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
        result = provider.lookup_schema(".myconfig.json", tmp_path / ".myconfig.json")

        assert result is not None
        assert result.name == "test.extension"
        assert result.url == "file:///path/to/schema.json"
        assert result.source == "ide"

    def test_lookup_schema_when_no_match_then_returns_none(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Verify None is returned when no patterns match."""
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
        result = provider.lookup_schema("unknown.json", tmp_path / "unknown.json")

        assert result is None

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

        found = IDESchemaProvider().lookup_schema("tool.json", tmp_path / "tool.json")

        assert found is not None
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
    """Tests for _extract_schema_url_from_content function."""

    @pytest.mark.parametrize("name", ["app.jsonc", ".jsonc", ".lint.JSONC"])
    def test_extract_schema_url_when_jsonc_name_then_returns_url(
        self, tmp_path: Path, name: str
    ) -> None:
        """A dotfile named after its extension is still recognized as JSONC."""
        file_path = tmp_path / name
        file_path.write_text('// comment\n{"$schema": "https://example.com/s.json"}')

        assert (
            _extract_schema_url_from_content(file_path) == "https://example.com/s.json"
        )

    def test_extract_schema_url_when_string_is_unterminated_then_returns_quickly(
        self, tmp_path: Path
    ) -> None:
        """A long broken string is scanned once, not once per escaped quote."""
        file_path = tmp_path / "broken.json"
        file_path.write_text('{"value": "' + r"\"" * 50_000, encoding="utf-8")

        started = time.perf_counter()
        url = _extract_schema_url_from_content(file_path)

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

    with patch.object(httpx, "get", side_effect=httpx.ConnectError("offline")):
        schema = SchemaManager(cache_dir=tmp_path / "cache").get_schema_for_file(config)

    assert schema is None


def test_get_schema_when_config_file_holds_nan_then_finds_none(tmp_path: Path) -> None:
    config = tmp_path / "app.json"
    config.write_text('{"$schema": "https://example.com/s.json", "v": NaN}', "utf-8")

    served = httpx.Response(
        200,
        json={"type": "object"},
        request=httpx.Request("GET", "https://example.com"),
    )

    with patch.object(httpx, "get", return_value=served):
        schema = SchemaManager(cache_dir=tmp_path).get_schema_for_file(config)

    assert schema is None
