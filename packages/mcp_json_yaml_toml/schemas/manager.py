"""SchemaManager -- main facade for schema discovery, caching, and association."""

from __future__ import annotations

import datetime
import hashlib
import logging
import os
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path, PurePosixPath
from typing import TYPE_CHECKING
from urllib.parse import urlsplit

import httpx
import orjson
from strong_typing.exception import JsonKeyError, JsonTypeError, JsonValueError
from strong_typing.serialization import json_to_object, object_to_json

from mcp_json_yaml_toml.schemas.ide_cache import IDESchemaProvider
from mcp_json_yaml_toml.schemas.loading import (
    _extract_schema_url_from_content,
    _match_glob_pattern,
)
from mcp_json_yaml_toml.schemas.models import (
    FileAssociation,
    SchemaCatalog,
    SchemaConfig,
    SchemaInfo,
)
from mcp_json_yaml_toml.schemas.scanning import (
    CACHE_EXPIRY_SECONDS,
    SCHEMA_STORE_CATALOG_URL,
    _get_ide_schema_locations,
    get_user_schema_dirs,
)

if TYPE_CHECKING:
    from strong_typing.core import Schema

logger = logging.getLogger(__name__)

# Names that many unrelated schemas use, so a match on the name alone proves nothing.
_GENERIC_SCHEMA_FILENAMES = frozenset({"schema.json"})

# Keeps cache filenames under the usual limit of 255 bytes, whatever the URL
_MAX_CACHE_STEM_CHARS = 50


def _schema_filename(url: str) -> str:
    """Get the filename a schema URL points to, always ending in .json."""
    name = PurePosixPath(urlsplit(url).path).name or "schema"
    return name if name.endswith(".json") else f"{name}.json"


def editor_cache_filenames(url: str) -> tuple[str, str]:
    """Get the names that vscode-yaml and VS Code give their copy of a URL's schema.

    https://github.com/redhat-developer/vscode-yaml/blob/1.23.0/src/json-schema-cache.ts#L53-L58
    https://github.com/microsoft/vscode/blob/1.151.1/extensions/json-language-features/client/src/node/schemaCache.ts#L145-L147
    """
    encoded = url.encode()
    return (
        hashlib.md5(encoded, usedforsecurity=False).hexdigest(),
        f"{hashlib.sha256(encoded).hexdigest()}.schema.json",
    )


def declared_url(schema: Schema) -> str | None:
    """Get the URL that a schema gives itself. A relative one does not say where it is."""
    schema_id = schema.get("$id", schema.get("id"))  # Draft 4 has no dollar sign
    return schema_id if isinstance(schema_id, str) and ":" in schema_id else None


def normalize_schema_url(url: str) -> str:
    """Give a Schema Store schema one URL out of the four that serve it.

    Schema Store answers on two hosts, with and without the .json suffix.
    """
    for host in ("https://www.schemastore.org/", "https://json.schemastore.org/"):
        if url.startswith(host):
            return (
                f"https://json.schemastore.org/{url[len(host) :].removesuffix('.json')}"
            )
    return url


