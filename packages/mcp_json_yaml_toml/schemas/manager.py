"""SchemaManager -- main facade for schema discovery, caching, and association."""

from __future__ import annotations

import contextlib
import datetime
import hashlib
import json
import logging
import os
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path, PurePosixPath
from typing import TYPE_CHECKING
from urllib.parse import unquote, urlsplit
from urllib.request import url2pathname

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
    SchemaEntry,
    SchemaInfo,
)
from mcp_json_yaml_toml.schemas.scanning import (
    CACHE_EXPIRY_SECONDS,
    SCHEMA_STORE_CATALOG_URL,
    get_ide_schema_locations,
    schema_cache_dir,
)

if TYPE_CHECKING:
    from collections.abc import Iterator

    from strong_typing.core import Schema

logger = logging.getLogger(__name__)

# Names that many unrelated schemas use, so a match on the name alone proves nothing.
_GENERIC_SCHEMA_FILENAMES = frozenset({"schema.json"})

# Keeps cache filenames under the usual limit of 255 bytes, whatever the URL
_MAX_CACHE_STEM_CHARS = 50

# The time to wait for a server to connect or send more, and for the whole download
DOWNLOAD_SECONDS = 10.0

# A server that does not answer costs DOWNLOAD_SECONDS, so each lookup must not try again
CATALOG_RETRY_SECONDS = 60

DOWNLOAD_ERRORS = (
    httpx.HTTPError,
    httpx.InvalidURL,
    OSError,
    RecursionError,  # JSON that is nested too deeply
    ValueError,
)


def _schema_filename(url: str) -> str:
    """Get the filename a schema URL points to, always ending in .json."""
    try:
        path = urlsplit(url).path
    except ValueError:  # Such as http://[host]/
        path = url
    name = PurePosixPath(path).name or "schema"
    return name if name.endswith(".json") else f"{name}.json"


def local_path(uri: str) -> Path:
    """Get the path that a file URL or a plain path names."""
    text = uri.removeprefix("file://")
    path = Path(text)
    if text == uri or path_exists(path):
        return path
    try:
        return Path(url2pathname(text))
    except (OSError, ValueError):  # From Python 3.14, for file:////server/share
        return Path(unquote(text))


def path_exists(path: Path) -> bool:
    """Check whether a path exists. One that cannot be checked does not."""
    try:
        return path.exists()
    except OSError:  # Such as a name that is too long
        return False


def download_json(url: str) -> Schema:
    """Download JSON data.

    Raises:
        DOWNLOAD_ERRORS: If the URL does not give JSON data in time.
    """
    deadline = time.monotonic() + DOWNLOAD_SECONDS
    body = bytearray()
    with httpx.stream("GET", url, timeout=DOWNLOAD_SECONDS) as response:
        response.raise_for_status()
        for chunk in response.iter_bytes():
            body += chunk
            # The timeout of httpx starts again with each piece of the body
            if time.monotonic() > deadline:
                raise TimeoutError(f"{url} took longer than {DOWNLOAD_SECONDS} seconds")
    data: Schema = json.loads(body)
    return data


def download_catalog(url: str) -> Schema | None:
    """Download a schema catalog, or return None if the URL does not give one."""
    try:
        catalog = download_json(url)
    except DOWNLOAD_ERRORS:
        return None
    return None if parse_catalog(catalog) is None else catalog


def parse_catalog(raw_catalog: Schema) -> SchemaCatalog | None:
    """Read a schema catalog from JSON data, or return None if it is not one."""
    try:
        return json_to_object(SchemaCatalog, raw_catalog)
    except (JsonKeyError, JsonTypeError, JsonValueError) as e:
        logger.debug("Failed to parse catalog: %s", e)
        return None


