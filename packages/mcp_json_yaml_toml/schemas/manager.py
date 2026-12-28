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
from strong_typing.exception import JsonKeyError, JsonTypeError, JsonValueError
from strong_typing.serialization import json_to_object, object_to_json

from mcp_json_yaml_toml.json_utils import dump_json, load_json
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
    get_user_schema_dirs,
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

DOWNLOAD_ERRORS = (httpx.HTTPError, httpx.InvalidURL, OSError, ValueError)


def _schema_filename(url: str) -> str:
    """Get the filename a schema URL points to, always ending in .json."""
    try:
        path = urlsplit(url).path
    except ValueError:  # Such as http://[host]/
        path = url
    name = PurePosixPath(path).name or "schema"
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


def is_url(reference: str) -> bool:
    """Tell a URL from a path and from a name such as urn:acme:config."""
    return "://" in reference


def declared_id(schema: Schema) -> str:
    """Get the URL or URN that a schema gives itself, but not a relative one."""
    schema_id = schema.get("$id", schema.get("id"))  # Draft 4 has no dollar sign
    return schema_id if isinstance(schema_id, str) and ":" in schema_id else ""


def normalize_schema_url(url: str) -> str:
    """Give the URLs that serve the same schema one form."""
    url = url.removesuffix("#")
    if url.startswith("http://"):
        url = f"https://{url.removeprefix('http://')}"
    for host in ("https://www.schemastore.org/", "https://json.schemastore.org/"):
        if url.startswith(host):
            return (
                f"https://json.schemastore.org/{url[len(host) :].removesuffix('.json')}"
            )
    return url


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
    """Download JSON data, in whichever UTF encoding it uses.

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
    data: Schema = load_json(body.decode(json.detect_encoding(body)))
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
                raw_data = load_json(self.config_path.read_bytes())
                return json_to_object(SchemaConfig, raw_data)
            except (ValueError, JsonKeyError, JsonTypeError, JsonValueError) as e:
                logger.debug("Failed to load schema config: %s", e)

        return SchemaConfig()

    def _save_config(self) -> None:
        """Save schema configuration to file."""
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        self.config_path.write_bytes(
            dump_json(object_to_json(self.config), indent=2).encode()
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
            data = load_json(bytes_data)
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
                cached: Schema = load_json(catalog_path.read_bytes())
            except ValueError:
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
            stale: Schema = load_json(catalog_path.read_bytes())
        except (OSError, ValueError):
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
            path.write_bytes(dump_json(content).encode())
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
        session_path.write_bytes(dump_json(schema).encode())
        return session_path

    def _fetch_schema(self, url: str) -> Schema | None:
        """Fetch a schema from a URL, using cache if available.

        Returns:
            Parsed schema dict if available, None if fetch fails and no cache exists.
        """
        cache_path = self._get_cache_path_for_url(url)
        if self._is_cache_valid(cache_path):
            try:
                cached: Schema = load_json(cache_path.read_bytes())
            except ValueError:
                pass
            else:
                return cached

        ide_schema = self._fetch_from_ide_cache(url)
        if ide_schema is not None:
            self._write_cache(cache_path, ide_schema)
            return ide_schema

        schema: Schema | None = None
        try:
            schema = download_json(url)
            self._write_cache(cache_path, schema)
        except DOWNLOAD_ERRORS:
            if cache_path.exists():
                try:
                    stale: Schema = load_json(cache_path.read_bytes())
                except ValueError:
                    pass
                else:
                    return stale
            return None
        return schema

    def _search_hash_based_cache(
        self, cache_dir: Path, schema_url: str
    ) -> Schema | None:
        for name in editor_cache_filenames(schema_url):
            schema = self._try_load_local_schema(cache_dir / name)
            if schema is not None:
                return schema

        wanted = normalize_schema_url(schema_url)
        filename = _schema_filename(schema_url)
        try:
            # Versions of a schema can share an $id, so the file named like the URL goes first
            entries = sorted(
                cache_dir.iterdir(), key=lambda path: (path.name != filename, path.name)
            )
        except OSError:
            return None
        for entry in entries:
            try:
                if not entry.is_file():
                    continue
            except OSError:
                continue
            schema = self._try_load_local_schema(entry)
            own_id = declared_id(schema) if schema else ""
            if own_id and normalize_schema_url(own_id) == wanted:
                return schema
        return None

    def _fetch_from_ide_cache(self, schema_url: str) -> Schema | None:
        cache_dirs = get_ide_schema_locations()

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
        # Elsewhere, unrelated files share names such as package.json and config.schema.json
        for user_dir in get_user_schema_dirs():
            schema = self._try_load_local_schema(user_dir / filename)
            if schema is not None and not (
                is_url(schema_url) and is_url(declared_id(schema))
            ):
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
