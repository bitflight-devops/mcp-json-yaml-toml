"""SchemaManager -- main facade for schema discovery, caching, and association."""

from __future__ import annotations

import contextlib
import datetime
import json
import logging
import math
import os
import re
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from pathlib import Path
from typing import TYPE_CHECKING
from urllib.parse import urlsplit

import httpx

from mcp_json_yaml_toml.downloads import open_download
from mcp_json_yaml_toml.json_text import load_json_with_comments
from mcp_json_yaml_toml.json_utils import dump_json, load_json
from mcp_json_yaml_toml.schemas.catalog_files import (
    SIDE_FILE_SCHEMA,
    is_side_file,
    unusable_places,
)
from mcp_json_yaml_toml.schemas.config_file import (
    change_config,
    file_exists,
    identity,
    load_config,
    replace_file,
    retry_while_in_use,
)
from mcp_json_yaml_toml.schemas.git_files import (
    ASKS_AGAIN,
    FETCH_SECONDS,
    NOT_IN_COMMIT,
    PREFIX,
    RETRY_SECONDS,
    GitFiles,
    GitLookup,
    digest,
    parse_git_address,
)
from mcp_json_yaml_toml.schemas.ide_cache import IDESchemaProvider
from mcp_json_yaml_toml.schemas.loading import (
    NAMES_A_PART,
    extract_schema_url_from_content,
    is_url,
    local_path,
    match_in_any_folder,
    parse_catalog,
    resolve_reference,
    schema_filename,
    try_load_local_schema,
    turns_schema_off,
)
from mcp_json_yaml_toml.schemas.local_copies import address_in, find_copies
from mcp_json_yaml_toml.schemas.lookup import (
    Catalogs,
    KnownSchema,
    Step,
    best_fit,
    catalog_step,
    decide,
    each_once,
    named_step,
)
from mcp_json_yaml_toml.schemas.models import (
    FileAssociation,
    FoundSchemas,
    SchemaCatalog,
    SchemaInfo,
    Stop,
    UnusableSchemaError,
)
from mcp_json_yaml_toml.schemas.scanning import (
    CACHE_EXPIRY_SECONDS,
    SCHEMA_STORE_CATALOG_URL,
    schema_cache_dir,
)
from mcp_json_yaml_toml.schemas.shared_folders import distrust_found

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator

    from strong_typing.core import Schema

    from mcp_json_yaml_toml.schemas.config_file import FileIdentity
    from mcp_json_yaml_toml.schemas.models import Source

logger = logging.getLogger(__name__)

# Keeps cache filenames under the usual limit of 255 bytes, whatever the URL
MAX_CACHE_STEM_CHARS = 50

# The time to wait for a server to connect or send more, and for the whole download
DOWNLOAD_SECONDS = 10.0

# The ending of the file with the address of the download that is beside it
ADDRESS = ".url"

NOT_A_CATALOG = "it is missing or is not a schema catalog"

# JSON data that can be neither a schema nor a schema catalog. Everything else is a number
NO_SCHEMAS = {type(None): "null", str: "a JSON string", list: "a JSON array"}

LISTED_SOURCES = frozenset({
    "project",
    "shared",
    "computer",
    "added",
    "ide",
    "schemastore",
})

DOWNLOAD_ERRORS = (httpx.HTTPError, httpx.InvalidURL, OSError, ValueError)


def is_web_address(uri: str) -> bool:
    """Tell whether a catalog has to be downloaded."""
    return uri.startswith(("http://", "https://"))


# Stands for a part of an address that can be a secret
HIDDEN = "..."


def can_hold_login(uri: str) -> bool:
    """Tell an address with a host, also a mistyped one, from a path and a file URL."""
    scheme, _, rest = uri.partition(":")
    if scheme.lower() in {"http", "https"}:
        return True
    return rest.startswith("//") and scheme.lower() != "file"


