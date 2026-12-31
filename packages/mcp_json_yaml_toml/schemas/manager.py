"""SchemaManager -- main facade for schema discovery, caching, and association."""

from __future__ import annotations

import contextlib
import datetime
import hashlib
import itertools
import json
import logging
import math
import os
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from pathlib import Path, PurePosixPath
from typing import TYPE_CHECKING
from urllib.parse import unquote, urlsplit
from urllib.request import url2pathname

import httpx
from strong_typing.exception import JsonKeyError, JsonTypeError, JsonValueError
from strong_typing.serialization import json_to_object

from mcp_json_yaml_toml.json_text import load_json_with_comments
from mcp_json_yaml_toml.json_utils import dump_json, load_json
from mcp_json_yaml_toml.schemas.config_file import (
    change_config,
    file_exists,
    load_config,
    replace_file,
)
from mcp_json_yaml_toml.schemas.git_files import (
    CATALOG_PATH,
    ON_THIS_COMPUTER,
    RETRY_SECONDS,
    GitFiles,
    GitLookup,
    digest,
    leads_to_catalog,
    parse_git_address,
    without_login,
)
from mcp_json_yaml_toml.schemas.ide_cache import IDESchemaProvider
from mcp_json_yaml_toml.schemas.loading import (
    NAMES_A_PART,
    best_matches,
    extract_schema_url_from_content,
    match_from_top,
    normalize_schema_url,
    turns_schema_off,
)
from mcp_json_yaml_toml.schemas.models import (
    FileAssociation,
    FoundSchemas,
    SchemaCatalog,
    SchemaEntry,
    SchemaInfo,
    UnusableSchemaError,
)
from mcp_json_yaml_toml.schemas.scanning import (
    CACHE_EXPIRY_SECONDS,
    SCHEMA_STORE_CATALOG_URL,
    get_ide_schema_locations,
    get_user_schema_dirs,
    last_change,
    schema_cache_dir,
)

if TYPE_CHECKING:
    from collections.abc import Iterator

    from strong_typing.core import Schema

logger = logging.getLogger(__name__)

# Names that many unrelated schemas use, so a match on the name alone proves nothing.
GENERIC_SCHEMA_NAMES = frozenset({"schema", "schema.json"})

# Files that hold no schema and can be large
RECORD_SUFFIXES = frozenset({".jsonl", ".ndjson"})

# Keeps cache filenames under the usual limit of 255 bytes, whatever the URL
MAX_CACHE_STEM_CHARS = 50

# The time to wait for a server to connect or send more, and for the whole download
DOWNLOAD_SECONDS = 10.0

# The time to fetch from all Git repositories that lead to the schema of a file, or to
# those of all files of an edit. A download can follow, and the hook of Pi and OMP waits 25
# seconds for its check
FETCH_SECONDS = 8.0

NOT_A_CATALOG = "it is missing or is not a schema catalog"

DOWNLOAD_ERRORS = (httpx.HTTPError, httpx.InvalidURL, OSError, ValueError)


def schema_filename(url: str) -> str:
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


def local_path(uri: str) -> Path:
    """Get the path that a file URL or a plain path names."""
    if not uri.startswith("file://"):
        return Path(uri)
    # An empty part means the whole schema. Python before 3.14 takes it as the name's end
    text = uri.removeprefix("file://").removesuffix("#")
    try:
        path = Path(url2pathname(text))
    except (OSError, ValueError):  # From Python 3.14, for file:////server/share
        path = Path(unquote(text))
    # A person can write a file URL without escapes
    return Path(text) if not file_exists(path) and file_exists(Path(text)) else path


def resolve_reference(reference: str, file_path: Path) -> str:
    """Turn a path to an existing schema into a file URL.

    Args:
        reference: URL or path. A path can have escapes such as %20.
        file_path: The file that names the schema. A relative path starts in its folder.

    Returns:
        A file URL if the path leads to a file, with the part of the schema that the
        reference names after "#". Otherwise the reference as it is.
    """
    if is_url(reference):
        return reference
    name, _, part = reference.partition("#")
    folder = file_path.resolve().parent
    for text in (unquote(name), name):
        # As in a URL, ".." takes away the folder before it, also if that is a link
        path = Path(os.path.normpath(folder / text))
        if file_exists(path):
            return path.as_uri() + (f"#{part}" if part else "")
    return reference