class SchemaManager:
    """Manages JSON schemas with local caching and Schema Store integration."""

    config: SchemaConfig
    _ide_provider: IDESchemaProvider

    def __init__(self, cache_dir: Path | None = None) -> None:
        """Initialize schema manager.

        Args:
            cache_dir: Optional custom cache directory. Defaults to schema_cache_dir()
        """
        self.cache_dir = cache_dir or schema_cache_dir()
        self.catalog_path = self.cache_dir / "catalog.json"
        self.config_path = self.cache_dir / "schema_config.json"
        self.config = self._load_config()
        self._ide_provider = IDESchemaProvider()
        self._session_cache: tempfile.TemporaryDirectory[str] | None = None
        self.failed_catalog_requests: dict[str, float] = {}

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

    def load_catalog(self, uri: str) -> SchemaCatalog | None:
        """Load a schema catalog from a URL, a file URL, or a file path.

        Returns:
            The catalog, or None if it is unavailable and no copy is cached.
        """
        raw_catalog = self._get_raw_catalog(uri)
        return None if raw_catalog is None else parse_catalog(raw_catalog)

    def load_custom_catalogs(self) -> list[SchemaCatalog]:
        """Load the custom catalogs at the same time, without the unavailable ones."""
        uris = dict.fromkeys(self.config.custom_catalogs.values())
        if not uris:
            return []
        with ThreadPoolExecutor(max_workers=len(uris)) as executor:
            catalogs = executor.map(self.load_catalog, uris)
            return [catalog for catalog in catalogs if catalog]

    def catalog_entries(self) -> Iterator[SchemaEntry]:
        """List the schemas in every catalog, the custom ones first.

        Yields:
            Each schema of the custom catalogs, then each schema of Schema Store.
        """
        for catalog in self.load_custom_catalogs():
            yield from catalog.schemas
        schema_store = self.load_catalog(SCHEMA_STORE_CATALOG_URL)
        if schema_store:
            yield from schema_store.schemas

    def get_ide_provider(self) -> IDESchemaProvider:
        """Get the IDE schema provider instance."""
        return self._ide_provider

    def _try_load_local_schema(self, schema_path: Path) -> Schema | None:
        """Attempt to load a local JSON schema file."""
        try:
            if not schema_path.is_file():  # Reading a pipe could wait forever
                return None
            bytes_data = schema_path.read_bytes()
            if not bytes_data:
                return None
            data = orjson.loads(bytes_data)
        except (OSError, ValueError):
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
            Path to the schema file. None if no schema is found, or if a catalog names
            one that is unavailable. A missing file that the user named is returned.
        """
        info = self.get_schema_info_for_file(file_path)
        if not info:
            return None

        url = info.url
        if url.startswith("file://"):
            path = local_path(url)
            is_unavailable = info.source == "catalog" and not path_exists(path)
            return None if is_unavailable else path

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
            schema_path = local_path(url)
            loaded = self._try_load_local_schema(schema_path)
            if loaded is not None:
                return loaded

        return self._fetch_schema(url)

    def _lookup_catalog_schema(self, file_path: Path) -> SchemaInfo | None:
        """Look up a file's schema in the catalogs."""
        for schema_entry in self.catalog_entries():
            for pattern in schema_entry.fileMatch:
                if file_path.name == pattern or _match_glob_pattern(file_path, pattern):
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

    def _get_raw_catalog(self, uri: str) -> Schema | None:
        """Get a catalog, using the cache if it was downloaded before.

        Returns:
            Parsed catalog dict if available, None if fetch fails and no cache exists.
        """
        if not uri.startswith(("http://", "https://")):
            return self._try_load_local_schema(local_path(uri))

        catalog_path = self.catalog_cache_path(uri)
        if self._is_cache_valid(catalog_path):
            try:
                cached: Schema = orjson.loads(catalog_path.read_bytes())
            except orjson.JSONDecodeError:
                pass  # Invalid cache, re-fetch
            else:
                return cached

        failed_at = self.failed_catalog_requests.get(uri)
        if failed_at is None or time.monotonic() - failed_at > CATALOG_RETRY_SECONDS:
            catalog = download_catalog(uri)
            if catalog is not None:
                self._write_cache(catalog_path, catalog)
                return catalog
            self.failed_catalog_requests[uri] = time.monotonic()

        try:
            stale: Schema = orjson.loads(catalog_path.read_bytes())
        except (OSError, orjson.JSONDecodeError):
            return None
        return stale

    def catalog_cache_path(self, url: str) -> Path:
        """Get the cache path for a catalog URL."""
        if url == SCHEMA_STORE_CATALOG_URL:
            return self.catalog_path
        return self._get_cache_path_for_url(url)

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
            # orjson does not write integers above 64 bits
            path.write_text(json.dumps(content), encoding="utf-8")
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

        ide_schema = self._fetch_from_ide_cache(_schema_filename(url), schema_url=url)
        if ide_schema:
            self._write_cache(cache_path, ide_schema)
            return ide_schema

        schema: Schema | None = None
        try:
            schema = download_json(url)
            self._write_cache(cache_path, schema)
        except DOWNLOAD_ERRORS:
            if cache_path.exists():
                try:
                    stale: Schema = orjson.loads(cache_path.read_bytes())
                except orjson.JSONDecodeError:
                    pass
                else:
                    return stale
            return None
        return schema

    def _normalize_schema_url(self, url: str) -> str:
        """Normalize schema URL for comparison.

        Handles domain variants between www.schemastore.org and json.schemastore.org.
        """
        return url.replace(
            "https://www.schemastore.org/", "https://json.schemastore.org/"
        )

    def _urls_match(self, url1: str, url2: str) -> bool:
        """Check if two schema URLs match, handling domain variants."""
        if url1 == url2:
            return True

        normalized1 = self._normalize_schema_url(url1)
        normalized2 = self._normalize_schema_url(url2)

        if normalized1 == normalized2:
            return True

        filename1 = url1.rsplit("/", maxsplit=1)[-1]
        filename2 = url2.rsplit("/", maxsplit=1)[-1]

        return (
            filename1 == filename2
            and filename1.endswith(".json")
            and filename1 not in _GENERIC_SCHEMA_FILENAMES
        )

    def _search_hash_based_cache(
        self, cache_dir: Path, schema_url: str
    ) -> Schema | None:
        """Search hash-based cache (vscode-yaml style) by checking $id in content."""
        if not cache_dir.exists():
            return None

        for cached_file in cache_dir.iterdir():
            if not cached_file.is_file():
                continue
            try:
                content = orjson.loads(cached_file.read_bytes())
                if isinstance(content, dict):
                    schema_id = content.get("$id")
                    if isinstance(schema_id, str) and self._urls_match(
                        schema_id, schema_url
                    ):
                        return content
            except (orjson.JSONDecodeError, OSError):
                continue
        return None

    def _fetch_from_ide_cache(
        self, schema_filename: str, schema_url: str | None = None
    ) -> Schema | None:
        """Try to find schema in IDE cache locations using concurrent checking.

        Searches for schemas by:
        1. Exact filename match (e.g., github-workflow.json)
        2. Schema $id field match for hash-based caches (e.g., vscode-yaml)
        """
        cache_dirs = get_ide_schema_locations()

        def try_load_schema(cache_dir: Path) -> Schema | None:
            schema_path = cache_dir / schema_filename
            if (
                schema_filename not in _GENERIC_SCHEMA_FILENAMES
                and schema_path.exists()
            ):
                try:
                    loaded: Schema = orjson.loads(schema_path.read_bytes())
                except orjson.JSONDecodeError:
                    pass
                else:
                    return loaded

            if schema_url:
                return self._search_hash_based_cache(cache_dir, schema_url)
            return None

        with ThreadPoolExecutor(max_workers=5) as executor:
            futures = {
                executor.submit(try_load_schema, cache_dir): cache_dir
                for cache_dir in cache_dirs
            }

            for future in as_completed(futures):
                result = future.result()
                if result is not None:
                    for f in futures:
                        f.cancel()
                    return result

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
        """Add a custom schema catalog, and forget any copy that was downloaded before.

        Args:
            name: Friendly name for the catalog. The same name replaces its URI.
            uri: URL or file path to catalog.json.
        """
        if "://" not in uri:
            uri = str(Path(uri).expanduser().resolve())
        self.config.custom_catalogs[name] = uri
        self._save_config()
        self.failed_catalog_requests.pop(uri, None)
        with contextlib.suppress(OSError):
            self.catalog_cache_path(uri).unlink(missing_ok=True)

    def get_config(self) -> SchemaConfig:
        """Get current schema configuration.

        Returns:
            Current config dataclass.
        """
        return self.config