class SchemaManager:
    """Manages JSON schemas with local caching and Schema Store integration."""

    config: SchemaConfig
    _ide_provider: IDESchemaProvider

    def __init__(self, cache_dir: Path | None = None) -> None:
        """Initialize schema manager.

        Args:
            cache_dir: Optional custom cache directory. Defaults to ~/.cache/mcp-json-yaml-toml/schemas
        """
        if cache_dir:
            self.cache_dir = cache_dir
        else:
            self.cache_dir = Path.home() / ".cache" / "mcp-json-yaml-toml" / "schemas"

        self.catalog_path = self.cache_dir / "catalog.json"
        self.config_path = self.cache_dir / "schema_config.json"
        self.config = self._load_config()
        self._ide_provider = IDESchemaProvider()
        self._session_cache: tempfile.TemporaryDirectory[str] | None = None

    def _load_config(self) -> SchemaConfig:
        """Load schema configuration from file."""
        if self.config_path.exists():
            try:
                raw_data = orjson.loads(self.config_path.read_bytes())
                return json_to_object(SchemaConfig, raw_data)
            except (
                orjson.JSONDecodeError,
                JsonKeyError,
                JsonTypeError,
                JsonValueError,
            ) as e:
                logger.debug("Failed to load schema config: %s", e)

        return SchemaConfig()

    def _save_config(self) -> None:
        """Save schema configuration to file."""
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        self.config_path.write_bytes(
            orjson.dumps(object_to_json(self.config), option=orjson.OPT_INDENT_2)
        )

    def get_catalog(self) -> SchemaCatalog | None:
        """Get the Schema Store catalog as a typed SchemaCatalog dataclass.

        Returns:
            SchemaCatalog dataclass if available, None if fetch fails and no cache exists.
        """
        raw_catalog = self._get_raw_catalog()
        if raw_catalog is None:
            return None
        try:
            return json_to_object(SchemaCatalog, raw_catalog)
        except (JsonKeyError, JsonTypeError, JsonValueError) as e:
            logger.debug("Failed to parse catalog as SchemaCatalog: %s", e)
            return None

    def get_ide_provider(self) -> IDESchemaProvider:
        """Get the IDE schema provider instance."""
        return self._ide_provider

    def _try_load_local_schema(self, schema_path: Path) -> Schema | None:
        """Attempt to load a local JSON schema file."""
        if not schema_path.exists():
            return None
        try:
            bytes_data = schema_path.read_bytes()
            if not bytes_data:
                return None
            data = orjson.loads(bytes_data)
        except (OSError, orjson.JSONDecodeError):
            return None

        if isinstance(data, dict) and all(isinstance(k, str) for k in data):
            return data
        return None

    def get_schema_path_for_file(self, file_path: Path) -> Path | None:
        """Find and return the cached schema file path for a given file.

        This fetches and caches the schema if needed, then returns the path
        to the cached schema file rather than loading it into memory.

        Args:
            file_path: Path to the file to find a schema for.

        Returns:
            Path to the cached schema file if found, None otherwise.
        """
        info = self.get_schema_info_for_file(file_path)
        if not info:
            return None

        url = info.url
        if url.startswith("file://"):
            return Path(url[7:])

        return self._fetch_schema_to_cache(url)

    def get_schema_for_file(self, file_path: Path) -> Schema | None:
        """Find and return the schema for a given file.

        Args:
            file_path: Path to the file to find a schema for.

        Returns:
            Parsed schema dict if found, None otherwise.
        """
        info = self.get_schema_info_for_file(file_path)
        if not info:
            return None

        url = info.url
        if url.startswith("file://"):
            schema_path = Path(url[7:])
            loaded = self._try_load_local_schema(schema_path)
            if loaded is not None:
                return loaded

        return self._fetch_schema(url)

    def _lookup_catalog_schema(self, file_path: Path) -> SchemaInfo | None:
        """Look up schema in the Schema Store catalog."""
        catalog = self.get_catalog()
        if not catalog:
            return None

        filename = file_path.name
        for schema_entry in catalog.schemas:
            for pattern in schema_entry.fileMatch:
                if filename == pattern:
                    return SchemaInfo(
                        name=schema_entry.name, url=schema_entry.url, source="catalog"
                    )

                if _match_glob_pattern(file_path, pattern):
                    return SchemaInfo(
                        name=schema_entry.name, url=schema_entry.url, source="catalog"
                    )
        return None

    def get_schema_info_for_file(self, file_path: Path) -> SchemaInfo | None:
        """Find and return schema information for a given file.

        Args:
            file_path: Path to the file to find a schema for.

        Returns:
            Dict with schema name, url, and source if found, None otherwise.
        """
        file_str = str(file_path.resolve())
        if file_str in self.config.file_associations:
            assoc = self.config.file_associations[file_str]
            return SchemaInfo(
                name="User Association", url=assoc.schema_url, source="user"
            )

        content_schema_url = _extract_schema_url_from_content(file_path)
        if content_schema_url:
            return SchemaInfo(
                name="In-file $schema", url=content_schema_url, source="content"
            )

        filename = file_path.name
        ide_result = self._ide_provider.lookup_schema(filename, file_path)
        if ide_result:
            return SchemaInfo(
                name=ide_result.name, url=ide_result.url, source=ide_result.source
            )

        return self._lookup_catalog_schema(file_path)

    def add_file_association(
        self, file_path: Path, schema_url: str, schema_name: str | None = None
    ) -> None:
        """Associate a file with a schema URL.

        Args:
            file_path: Path to the file.
            schema_url: URL of the schema.
            schema_name: Optional name of the schema (stored in source field).
        """
        file_str = str(file_path.resolve())
        self.config.file_associations[file_str] = FileAssociation(
            schema_url=schema_url, source=schema_name or "user"
        )
        self._save_config()

    def remove_file_association(self, file_path: Path) -> bool:
        """Remove file-to-schema association.

        Args:
            file_path: Path to the file.

        Returns:
            True if association was removed, False if it didn't exist.
        """
        file_str = str(file_path.resolve())
        if file_str in self.config.file_associations:
            del self.config.file_associations[file_str]
            self._save_config()
            return True
        return False

    def _get_raw_catalog(self) -> Schema | None:
        """Get the Schema Store catalog, using cache if available.

        Returns:
            Parsed catalog dict if available, None if fetch fails and no cache exists.
        """
        if self._is_cache_valid(self.catalog_path):
            try:
                cached: Schema = orjson.loads(self.catalog_path.read_bytes())
            except orjson.JSONDecodeError:
                pass  # Invalid cache, re-fetch
            else:
                return cached

        catalog: Schema | None = None
        try:
            response = httpx.get(SCHEMA_STORE_CATALOG_URL, timeout=10.0)
            response.raise_for_status()
            catalog = response.json()
            self._write_cache(self.catalog_path, catalog)
        except (httpx.HTTPError, httpx.InvalidURL, OSError, ValueError):
            if self.catalog_path.exists():
                try:
                    stale: Schema = orjson.loads(self.catalog_path.read_bytes())
                except orjson.JSONDecodeError:
                    pass
                else:
                    return stale
            return None
        return catalog

    def _get_cache_path_for_url(self, url: str) -> Path:
        """Get the cache path for a schema URL."""
        # Many schemas share a filename such as schema.json, so the URL's hash
        # keeps them apart.
        digest = hashlib.sha256(url.encode()).hexdigest()[:16]
        stem = Path(_schema_filename(url)).stem[:_MAX_CACHE_STEM_CHARS]
        return self.cache_dir / f"{stem}-{digest}.json"

    def _write_cache(self, path: Path, content: Schema | None) -> None:
        """Write to the cache. A cache that cannot be written only costs a refetch."""
        try:
            self.cache_dir.mkdir(parents=True, exist_ok=True)
            path.write_bytes(orjson.dumps(content))
        except OSError as e:
            logger.debug("Failed to write schema cache %s: %s", path, e)

    def _fetch_schema_to_cache(self, url: str) -> Path | None:
        """Fetch a schema and return the cache path.

        Ensures the schema is cached locally and returns the path to the cache file.

        Returns:
            Path to the cached schema file, or None if fetch fails.
        """
        cache_path = self._get_cache_path_for_url(url)

        if self._is_cache_valid(cache_path):
            return cache_path

        schema = self._fetch_schema(url)

        # A failed fetch may still leave a stale copy to use
        if cache_path.exists():
            return cache_path
        if schema is None:
            return None

        # The cache cannot be written, but the schema must still be applied
        if self._session_cache is None:
            self._session_cache = tempfile.TemporaryDirectory(prefix="mcp-schemas-")
        session_path = Path(self._session_cache.name) / cache_path.name
        session_path.write_bytes(orjson.dumps(schema))
        return session_path

    def _fetch_schema(self, url: str) -> Schema | None:
        """Fetch a schema from a URL, using cache if available.

        Returns:
            Parsed schema dict if available, None if fetch fails and no cache exists.
        """
        cache_path = self._get_cache_path_for_url(url)
        if self._is_cache_valid(cache_path):
            try:
                cached: Schema = orjson.loads(cache_path.read_bytes())
            except orjson.JSONDecodeError:
                pass
            else:
                return cached

        ide_schema = self._fetch_from_ide_cache(url)
        if ide_schema:
            self._write_cache(cache_path, ide_schema)
            return ide_schema

        schema: Schema | None = None
        try:
            response = httpx.get(url, timeout=10.0)
            response.raise_for_status()
            schema = response.json()
            self._write_cache(cache_path, schema)
        except (httpx.HTTPError, httpx.InvalidURL, OSError, ValueError):
            if cache_path.exists():
                try:
                    stale: Schema = orjson.loads(cache_path.read_bytes())
                except orjson.JSONDecodeError:
                    pass
                else:
                    return stale
            return None
        return schema

    def _search_hash_based_cache(
        self, cache_dir: Path, schema_url: str
    ) -> Schema | None:
        """Find the schema that was saved for a URL, or that gives the URL as its own."""
        for name in editor_cache_filenames(schema_url):
            schema = self._try_load_local_schema(cache_dir / name)
            if schema is not None:
                return schema

        wanted = normalize_schema_url(schema_url)
        for cached_file in cache_dir.iterdir():
            if not cached_file.is_file():
                continue
            schema = self._try_load_local_schema(cached_file)
            own_url = declared_url(schema) if schema else None
            if own_url and normalize_schema_url(own_url) == wanted:
                return schema
        return None

    def _fetch_from_ide_cache(self, schema_url: str) -> Schema | None:
        """Find a local copy of the schema at a URL.

        Unrelated files share names such as package.json and config.schema.json, so
        a file name counts only in a directory that the user added for schemas, and
        only if the schema does not give itself another URL.
        """
        cache_dirs = _get_ide_schema_locations()

        with ThreadPoolExecutor(max_workers=5) as executor:
            futures = {
                executor.submit(self._search_hash_based_cache, cache_dir, schema_url)
                for cache_dir in cache_dirs
            }

            for future in as_completed(futures):
                result = future.result()
                if result is not None:
                    for f in futures:
                        f.cancel()
                    return result

        filename = _schema_filename(schema_url)
        if filename in _GENERIC_SCHEMA_FILENAMES:
            return None
        for user_dir in get_user_schema_dirs():
            schema = self._try_load_local_schema(user_dir / filename)
            if schema and declared_url(schema) is None:
                return schema
        return None

    def _is_cache_valid(self, path: Path) -> bool:
        """Check if a cached file is valid and not expired."""
        if not path.exists():
            return False

        mtime = path.stat().st_mtime
        age = time.time() - mtime
        return age < CACHE_EXPIRY_SECONDS

    def scan_for_schema_dirs(
        self, search_paths: list[Path], max_depth: int = 5
    ) -> list[Path]:
        """Recursively scan directories for schema caches.

        Args:
            search_paths: List of directories to search.
            max_depth: Maximum directory depth to search.

        Returns:
            List of discovered schema directories.
        """
        discovered = []

        for search_path in search_paths:
            if not search_path.exists() or not search_path.is_dir():
                continue

            for root, dirs, files in os.walk(search_path):
                depth = str(root).count(os.sep) - str(search_path).count(os.sep)
                if depth > max_depth:
                    dirs[:] = []  # Don't recurse further
                    continue

                dir_path = Path(root)
                is_schema_dir = False

                if dir_path.name in {"schemas", "jsonSchemas"}:
                    is_schema_dir = True

                if "catalog.json" in files:
                    is_schema_dir = True

                if any(f.endswith(".schema.json") for f in files):
                    is_schema_dir = True

                if is_schema_dir and dir_path not in discovered:
                    discovered.append(dir_path)

        self.config.discovered_dirs = [str(p) for p in discovered]
        self.config.last_scan = datetime.datetime.now(datetime.UTC).isoformat()
        self._save_config()

        return discovered

    def add_custom_dir(self, directory: Path) -> None:
        """Add a custom schema cache directory.

        Args:
            directory: Path to schema directory.
        """
        dir_str = str(directory.expanduser().resolve())
        if dir_str not in self.config.custom_cache_dirs:
            self.config.custom_cache_dirs.append(dir_str)
            self._save_config()

    def add_custom_catalog(self, name: str, uri: str) -> None:
        """Add a custom schema catalog.

        Args:
            name: Friendly name for the catalog.
            uri: URL or file path to catalog.json.
        """
        self.config.custom_catalogs[name] = uri
        self._save_config()

    def get_config(self) -> SchemaConfig:
        """Get current schema configuration.

        Returns:
            Current config dataclass.
        """
        return self.config