def names_part(url: str) -> bool:
    """Check whether a URL or path names a part of a schema, such as "s.json#/$defs/port"."""
    text = url.removesuffix("#")
    if url.startswith("file://") and file_exists(Path(text.removeprefix("file://"))):
        return False  # The file's name has a "#" that is not escaped
    return "#" in text


class NotACatalogError(ValueError):
    """Raised when a URL gives JSON data that is not a schema catalog."""


def download_json(url: str) -> Schema:
    """Download JSON data, in whichever UTF encoding it uses.

    Raises:
        DOWNLOAD_ERRORS: If the URL does not give JSON data in time.
    """
    deadline = time.monotonic() + DOWNLOAD_SECONDS
    body = bytearray()
    with httpx.stream(
        "GET", url, follow_redirects=True, timeout=DOWNLOAD_SECONDS
    ) as response:
        response.raise_for_status()
        for chunk in response.iter_bytes():
            body += chunk
            # The timeout of httpx starts again with each piece of the body
            if time.monotonic() > deadline:
                raise TimeoutError(f"{url} took longer than {DOWNLOAD_SECONDS} seconds")
    data: Schema = load_json_with_comments(body.decode(json.detect_encoding(body)))
    return data


def download_unless_failed(
    url: str, failed: dict[str, tuple[float, Exception]]
) -> Schema:
    """Download JSON data, or raise the same error again if that failed just now.

    Raises:
        DOWNLOAD_ERRORS: If the URL does not give JSON data in time.
    """
    failed_at, problem = failed.get(url, (0.0, None))
    if problem is not None and time.monotonic() - failed_at < RETRY_SECONDS:
        raise problem.with_traceback(None)
    try:
        return download_json(url)
    except DOWNLOAD_ERRORS as e:
        failed[url] = (time.monotonic(), e)
        raise


def download_problem(error: Exception) -> str:
    """Say in a few words why a download failed."""
    match error:
        case httpx.HTTPStatusError():
            return f"the server answered HTTP {error.response.status_code}"
        case httpx.TimeoutException() | TimeoutError():
            return "the server took too long"
        case NotACatalogError():
            return str(error)
        case ValueError():
            return "the server did not send valid JSON"
        case _:
            return str(error)


def download_catalog(url: str) -> Schema:
    """Download a schema catalog.

    Raises:
        DOWNLOAD_ERRORS: If the URL does not give JSON data in time.
        NotACatalogError: If the data is not a schema catalog.
    """
    catalog = download_json(url)
    if parse_catalog(catalog) is None:
        raise NotACatalogError(NOT_A_CATALOG)
    return catalog


def parse_catalog(raw_catalog: Schema) -> SchemaCatalog | None:
    """Read a schema catalog from JSON data, or return None if it is not one."""
    try:
        return json_to_object(SchemaCatalog, raw_catalog)
    except (JsonKeyError, JsonTypeError, JsonValueError) as e:
        logger.debug("Failed to parse catalog: %s", e)
        return None


def try_load_local_schema(schema_path: Path) -> Schema | None:
    """Attempt to load a local JSON schema file."""
    try:
        if not schema_path.is_file():  # Reading a pipe could wait forever
            return None
        bytes_data = schema_path.read_bytes()
        if not bytes_data:
            return None
        data = load_json_with_comments(bytes_data)
    except (OSError, ValueError):
        return None

    if isinstance(data, dict) and all(isinstance(k, str) for k in data):
        return data
    return None


