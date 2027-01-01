"""The schema files beside a catalog, by the address in each."""

from __future__ import annotations

import functools
import posixpath
import re
import stat
from dataclasses import dataclass, field, replace
from pathlib import Path, PurePath, PurePosixPath
from typing import TYPE_CHECKING
from urllib.parse import unquote

from mcp_json_yaml_toml.json_text import load_json_with_comments
from mcp_json_yaml_toml.schemas.catalog_files import SIDE_FILE_PATH
from mcp_json_yaml_toml.schemas.config_file import retry_while_in_use
from mcp_json_yaml_toml.schemas.git_files import IS_A_LINK, parse_git_address
from mcp_json_yaml_toml.schemas.loading import (
    GENERIC_SCHEMA_NAMES,
    local_path,
    normalize_schema_url,
)
from mcp_json_yaml_toml.schemas.models import UnusableSchemaError
from mcp_json_yaml_toml.schemas.shared_folders import distrust

if TYPE_CHECKING:
    from strong_typing.core import Schema

    from mcp_json_yaml_toml.schemas.git_files import GitAddress, GitLookup

__all__ = ["OwnFiles", "read_own_files"]

# The ending of a JSON file that can hold a schema. What follows another dot can be a version
ENDING = re.compile(r"\.(json|jsonc|jsonschema)$", re.IGNORECASE)


@dataclass
class OwnFiles:
    """The schema files beside a catalog, by their paths on the disk or in the commit.

    Attributes:
        by_address: The files for each URL or URN that a schema there has as its $id.
        unread: Why a file cannot be read, for each of these.
        unlisted: Why nobody knows the files of the folder. Empty if they are known.
    """

    by_address: dict[str, list[PurePath]] = field(default_factory=dict)
    unread: dict[PurePath, str] = field(default_factory=dict)
    unlisted: str = ""

    def add(self, place: PurePath, file: Path) -> None:
        """Add a file by the address in it.

        Args:
            place: Its path, as ``find`` gives it.
            file: Where to read it, which can be a copy.
        """
        try:
            state = file.stat()
            if stat.S_ISDIR(state.st_mode):
                return
            address = read_address(
                file, state.st_mtime_ns, state.st_ctime_ns, state.st_size
            )
        except (OSError, ValueError) as e:
            self.unread[place] = str(e)
            return
        if address:
            self.by_address.setdefault(normalize_schema_url(address), []).append(place)

    def find(self, url: str) -> PurePath | None:
        """Choose the file for the address of a schema.

        Versions of a schema can share an $id, so the file that is named like the address
        goes first. Nobody knows the address of one that cannot be read, so for that file
        the name counts.
        """
        path = re.split(r"[?#]", url)[0]
        name = unquote(re.split(r"[/:]", path)[-1])
        stem = ENDING.sub("", name)
        files = [
            file
            for file in self.unread
            if ENDING.sub("", file.name) == stem and stem not in GENERIC_SCHEMA_NAMES
        ]
        files += self.by_address.get(normalize_schema_url(url), [])
        return min(
            files,
            key=lambda file: (
                file.name != name,
                ENDING.sub("", file.name) != stem,
                file.name,
            ),
            default=None,
        )


def read_own_files(catalog: str, git_lookup: GitLookup) -> OwnFiles:
    """Read the schema files beside a catalog, but not those in subfolders.

    Args:
        catalog: Its URL, with the full commit if it is in a Git repository.
        git_lookup: Reads the files of a commit.
    """
    if address := parse_git_address(catalog):
        return read_files_in_commit(address, git_lookup)
    return read_files_on_disk(local_path(catalog))


def read_files_in_commit(catalog: GitAddress, git_lookup: GitLookup) -> OwnFiles:
    """Read the schema files beside a catalog in another repository."""
    path = PurePosixPath(catalog.path)
    side_file = path.parent.parent / SIDE_FILE_PATH
    folder = replace(catalog, path=posixpath.dirname(catalog.path))
    own = OwnFiles()
    try:
        files = git_lookup.files.read_folder(folder, ENDING, git_lookup.deadline)
    except UnusableSchemaError as e:
        own.unlisted = str(e)
        return own
    for name, file in files.items():
        place = PurePosixPath(name)
        if place in {path, side_file}:
            continue
        if file:
            own.add(place, file)
        else:
            own.unread[place] = IS_A_LINK
    return own


def read_files_on_disk(catalog: Path) -> OwnFiles:
    """Read the schema files beside a catalog on this computer.

    Somebody can name a catalog that lies in a folder such as /tmp itself. Then files that
    other users added beside it do not count.
    """
    side_file = catalog.parent.parent / SIDE_FILE_PATH
    side_file = side_file.parent.resolve() / side_file.name
    catalog = catalog.resolve()  # As for a path in the catalog, which can be a link
    folder = catalog.parent
    own = OwnFiles()
    try:
        files = list(folder.iterdir())
    except OSError as e:
        own.unlisted = f"the folder {folder} cannot be listed ({e})"
        return own
    for file in files:
        if not ENDING.search(file.name) or file in {catalog, side_file}:
            continue
        if not distrust(file):
            own.add(file, file)
    return own


@functools.lru_cache(maxsize=4096)
def read_address(file: Path, written: int, changed: int, size: int) -> str:
    """Get the address of the schema in a JSON file, which can have comments.

    A check of many files asks for it once for each. The times and the size are only
    here so that a file that changed is read again.

    Raises:
        OSError: If it cannot be read.
        ValueError: If it is not valid JSON.
    """
    if not file.is_file():  # Reading a pipe could wait forever
        raise OSError("it is no file")
    return stated_address(load_json_with_comments(retry_while_in_use(file.read_bytes)))


def stated_address(schema: Schema) -> str:
    """Get the URL or URN that a schema has as its $id, or as its id in old drafts."""
    if not isinstance(schema, dict):
        return ""
    own_id = schema.get("$id")
    if own_id is None and re.search(r"/draft-0[34]/", str(schema.get("$schema"))):
        own_id = schema.get("id")
    return own_id if isinstance(own_id, str) and ":" in own_id else ""
