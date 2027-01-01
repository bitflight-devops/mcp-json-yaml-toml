"""The schema files that a project keeps beside its catalog, by the address in each."""

from __future__ import annotations

import functools
import re
import stat
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING
from urllib.parse import unquote

from mcp_json_yaml_toml.json_text import load_json_with_comments
from mcp_json_yaml_toml.schemas.catalog_files import SIDE_FILE_PATH
from mcp_json_yaml_toml.schemas.loading import (
    GENERIC_SCHEMA_NAMES,
    normalize_schema_url,
)
from mcp_json_yaml_toml.schemas.shared_folders import distrust

if TYPE_CHECKING:
    from strong_typing.core import Schema

__all__ = ["OwnFiles", "read_own_files"]

# The ending of a JSON file that can hold a schema. What follows another dot can be a version
ENDING = re.compile(r"\.(json|jsonc|jsonschema)$", re.IGNORECASE)


@dataclass
class OwnFiles:
    """The schema files that a project keeps beside its catalog.

    Attributes:
        by_address: The files for each URL or URN that a schema there has as its $id.
        unread: Why a file cannot be read, for each of these.
        unlisted: Why the folder cannot be listed. Empty if it can be.
    """

    by_address: dict[str, list[Path]] = field(default_factory=dict)
    unread: dict[Path, str] = field(default_factory=dict)
    unlisted: str = ""

    def find(self, url: str) -> Path | None:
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


def read_own_files(catalog: Path) -> OwnFiles:
    """Read the schema files beside a project's catalog, but not those in subfolders.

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
        if distrust(file):
            continue
        try:
            state = file.stat()
            if stat.S_ISDIR(state.st_mode):
                continue
            address = read_address(
                file, state.st_mtime_ns, state.st_ctime_ns, state.st_size
            )
        except (OSError, ValueError) as e:
            own.unread[file] = f"{file} cannot be read ({e})"
            continue
        if address:
            own.by_address.setdefault(normalize_schema_url(address), []).append(file)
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
    return stated_address(load_json_with_comments(file.read_bytes()))


def stated_address(schema: Schema) -> str:
    """Get the URL or URN that a schema has as its $id, or as its id in old drafts."""
    if not isinstance(schema, dict):
        return ""
    own_id = schema.get("$id")
    if own_id is None and re.search(r"/draft-0[34]/", str(schema.get("$schema"))):
        own_id = schema.get("id")
    return own_id if isinstance(own_id, str) and ":" in own_id else ""