def find_copy(folder: Path, schema_url: str) -> tuple[Path, Schema] | None:
    """Find the file in a folder that holds the schema of a URL, and load it."""
    for name in editor_cache_filenames(schema_url):
        schema = try_load_local_schema(folder / name)
        if schema is not None:
            return folder / name, schema

    wanted = normalize_schema_url(schema_url)
    filename = schema_filename(schema_url)
    try:
        # Versions of a schema can share an $id, so the file named like the URL goes first
        entries = sorted(
            folder.iterdir(), key=lambda path: (path.name != filename, path.name)
        )
    except OSError:
        return None
    for entry in entries:
        try:
            if not entry.is_file() or entry.suffix in RECORD_SUFFIXES:
                continue
        except OSError:
            continue
        schema = try_load_local_schema(entry)
        if not schema:
            continue
        own_id = declared_id(schema)
        if own_id and normalize_schema_url(own_id) == wanted:
            return entry, schema
    return None


def find_user_copy(schema_url: str) -> Path | None:
    """Find the file that holds a schema in the folders that the user named."""
    for folder in get_user_schema_dirs():
        copy = find_copy(folder, schema_url)
        if copy is not None:
            return copy[0].absolute()
    return None


def fetch_from_ide_cache(schema_url: str) -> Schema | None:
    """Find a schema that an editor or a scan already has on this machine."""
    # An old version of an extension or a project can stay on the disk
    copies = [find_copy(folder, schema_url) for folder in get_ide_schema_locations()]
    found = max(
        filter(None, copies), key=lambda copy: last_change(copy[0]), default=None
    )
    if found is not None:
        return found[1]

    # Files of the same name can have nothing to do with a URL, or with a path that has
    # a folder. Only a bare name asks for any file of that name.
    if is_url(schema_url) or "/" in schema_url or "\\" in schema_url:
        return None
    name = schema_url.partition("#")[0]
    if name in GENERIC_SCHEMA_NAMES:
        return None
    for user_dir in get_user_schema_dirs():
        for filename in (name, f"{name}.json"):
            schema = try_load_local_schema(user_dir / filename)
            if schema is not None:
                return schema
    return None


def is_cache_valid(path: Path) -> bool:
    """Check if a cached file is valid and not expired."""
    if not path.exists():
        return False

    mtime = path.stat().st_mtime
    age = time.time() - mtime
    return age < CACHE_EXPIRY_SECONDS


def catalog_schemas(
    catalog: SchemaCatalog, *, guessed: bool
) -> Iterator[tuple[SchemaInfo, list[str]]]:
    """List the schemas of a catalog, each with its file patterns.

    Yields:
        Each schema, marked as a guess or not.
    """
    for entry in catalog.schemas:
        schema = SchemaInfo(
            name=entry.name, url=entry.url, source="catalog", guessed=guessed
        )
        yield schema, entry.fileMatch


def named_catalog(
    entry: SchemaEntry, catalog: SchemaInfo, name: Path, named_by: str
) -> SchemaInfo | None:
    """Get the catalog that an entry of another one leads to for a file, if it does.

    Without patterns, nobody knows for which files it was meant. Then the catalog with
    the entry is returned with that problem.
    """
    if not entry.fileMatch:
        entry_name = entry.name or without_login(entry.url)
        problem = (
            f'its entry "{entry_name}" leads to another catalog and has no fileMatch, '
            'which says for which files. "**" stands for all files'
        )
        return replace(catalog, problem=problem)
    if any(match_from_top(name, pattern) for pattern in entry.fileMatch):
        return replace(catalog, name=entry.name, url=entry.url, named_by=named_by)
    return None


def read_project_catalog(file: Path) -> list[SchemaEntry]:
    """Read the entries of a catalog that a project keeps.

    Raises:
        UnusableSchemaError: If the file is not a catalog.
    """
    raw_catalog = try_load_local_schema(file)
    catalog = None if raw_catalog is None else parse_catalog(raw_catalog)
    if catalog is None:
        raise UnusableSchemaError(
            "this file is not a catalog in the format of SchemaStore.org"
        )
    return catalog.schemas