def shown_address(uri: str) -> str:
    """Get the address of a catalog without what can be a secret.

    That is a login, a query, and what comes after an unescaped "#" in a query.
    """
    if not can_hold_login(uri):
        return uri
    unclear = f"{uri.partition(':')[0]}://{HIDDEN}"
    try:
        parts = urlsplit(uri)
        host, port = parts.hostname or "", parts.port
    except ValueError:
        return unclear
    login, at, place = parts.netloc.rpartition("@")
    # An unescaped "/" in a login makes its start look like a host, or a host and a port.
    # With an "@" before it, the start even looks like a login and a host
    after_host = f"{parts.path}{parts.query}{parts.fragment}"
    if "@" in after_host and (login or port is not None or "." not in host):
        return unclear
    return parts._replace(
        netloc=f"{at and f'{HIDDEN}@'}{place}",
        query=parts.query and HIDDEN,
        fragment=parts.fragment and HIDDEN,
    ).geturl()


def hides_a_part(address: str) -> bool:
    """Tell whether ``shown_address`` made an address, also if it was edited since."""
    try:
        parts = urlsplit(address)
    except ValueError:
        return False
    login = parts.netloc.rpartition("@")[0]
    pieces = [parts.netloc, parts.fragment, *re.split(r"[&=]", parts.query)]
    return HIDDEN in {piece.strip() for piece in [*pieces, *login.split(":")]}


def name_problems(catalog_problems: dict[str, str]) -> list[str]:
    """Say which catalogs were unavailable, and why, in a form that replies can show."""
    return [f"{shown_address(uri)}: {why}" for uri, why in catalog_problems.items()]


def named_place(uri: str) -> str:
    """Get what ``named_by`` says for an added catalog: its path, or its shown address."""
    return shown_address(uri) if is_web_address(uri) else str(local_path(uri))


def shown_place(schema: SchemaInfo) -> str:
    """Say which schema is meant, without a secret: a log can keep what ``check`` prints."""
    # The one of a Git repository can hold no login here, and its "#" begins no secret
    url = schema.url if schema.url.startswith(PREFIX) else shown_address(schema.url)
    return ", ".join(filter(None, (url, catalog_of(schema))))


def catalog_of(schema: SchemaInfo) -> str:
    """Say which catalog names a schema, and which side file leads to it, if any does."""
    places = {"named by": schema.named_by, "extended by": schema.extended_by}
    return ", ".join(f"{how} {place}" for how, place in places.items() if place)


def known_problem(schema: SchemaInfo) -> str:
    """Say why a schema cannot be used, if its address already shows that."""
    if schema.problem or schema.url.startswith(PREFIX):
        return schema.problem
    return NAMES_A_PART if names_part(schema.url) else ""


def needs_download(schema: SchemaInfo) -> bool:
    """Tell whether only a download can show that a schema cannot be used."""
    is_remote = is_web_address(schema.url) or schema.url.startswith(PREFIX)
    return is_remote and not known_problem(schema)


def names_part(url: str) -> bool:
    """Check whether a URL or path names a part of a schema, such as "s.json#/$defs/port"."""
    text = url.removesuffix("#")
    if url.startswith("file://") and file_exists(Path(text.removeprefix("file://"))):
        return False  # The file's name has a "#" that is not escaped
    return "#" in text


class WrongAnswerError(ValueError):
    """Raised when a URL gives JSON data that is not what it has to be. Its text says why."""


def is_catalog(data: Schema) -> bool:
    """Tell a schema catalog from other JSON data."""
    # Without the key, parse_catalog takes any object for an empty one
    has_schemas = isinstance(data, dict) and "schemas" in data
    return has_schemas and parse_catalog(data) is not None


