"""The files on this computer that have the content of a schema's address."""

from __future__ import annotations

import hashlib
import stat
from dataclasses import dataclass
from functools import lru_cache
from typing import TYPE_CHECKING

from mcp_json_yaml_toml.json_text import load_json_with_comments
from mcp_json_yaml_toml.schemas.loading import (
    GENERIC_SCHEMA_NAMES,
    is_url,
    normalize_schema_url,
    schema_filename,
)
from mcp_json_yaml_toml.schemas.scanning import (
    get_ide_schema_locations,
    get_user_schema_dirs,
    get_variable_schema_dirs,
    last_change,
)

if TYPE_CHECKING:
    from collections.abc import Iterator
    from pathlib import Path

    from strong_typing.core import Schema

__all__ = ["LocalCopy", "address_in", "find_copies"]

# Files that hold no schema and can be large
RECORD_SUFFIXES = frozenset({".jsonl", ".ndjson"})

# Each search reads all files in the same order. With more files than this, each address
# would be forgotten before the next search asks for it
MAX_KNOWN_FILES = 20_000


@dataclass(frozen=True)
class LocalCopy:
    """A file that has the content of a schema's address.

    Attributes:
        file: Its full path.
        only_here: Whether nobody else can be expected to have it. A folder in
            MCP_SCHEMA_CACHE_DIRS can be the same for everyone, because a CI job can set
            the variable in a file that is committed.
    """

    file: Path
    only_here: bool


def find_copies(
    url: str, *, for_everyone: bool, is_downloaded: bool
) -> Iterator[LocalCopy]:
    """Find the copies of a schema, starting with the one that counts first.

    Args:
        url: The address of the schema, or the name of a file without a folder.
        for_everyone: Whether the folders of MCP_SCHEMA_CACHE_DIRS go first, in their
            order there.
        is_downloaded: Whether the cache has a download that is not too old. It counts
            before the copies that nobody named.

    Yields:
        Each copy before the folders of the next one are read.
    """
    in_variable = get_variable_schema_dirs()
    shared = {folder.resolve() for folder in in_variable}
    # A folder of the variable can be saved here too, and would then go before the others
    first = in_variable if for_everyone else []
    user_dirs = [
        (folder.absolute(), folder.resolve() not in shared)
        for folder in [*first, *get_user_schema_dirs()]
    ]
    for folder, only_here in user_dirs:
        if file := find_in_folder(folder, url):
            yield LocalCopy(file, only_here)
    if is_downloaded:
        return
    found = [find_in_folder(folder, url) for folder in get_ide_schema_locations()]
    if files := [file.absolute() for file in found if file]:
        # An old version of an extension or a project can stay on the disk
        yield LocalCopy(max(files, key=last_change), only_here=True)

    # Files of the same name can have nothing to do with a URL, or with a path that has
    # a folder. Only a bare name asks for any file of that name.
    name = url.partition("#")[0]
    if is_url(url) or "/" in url or "\\" in url or name in GENERIC_SCHEMA_NAMES:
        return
    for folder, only_here in user_dirs:
        for filename in (name, f"{name}.json"):
            if address_in(folder / filename) is not None:
                yield LocalCopy(folder / filename, only_here)


def find_in_folder(folder: Path, url: str) -> Path | None:
    """Find the file in a folder that holds the schema of a URL."""
    for name in editor_cache_filenames(url):
        if address_in(folder / name) is not None:
            return folder / name

    wanted = normalize_schema_url(url)
    filename = schema_filename(url)
    try:
        # Versions of a schema can share an $id, so the file named like the URL goes first
        entries = sorted(
            folder.iterdir(), key=lambda path: (path.name != filename, path.name)
        )
    except OSError:
        return None
    for entry in entries:
        if entry.suffix in RECORD_SUFFIXES:
            continue
        address = address_in(entry)
        if address and normalize_schema_url(address) == wanted:
            return entry
    return None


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


def address_in(file: Path) -> str | None:
    """Get the URL or URN that the schema in a file gives itself.

    Returns:
        Empty text if it gives itself none. None if the file is missing, cannot be read,
        or holds no schema.
    """
    try:
        state = file.stat()
        if not stat.S_ISREG(state.st_mode):  # Reading a pipe could wait forever
            return None
        return read_address(file, state.st_mtime_ns, state.st_ctime_ns, state.st_size)
    except (OSError, ValueError):  # ValueError for a NUL character in the name
        return None


@lru_cache(maxsize=MAX_KNOWN_FILES)
def read_address(file: Path, written: int, changed: int, size: int) -> str | None:
    """Do what ``address_in`` does for a file that is there.

    The times and the size are only here so that a file that changed is read again.

    Raises:
        OSError: If it cannot be read.
    """
    try:
        schema = load_json_with_comments(file.read_bytes())
    except ValueError:
        return None
    if isinstance(schema, bool):
        return ""
    return declared_id(schema) if isinstance(schema, dict) else None


def declared_id(schema: Schema) -> str:
    """Get the URL or URN that a schema gives itself, but not a relative one."""
    schema_id = schema.get("$id", schema.get("id"))  # Draft 4 has no dollar sign
    return schema_id if isinstance(schema_id, str) and ":" in schema_id else ""