def match_catalogs(
    name: Path, project_catalog: Path, git_lookup: GitLookup
) -> list[SchemaInfo]:
    """Find the schemas of a file in a project's catalog, or in those that it leads to.

    The schemas of all catalogs at the same distance count alike. Only if none fits, the
    catalogs that they name for the file are read.

    Args:
        name: Path of the file from the folder that the patterns start in.
        project_catalog: The project's own catalog.
        git_lookup: Reads the catalogs in other repositories.
    """
    url = project_catalog.as_uri()
    catalogs = [
        SchemaInfo("The project schema associations", url, "catalog", guessed=False)
    ]
    known = set()
    while catalogs:
        schemas: list[tuple[SchemaInfo, list[str]]] = []
        further: dict[str, SchemaInfo] = {}
        for catalog in catalogs:
            if catalog.problem:
                return [catalog]
            if catalog.url in known:
                continue
            known.add(catalog.url)
            address = parse_git_address(catalog.url)
            named_by = catalog.url if address else ""
            try:
                entries = read_project_catalog(
                    git_lookup.files.read(address, git_lookup.deadline).file
                    if address
                    else project_catalog
                )
            except UnusableSchemaError as e:
                return [replace(catalog, problem=str(e))]
            for entry in entries:
                if not leads_to_catalog(entry.url):
                    url = (
                        address.beside(entry.url)
                        if address
                        else resolve_reference(entry.url, project_catalog)
                    )
                    is_local = address and url.lower().startswith("file:")
                    problem = ON_THIS_COMPUTER if is_local else ""
                    schema = replace(
                        catalog,
                        name=entry.name,
                        url=url,
                        problem=problem,
                        named_by=named_by,
                    )
                    schemas.append((schema, entry.fileMatch))
                elif named := named_catalog(entry, catalog, name, named_by):
                    further.setdefault(named.url, named)
        if found := best_matches(name, schemas, match_from_top):
            return found
        catalogs = git_lookup.at_commits(list(further.values()))
    return []


def match_project_associations(
    file_path: Path, git_lookup: GitLookup
) -> list[SchemaInfo]:
    """Find the schemas that a project's own associations give a file.

    They apply to the files below their project's folder, up to the top of a Git
    repository. Of several catalogs, the closest one that fits the file counts. A
    catalog that cannot be read is returned in place of a schema, so that no other
    schema takes over.
    """
    path = file_path.resolve()
    for folder in path.parents:
        catalog = folder / CATALOG_PATH
        if file_exists(catalog):
            name = path.relative_to(folder)
            if found := match_catalogs(name, catalog, git_lookup):
                return found
        if (folder / ".git").exists():
            break
    return []