def download_json(url: str) -> Schema:
    """Download a schema or a schema catalog, in whichever UTF encoding it uses.

    Raises:
        DOWNLOAD_ERRORS: If the URL does not give JSON data in time.
        WrongAnswerError: If the data is certainly neither of the two.
    """
    deadline = time.monotonic() + DOWNLOAD_SECONDS
    body = bytearray()
    with open_download(url, timeout=DOWNLOAD_SECONDS) as response:
        response.raise_for_status()
        for chunk in response.iter_bytes():
            body += chunk
            # The timeout of httpx starts again with each piece of the body
            if time.monotonic() > deadline:
                raise TimeoutError(f"{url} took longer than {DOWNLOAD_SECONDS} seconds")
    data: Schema = load_json_with_comments(body.decode(json.detect_encoding(body)))
    if not isinstance(data, dict | bool):
        sent = NO_SCHEMAS.get(type(data), "a JSON number")
        raise WrongAnswerError(
            f"the server sent {sent}, which is not a schema and not a schema catalog"
        )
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
        case httpx.InvalidURL():  # Its text can quote a part of a password
            return "the web address is not valid"
        case WrongAnswerError():
            return str(error)
        case ValueError():
            return "the server did not send valid JSON"
        case _:
            return str(error)


def download_catalog(url: str) -> Schema:
    """Download a schema catalog.

    Raises:
        DOWNLOAD_ERRORS: If the URL does not give JSON data in time.
        WrongAnswerError: If the data is not a schema catalog.
    """
    catalog = download_json(url)
    if not is_catalog(catalog):
        raise WrongAnswerError(NOT_A_CATALOG)
    return catalog


def download_path(cache_dir: Path, url: str) -> Path:
    """Get the cache file for what was downloaded from a URL."""
    # Many schemas share a filename such as schema.json, so the URL's hash
    # keeps them apart.
    stem = Path(schema_filename(url)).stem[:MAX_CACHE_STEM_CHARS]
    return cache_dir / f"{stem}-{digest(url)}.json"


def save_download(
    path: Path,
    url: str,
    content: bytes,
    there: FileIdentity | None,
    deadline: float = math.inf,
) -> bool:
    """Save what was downloaded, with its address beside it.

    Args:
        path: The file for it.
        url: Its address.
        content: What the server sent.
        there: The ``identity`` of the file from before the request. If it is another one
            now, it stays, because it can hold a newer answer.
        deadline: When ``time.monotonic`` reaches this, the file stays too.

    Returns:
        Whether the file has the content now.

    Raises:
        OSError: If it cannot be written.
    """

    def may_save() -> bool:
        return time.monotonic() <= deadline and identity(path) == there

    path.parent.mkdir(parents=True, exist_ok=True)
    # First, so that each download that is saved can be asked for again. Not if somebody
    # deleted both files meanwhile, because the address can hold a token
    holder = path.with_suffix(ADDRESS)
    replace_file(holder, url.encode(), holds_secret=True, only_if=may_save)
    is_saved = replace_file(path, content, only_if=may_save)
    return is_saved or retry_while_in_use(path.read_bytes) == content


def read_saved(path: Path) -> Schema:
    """Read a schema or catalog that was downloaded.

    Raises:
        OSError: If the file cannot be read.
        ValueError: If it is damaged.
    """
    saved: Schema = load_json(retry_while_in_use(path.read_bytes))
    return saved


def is_cache_valid(path: Path) -> bool:
    """Check if a cached file is valid and not expired."""
    try:
        changed = path.stat().st_mtime
    except (OSError, ValueError):  # ValueError for a NUL character in the name
        return False
    return time.time() - changed < CACHE_EXPIRY_SECONDS


def catalog_schemas(
    file_path: Path | None, catalog: SchemaCatalog, source: Source, named_by: str
) -> list[KnownSchema]:
    """Find the schemas of a catalog that fit a file, or all of them without a file.

    A pattern can start in any folder. A catalog can have thousands of entries, so only
    those that are found are described.
    """
    found = []
    for entry in catalog.schemas:
        fit, pattern = best_fit(file_path, entry.fileMatch, match_in_any_folder)
        if fit or file_path is None:
            schema = SchemaInfo(
                entry.name,
                entry.url,
                source,
                implied=source == "schemastore",
                named_by=named_by,
                pattern=pattern,
                description=entry.description,
            )
            found.append(KnownSchema(schema, fit, entry.fileMatch))
    return found


def assigned_outside(manager: SchemaManager, file_path: Path) -> list[SchemaInfo]:
    """Get the schemas that something outside its project assigns to a file, for a note.

    They do not count for the result. So no Git repository is asked for them, and what
    the search comes across is not told.
    """
    git_lookup = GitLookup(manager.git_files, time.monotonic())
    step = decide(manager.computer_steps(file_path, Catalogs(file_path, git_lookup)))
    return [] if step.unread else step.chosen()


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
        failed = self.failed_catalog_requests
        raw_catalog = self.get_raw_catalog(uri, failed)
        catalog = None if raw_catalog is None else parse_catalog(raw_catalog)
        if catalog is None:
            _, error = failed.get(uri, (0.0, None))
            self.catalog_problems[uri] = (
                download_problem(error) if error else NOT_A_CATALOG
            )
        else:
            self.catalog_problems.pop(uri, None)
        return catalog

    def load_custom_catalogs(self) -> dict[str, SchemaCatalog]:
        """Load the custom catalogs at the same time, without the unavailable ones.

        Returns:
            Each catalog by its whole URI, which can hold a secret.
        """
        config_uri = self.config_path.as_uri()
        try:
            config = load_config(self.config_path)
        except UnusableSchemaError as e:
            self.catalog_problems[config_uri] = str(e)
            return {}
        uris = dict.fromkeys(config.custom_catalogs.values())
        # Another server can have removed a catalog that was missing
        for uri in self.catalog_problems.keys() - {SCHEMA_STORE_CATALOG_URL, *uris}:
            self.catalog_problems.pop(uri, None)
        if not uris:
            return {}
        with ThreadPoolExecutor(max_workers=len(uris)) as executor:
            catalogs = zip(uris, executor.map(self.load_catalog, uris), strict=True)
            return {uri: catalog for uri, catalog in catalogs if catalog}

    def get_schema_path(self, schema: SchemaInfo) -> Path:
        """Get the path of a schema file, after downloading the schema if needed.

        Args:
            schema: As ``find_schemas`` or ``with_copy`` returns it. Otherwise no copy on
                this computer counts.

        Returns:
            Path to the schema file. A missing file that the user named is returned.

        Raises:
            UnusableSchemaError: If the schema has a problem, it cannot be downloaded, a
                catalog or an extension names a file that is missing, or the URL names
                only a part of a schema.
        """
        if problem := known_problem(schema):
            raise UnusableSchemaError(problem)
        if address := parse_git_address(schema.file or schema.url):
            deadline = time.monotonic() + FETCH_SECONDS
            file = self.git_files.read(address, deadline).file
            if not file:
                raise UnusableSchemaError(NOT_IN_COMMIT)
            return file
        if schema.file:
            return Path(schema.file)
        if schema.url.startswith("file://"):
            path = local_path(schema.url)
            if schema.source in LISTED_SOURCES and not file_exists(path):
                raise UnusableSchemaError("the file does not exist")
            return path

        try:
            return self.fetch_schema_to_cache(schema.url)
        except UnusableSchemaError as e:
            if not schema.looked_in:
                raise
            raise UnusableSchemaError(f"{e}. {schema.looked_in}") from e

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
                implied=False,
                problem="this file holds the user schema associations and cannot be "
                "read. Correct it, or delete it to start without them",
            )
        saved = config.file_associations.get(str(file_path.resolve()))
        if saved is None or not saved.schema_url:
            return None
        url = resolve_reference(saved.schema_url, file_path)
        return SchemaInfo("User schema association", url, "user", implied=False)

    def find_schemas(
        self,
        file_path: Path,
        schema_url: str | None = None,
        git_deadline: float | None = None,
        *,
        looks_for_catalogs: bool = False,
        for_everyone: bool = False,
        name_in: Callable[[Path], str | None] = extract_schema_url_from_content,
    ) -> FoundSchemas:
        """Find the schemas that a file could have.

        An explicit schema comes before any implied one: in this call, in the file, in a
        project schema association, or on this computer.

        Args:
            file_path: File to find schemas for.
            schema_url: Schema chosen for this call.
            git_deadline: When ``time.monotonic`` reaches this, no Git repository is
                asked any more. Without it, this search has FETCH_SECONDS.
            looks_for_catalogs: Whether to find out which of the catalogs and folders
                that the file itself names cannot be used, if it is a side file.
            for_everyone: Whether to leave out what is outside the project, and the copies
                that only this computer has, so that somebody else with the same files gets
                the same schema.
            name_in: What tells which schema the file names itself. A caller that has
                read the file can answer without a second reading.

        Returns:
            The schemas that fit best. The URL of one in a Git repository has the full
            commit.
        """
        if git_deadline is None:
            git_deadline = time.monotonic() + FETCH_SECONDS
        git_lookup = GitLookup(self.git_files, git_deadline)
        catalogs = Catalogs(file_path, git_lookup, for_everyone=for_everyone)
        step = decide(self.steps(file_path, schema_url, catalogs, name_in))
        located = [catalogs.locate(schema) for schema in step.chosen()]
        schemas = each_once(git_lookup.at_commits(located))
        if len(schemas) == 1:
            schemas = [
                self.with_copy(schemas[0], git_lookup, for_everyone=for_everyone)
            ]
        if len(schemas) == 1 and schemas[0].is_outside and not step.unread:
            [used] = schemas
            git_lookup.told["outside_the_project"][used.url] = (
                catalog_of(used) or "saved for this file"
            )
        if for_everyone and not step.is_assigned():
            left_out = assigned_outside(self, file_path)
            if left_out:
                shown = "; ".join(map(shown_place, left_out))
                git_lookup.told["left_out"][str(file_path)] = shown
        unread = []
        if looks_for_catalogs and is_side_file(file_path):
            unread = unusable_places(file_path, git_lookup)
        return FoundSchemas(
            schemas, step.candidates(), step.missed, git_lookup.notes, unread, step.stop
        )

    def with_copy(
        self, schema: SchemaInfo, git_lookup: GitLookup, *, for_everyone: bool = False
    ) -> SchemaInfo:
        """Name the copy on this computer that gives a schema its content, if one does.

        Args:
            schema: As ``Catalogs.locate`` returns it. A file of the project counts
                before each copy.
            git_lookup: Gets the note about the copy.
            for_everyone: Whether to leave out the copies that only this computer has.
        """
        is_file = schema.file or schema.url.startswith(("file://", PREFIX))
        if is_file or known_problem(schema):
            return schema
        download = download_path(self.cache_dir, schema.url)
        copies = find_copies(
            schema.url,
            for_everyone=for_everyone,
            # A damaged one is of no use, and fetch_schema skips it
            is_downloaded=is_cache_valid(download) and address_in(download) is not None,
        )
        left_out = None
        for copy in copies:
            if for_everyone and copy.only_here:
                left_out = left_out or copy.file
                continue
            told = (
                git_lookup.told["copies_only_on_this_computer"]
                if copy.only_here
                else git_lookup.told["copies_from_cache_dirs"]
            )
            told[str(copy.file)] = shown_address(schema.url)
            return replace(schema, file=str(copy.file))
        if not left_out:
            return schema
        why = f"The check leaves out {left_out}, a copy that only this computer has"
        looked_in = f"{schema.looked_in}. {why}" if schema.looked_in else why
        return replace(schema, looked_in=looked_in)

    def steps(
        self,
        file_path: Path,
        schema_url: str | None,
        catalogs: Catalogs,
        name_in: Callable[[Path], str | None] = extract_schema_url_from_content,
    ) -> Iterator[Step]:
        """Search for the schemas of a file, starting with what counts first.

        Yields:
            What each place names, before the next place is read.
        """
        file_path = file_path.absolute()
        if ".." in file_path.parts:
            # A pattern for a folder fits no path with '..', but it can fit a link's name
            file_path = file_path.parent.resolve() / file_path.name
        if schema_url:
            url = resolve_reference(schema_url, file_path)
            yield named_step(
                SchemaInfo("Chosen in this call", url, "call", implied=False)
            )
        if is_side_file(file_path):
            # This server reads the file, so no other schema can say what it may hold
            url = SIDE_FILE_SCHEMA.as_uri()
            yield named_step(SchemaInfo("The side file", url, "server", implied=False))
            return
        in_file = name_in(file_path)
        if turns_schema_off(in_file):
            why = "The file turns its schema off with $schema=none"
            yield Step(stop=Stop("content", why))
        elif in_file:
            url = resolve_reference(in_file, file_path)
            yield named_step(
                SchemaInfo(
                    "In-file $schema",
                    url,
                    "content",
                    implied=False,
                    named_by=str(file_path),
                )
            )

        yield from map(catalog_step, catalogs.levels("project"))
        if not catalogs.for_everyone:
            yield from self.computer_steps(file_path, catalogs)
        root = catalogs.find_root("project", "computer")
        if stop := catalogs.find_stop():
            both = f"{stop.why}. {root.why}" if root else stop.why
            yield Step(stop=replace(stop, why=both))
        yield self.public_step(file_path)
        if root:
            yield Step(stop=root)

    def computer_steps(
        self, file_path: Path | None, catalogs: Catalogs
    ) -> Iterator[Step]:
        """Search what is outside the project. Without a file, all schemas count.

        No other place says what belongs to it. A local copy of a schema does not: it has
        the content of an address, and links no file to it.

        Yields:
            The schema that is saved for the file, then those of the folders outside its
            project, and then those of the added catalogs.
        """
        if file_path and (saved := self.user_association(file_path)):
            yield named_step(saved)
        yield from map(catalog_step, catalogs.levels("computer"))
        known = [
            known
            for uri, catalog in self.load_custom_catalogs().items()
            for known in catalog_schemas(file_path, catalog, "added", named_place(uri))
        ]
        problems = self.catalog_problems.items()
        missed = {uri: why for uri, why in problems if uri != SCHEMA_STORE_CATALOG_URL}
        yield Step(known, missed=missed)

    def public_step(self, file_path: Path | None) -> Step:
        """Search editor extensions and Schema Store. Without a file, all schemas count."""
        schema_store = self.load_catalog(SCHEMA_STORE_CATALOG_URL) or SchemaCatalog()
        extensions = []
        for named, patterns in self.ide_provider.schemas():
            fit, pattern = best_fit(file_path, patterns, match_in_any_folder)
            if fit or file_path is None:
                schema = replace(named, pattern=pattern)
                extensions.append(KnownSchema(schema, fit, patterns))
        public = catalog_schemas(
            file_path, schema_store, "schemastore", SCHEMA_STORE_CATALOG_URL
        )
        problems = self.catalog_problems.items()
        missed = {uri: why for uri, why in problems if uri == SCHEMA_STORE_CATALOG_URL}
        return Step([*extensions, *public], missed=missed)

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

    def get_raw_catalog(
        self, uri: str, failed: dict[str, tuple[float, Exception]]
    ) -> Schema | None:
        """Get a catalog, using the cache if it was downloaded before.

        Args:
            uri: URL, file URL, or file path of the catalog.
            failed: The requests that failed. A new failure is added.

        Returns:
            Parsed catalog dict if available, None if fetch fails and no cache exists.
        """
        if not is_web_address(uri):
            return try_load_local_schema(local_path(uri))

        catalog_path = self.catalog_cache_path(uri)
        if is_cache_valid(catalog_path):
            try:
                cached = read_saved(catalog_path)
            except (OSError, ValueError):
                pass  # Invalid cache, re-fetch
            else:
                return cached

        failed_at, _ = failed.get(uri, (-math.inf, None))
        if time.monotonic() - failed_at > RETRY_SECONDS:
            there = identity(catalog_path)
            try:
                catalog = download_catalog(uri)
            except DOWNLOAD_ERRORS as e:
                failed[uri] = (time.monotonic(), e)
            else:
                self.write_cache(catalog_path, uri, catalog, there)
                return catalog

        try:
            return read_saved(catalog_path)
        except (OSError, ValueError):
            return None

    def catalog_cache_path(self, url: str) -> Path:
        """Get the cache path for a catalog URL."""
        if url == SCHEMA_STORE_CATALOG_URL:
            return self.catalog_path
        return download_path(self.cache_dir, url)

    def write_cache(
        self, path: Path, url: str, content: Schema | None, there: FileIdentity | None
    ) -> None:
        """Do what ``save_download`` does. If that fails, it only costs a refetch."""
        try:
            save_download(path, url, dump_json(content).encode(), there)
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
        cache_path = download_path(self.cache_dir, url)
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

    def fetch_schema(self, url: str) -> Schema:
        """Fetch a schema from a URL, using cache if available.

        A local copy does not count here. For a schema that another one links to, it can
        belong to another project, and nothing would tell the user.

        Args:
            url: Address of the schema.

        Returns:
            Parsed schema dict.

        Raises:
            UnusableSchemaError: If the fetch fails and no cache exists.
        """
        if not is_url(url):
            raise UnusableSchemaError("it is not a URL, and there is no such file")
        cache_path = download_path(self.cache_dir, url)
        if is_cache_valid(cache_path):
            try:
                cached = read_saved(cache_path)
            except (OSError, ValueError):
                pass
            else:
                return cached

        there = identity(cache_path)
        try:
            schema = download_unless_failed(url, self.failed_downloads)
            self.write_cache(cache_path, url, schema, there)
        except DOWNLOAD_ERRORS as e:
            if cache_path.exists():
                try:
                    return read_saved(cache_path)
                except (OSError, ValueError):
                    pass
            raise UnusableSchemaError(f"{download_problem(e)} {ASKS_AGAIN}") from e
        return schema

    def scan_for_schema_dirs(
        self, search_paths: list[Path], max_depth: int = 5
    ) -> tuple[list[Path], dict[str, str]]:
        """Recursively scan directories for schema caches.

        Args:
            search_paths: List of directories to search.
            max_depth: Maximum directory depth to search.

        Returns:
            The directories that it saved, and why it did not save each other one.
        """
        discovered: list[Path] = []
        not_trusted: dict[str, str] = {}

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

                if not is_schema_dir or dir_path in discovered:
                    continue
                if problem := distrust_found(dir_path, search_path):
                    not_trusted[str(dir_path)] = problem
                else:
                    discovered.append(dir_path)
                    not_trusted.pop(str(dir_path), None)

        with change_config(self.config_path) as config:
            config.discovered_dirs = [str(p) for p in discovered]
            config.last_scan = datetime.datetime.now(datetime.UTC).isoformat()

        return discovered, not_trusted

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
        """Add a custom schema catalog. Its next use asks the server for it again.

        Args:
            name: Friendly name for the catalog. The same name replaces its URI.
            uri: URL or file path to catalog.json. The shown address of the catalog that
                already has the name stands for the whole one.

        Returns:
            The URI that was saved, with the full path of a file.

        Raises:
            ValueError: If the URI can be no address of a catalog.
        """
        scheme, _, rest = uri.partition(":")
        if not rest.startswith("//"):
            if scheme.lower() in {"http", "https"}:
                raise ValueError("A web address starts with https:// or http://")
            uri = str(Path(uri).expanduser().resolve())
        with change_config(self.config_path) as config:
            saved = config.custom_catalogs.get(name, "")
            # The caller may know only the form without the login
            if can_hold_login(uri) and hides_a_part(uri):
                if uri != shown_address(saved):
                    raise ValueError(
                        f"{shown_address(uri)} stands for an address that is not saved as "
                        f"{name}. Pass the whole address"
                    )
                uri = saved
            config.custom_catalogs[name] = uri
        self.failed_catalog_requests.pop(uri, None)
        self.catalog_problems.clear()
        # The next use then asks the server, and if that fails, the saved copy counts
        with contextlib.suppress(OSError):
            os.utime(self.catalog_cache_path(uri), (0, 0))
        return uri