class SchemaManager:
    """Manages JSON schemas with local caching and Schema Store integration."""

    ide_provider: IDESchemaProvider

    def __init__(self, cache_dir: Path | None = None) -> None:
        """Initialize schema manager.

        Args:
            cache_dir: Optional custom cache directory. Defaults to schema_cache_dir()
        """
        self.cache_dir = (cache_dir or schema_cache_dir()).absolute()
        self.catalog_path = self.cache_dir / "catalog.json"
        self.config_path = self.cache_dir / "schema_config.json"
        self.ide_provider = IDESchemaProvider()
        self.git_files = GitFiles(self.cache_dir / "git")
        self.session_cache: tempfile.TemporaryDirectory[str] | None = None
        self.failed_catalog_requests: dict[str, tuple[float, Exception]] = {}
        self.failed_downloads: dict[str, tuple[float, Exception]] = {}
        # Why each catalog that the last lookup needed was unavailable, by its URL
        self.catalog_problems: dict[str, str] = {}

    def load_catalog(self, uri: str) -> SchemaCatalog | None:
        """Load a schema catalog from a URL, a file URL, or a file path.

        Returns:
            The catalog, or None if it is unavailable and no copy is cached. Then
            ``catalog_problems`` says why.
        """
        raw_catalog = self.get_raw_catalog(uri)
        catalog = None if raw_catalog is None else parse_catalog(raw_catalog)
        if catalog is None:
            _, error = self.failed_catalog_requests.get(uri, (0.0, None))
            self.catalog_problems[uri] = (
                download_problem(error) if error else NOT_A_CATALOG
            )
        else:
            self.catalog_problems.pop(uri, None)
        return catalog

    def load_custom_catalogs(self) -> list[SchemaCatalog]:
        """Load the custom catalogs at the same time, without the unavailable ones."""
        config_uri = self.config_path.as_uri()
        try:
            config = load_config(self.config_path)
        except UnusableSchemaError as e:
            self.catalog_problems[config_uri] = str(e)
            return []
        uris = dict.fromkeys(config.custom_catalogs.values())
        # Another server can have removed a catalog that was missing
        for uri in self.catalog_problems.keys() - {SCHEMA_STORE_CATALOG_URL, *uris}:
            self.catalog_problems.pop(uri, None)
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

    def get_schema_path(self, schema: SchemaInfo) -> Path:
        """Get the path of a schema file, after downloading the schema if needed.

        Returns:
            Path to the schema file. A missing file that the user named is returned.

        Raises:
            UnusableSchemaError: If the schema has a problem, it cannot be downloaded, a
                catalog names a file that is missing, or the URL names only a part of a
                schema.
        """
        if schema.problem:
            raise UnusableSchemaError(schema.problem)
        if address := parse_git_address(schema.url):
            deadline = time.monotonic() + FETCH_SECONDS
            return self.git_files.read(address, deadline).file
        if names_part(schema.url):
            raise UnusableSchemaError(NAMES_A_PART)
        if schema.url.startswith("file://"):
            path = local_path(schema.url)
            if schema.source == "catalog" and not file_exists(path):
                raise UnusableSchemaError("the file does not exist")
            return path

        # Servers with other folders share the cache, so the user's copy stays out of it
        return find_user_copy(schema.url) or self.fetch_schema_to_cache(schema.url)

    def user_association(self, file_path: Path) -> SchemaInfo | None:
        """Get the schema that is saved for a file.

        Returns:
            None if none is saved. If the user schema associations cannot be read, their
            file with the problem, so that no other schema takes over.
        """
        try:
            config = load_config(self.config_path)
        except UnusableSchemaError:
            return SchemaInfo(
                "The user schema associations",
                self.config_path.as_uri(),
                "user",
                guessed=False,
                problem="this file holds the user schema associations and cannot be "
                "read. Correct it, or delete it to start without them",
            )
        saved = config.file_associations.get(str(file_path.resolve()))
        if saved is None or not saved.schema_url:
            return None
        url = resolve_reference(saved.schema_url, file_path)
        return SchemaInfo("User schema association", url, "user", guessed=False)

    def find_schemas(
        self,
        file_path: Path,
        schema_url: str | None = None,
        git_deadline: float | None = None,
    ) -> FoundSchemas:
        """Find the schemas that a file could have.

        A schema that somebody chose comes before any guess: in this call, in a user
        schema association, in the file, in a project schema association, or in a
        catalog that the user added.

        Args:
            file_path: File to find schemas for.
            schema_url: Schema chosen for this call.
            git_deadline: When ``time.monotonic`` reaches this, no Git repository is
                asked any more. Without it, this search has FETCH_SECONDS.

        Returns:
            The schemas that fit best. The URL of one in a Git repository has the full
            commit.
        """
        if git_deadline is None:
            git_deadline = time.monotonic() + FETCH_SECONDS
        git_lookup = GitLookup(self.git_files, git_deadline)
        found = git_lookup.at_commits(self.search(file_path, schema_url, git_lookup))
        # Two refs can lead to the same commit
        schemas = list({schema.url: schema for schema in found}.values())
        # Repositories that were asked together fail in any order
        return FoundSchemas(schemas, dict(sorted(git_lookup.old_copies.items())))

    def search(
        self, file_path: Path, schema_url: str | None, git_lookup: GitLookup
    ) -> list[SchemaInfo]:
        """Find the schemas that a file could have, as they are named."""
        if schema_url:
            url = resolve_reference(schema_url, file_path)
            named = SchemaInfo("Chosen in this call", url, "call", guessed=False)
        else:
            named = self.user_association(file_path)
        if not named and (in_file := extract_schema_url_from_content(file_path)):
            if turns_schema_off(in_file):
                return []
            url = resolve_reference(in_file, file_path)
            named = SchemaInfo("In-file $schema", url, "content", guessed=False)
        if named:
            return [named]

        in_project = match_project_associations(file_path, git_lookup)
        if in_project:
            return in_project

        added = (
            catalog_schemas(catalog, guessed=False)
            for catalog in self.load_custom_catalogs()
        )
        chosen = best_matches(file_path, itertools.chain.from_iterable(added))
        if chosen:
            return chosen

        schema_store = self.load_catalog(SCHEMA_STORE_CATALOG_URL) or SchemaCatalog()
        return best_matches(
            file_path,
            itertools.chain(
                self.ide_provider.schemas(), catalog_schemas(schema_store, guessed=True)
            ),
        )

    def get_schema_info_for_file(self, file_path: Path) -> SchemaInfo | None:
        """Get the schema of a file, or None if it has none or several fit equally."""
        schemas = self.find_schemas(file_path).schemas
        return schemas[0] if len(schemas) == 1 else None

    def add_file_association(
        self, file_path: Path, schema_url: str, schema_name: str | None = None
    ) -> None:
        """Save the user schema association of a file.

        Args:
            file_path: Path to the file.
            schema_url: URL of the schema.
            schema_name: Optional name of the schema (stored in source field).

        Raises:
            UnusableSchemaError: If the URL is a Git address that must not be used.
        """
        parse_git_address(schema_url)
        file_str = str(file_path.resolve())
        with change_config(self.config_path) as config:
            config.file_associations[file_str] = FileAssociation(
                schema_url=schema_url, source=schema_name or "user"
            )

    def remove_file_association(self, file_path: Path) -> bool:
        """Remove the user schema association of a file.

        Args:
            file_path: Path to the file.

        Returns:
            True if an association was removed, False if there was none.
        """
        file_str = str(file_path.resolve())
        with change_config(self.config_path) as config:
            return config.file_associations.pop(file_str, None) is not None

    def get_raw_catalog(self, uri: str) -> Schema | None:
        """Get a catalog, using the cache if it was downloaded before.

        Returns:
            Parsed catalog dict if available, None if fetch fails and no cache exists.
        """
        if not uri.startswith(("http://", "https://")):
            return try_load_local_schema(local_path(uri))

        catalog_path = self.catalog_cache_path(uri)
        if is_cache_valid(catalog_path):
            try:
                cached: Schema = load_json(catalog_path.read_bytes())
            except ValueError:
                pass  # Invalid cache, re-fetch
            else:
                return cached

        failed_at, _ = self.failed_catalog_requests.get(uri, (-math.inf, None))
        if time.monotonic() - failed_at > RETRY_SECONDS:
            try:
                catalog = download_catalog(uri)
            except DOWNLOAD_ERRORS as e:
                self.failed_catalog_requests[uri] = (time.monotonic(), e)
            else:
                self.write_cache(catalog_path, catalog)
                return catalog

        try:
            stale: Schema = load_json(catalog_path.read_bytes())
        except (OSError, ValueError):
            return None
        return stale

    def catalog_cache_path(self, url: str) -> Path:
        """Get the cache path for a catalog URL."""
        if url == SCHEMA_STORE_CATALOG_URL:
            return self.catalog_path
        return self.get_cache_path_for_url(url)

    def get_cache_path_for_url(self, url: str) -> Path:
        """Get the cache path for a schema URL."""
        # Many schemas share a filename such as schema.json, so the URL's hash
        # keeps them apart.
        stem = Path(schema_filename(url)).stem[:MAX_CACHE_STEM_CHARS]
        return self.cache_dir / f"{stem}-{digest(url)}.json"

    def write_cache(self, path: Path, content: Schema | None) -> None:
        """Write to the cache. A cache that cannot be written only costs a refetch."""
        try:
            self.cache_dir.mkdir(parents=True, exist_ok=True)
            replace_file(path, dump_json(content).encode())
        except OSError as e:
            logger.debug("Failed to write schema cache %s: %s", path, e)

    def fetch_schema_to_cache(self, url: str) -> Path:
        """Fetch a schema and return the cache path.

        Ensures the schema is cached locally and returns the path to the cache file.

        Returns:
            Path to the cached schema file.

        Raises:
            UnusableSchemaError: If the fetch fails and no cache exists.
        """
        cache_path = self.get_cache_path_for_url(url)
        schema = self.fetch_schema(url)

        # A failed fetch may still leave a stale copy to use
        if cache_path.exists():
            return cache_path

        # The cache cannot be written, but the schema must still be applied
        if self.session_cache is None:
            self.session_cache = tempfile.TemporaryDirectory(prefix="mcp-schemas-")
        session_path = Path(self.session_cache.name) / cache_path.name
        session_path.write_bytes(dump_json(schema).encode())
        return session_path

    def fetch_schema(self, url: str, *, linked: bool = False) -> Schema:
        """Fetch a schema from a URL, using cache if available.

        Args:
            url: Address of the schema.
            linked: Whether another schema links to it. Then the local copies of
                editors and of the user are not used: they can belong to another
                project, and nothing would tell the user.

        Returns:
            Parsed schema dict.

        Raises:
            UnusableSchemaError: If the fetch fails and no cache exists.
        """
        cache_path = self.get_cache_path_for_url(url)
        if linked:
            # The other file can hold a local copy
            cache_path = cache_path.with_name(f"linked-{cache_path.name}")
        # What a path or a name finds on this machine can change at any time
        if is_url(url) and is_cache_valid(cache_path):
            try:
                cached: Schema = load_json(cache_path.read_bytes())
            except (OSError, ValueError):
                pass
            else:
                return cached

        ide_schema = None if linked else fetch_from_ide_cache(url)
        if ide_schema is not None:
            self.write_cache(cache_path, ide_schema)
            return ide_schema
        if not is_url(url):
            raise UnusableSchemaError("it is not a URL, and there is no such file")

        try:
            schema = download_unless_failed(url, self.failed_downloads)
            self.write_cache(cache_path, schema)
        except DOWNLOAD_ERRORS as e:
            if cache_path.exists():
                try:
                    stale: Schema = load_json(cache_path.read_bytes())
                except (OSError, ValueError):
                    pass
                else:
                    return stale
            raise UnusableSchemaError(
                f"{download_problem(e)} (the next try is a minute after a failed one)"
            ) from e
        return schema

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

        with change_config(self.config_path) as config:
            config.discovered_dirs = [str(p) for p in discovered]
            config.last_scan = datetime.datetime.now(datetime.UTC).isoformat()

        return discovered

    def add_custom_dir(self, directory: Path) -> None:
        """Add a custom schema cache directory.

        Args:
            directory: Path to schema directory.
        """
        dir_str = str(directory.expanduser().resolve())
        with change_config(self.config_path) as config:
            if dir_str not in config.custom_cache_dirs:
                config.custom_cache_dirs.append(dir_str)

    def add_custom_catalog(self, name: str, uri: str) -> str:
        """Add a custom schema catalog, and forget any copy that was downloaded before.

        Args:
            name: Friendly name for the catalog. The same name replaces its URI.
            uri: URL or file path to catalog.json.

        Returns:
            The URI that was saved, with the full path of a file.
        """
        if "://" not in uri:
            uri = str(Path(uri).expanduser().resolve())
        with change_config(self.config_path) as config:
            config.custom_catalogs[name] = uri
        self.failed_catalog_requests.pop(uri, None)
        self.catalog_problems.clear()
        with contextlib.suppress(OSError):
            self.catalog_cache_path(uri).unlink(missing_ok=True)
        return uri
