"""The two files of a catalog: its list of schemas, and the side file with the rest.

The list is in the format of SchemaStore.org. The side file has what that format has no
place for, such as the other catalogs that count too.
"""

from __future__ import annotations

import os
import posixpath
from dataclasses import dataclass, replace
from functools import cache, partial
from pathlib import Path
from typing import TYPE_CHECKING, NamedTuple
from urllib.parse import unquote

from jsonschema import Draft202012Validator

from mcp_json_yaml_toml.json_text import load_json_with_comments
from mcp_json_yaml_toml.json_utils import load_json
from mcp_json_yaml_toml.schemas.config_file import file_exists
from mcp_json_yaml_toml.schemas.git_files import (
    PREFIX,
    parse_git_address,
    together,
    without_login,
)
from mcp_json_yaml_toml.schemas.loading import (
    local_path,
    match_from_top,
    parse_catalog,
    try_load_local_schema,
)
from mcp_json_yaml_toml.schemas.models import SchemaInfo, UnusableSchemaError
from mcp_json_yaml_toml.schemas.shared_folders import is_repository

if TYPE_CHECKING:
    from collections.abc import Iterator

    from mcp_json_yaml_toml.schemas.git_files import GitLookup
    from mcp_json_yaml_toml.schemas.models import SchemaEntry

__all__ = [
    "CATALOG_PATH",
    "SIDE_FILE_PATH",
    "SIDE_FILE_SCHEMA",
    "catalogs_by_distance",
    "holds_catalog",
    "is_side_file",
    "local_catalogs",
    "read_project_catalog",
    "unread_catalogs",
    "written_in",
]

# Where a project keeps the catalog that holds its schema associations
CATALOG_PATH = ".schemas/catalog.json"
SIDE_FILE_PATH = ".schemas/config.json"
SIDE_FILE_SCHEMA = Path(__file__).with_name("side-file.schema.json")

EVERY_FILE = ["**"]


class Extended(NamedTuple):
    """Another catalog that a side file names.

    Attributes:
        catalog: Its address or path, as it is written.
        files: The patterns of the files that it counts for.
    """

    catalog: str
    files: list[str]


@dataclass(frozen=True)
class SideFile:
    """What a side file says.

    Attributes:
        extends: The other catalogs.
        unknown_keys: The paths of the keys that this server does not know.
    """

    extends: list[Extended]
    unknown_keys: list[str]


def holds_catalog(folder: Path) -> bool:
    """Tell whether a project's folder has a catalog, a side file, or both."""
    return any(file_exists(folder / path) for path in (CATALOG_PATH, SIDE_FILE_PATH))


def catalogs_by_distance(
    project_catalog: Path, name: Path | None, git_lookup: GitLookup
) -> Iterator[list[tuple[SchemaInfo, list[SchemaEntry]]]]:
    """Read a project's catalog, and then those that it extends, the nearest first.

    Args:
        project_catalog: The project's own catalog. Its side file can be there alone.
        name: Path of the file from the folder that the patterns start in. Without it,
            all other catalogs count, whatever files they are for.
        git_lookup: Reads the catalogs in other repositories.

    Yields:
        The catalogs at one distance, each once, with its entries or with its problem. The
        next ones are only read once they are asked for.
    """
    url = project_catalog.as_uri()
    places = [
        SchemaInfo("The project schema associations", url, "project", implied=False)
    ]
    known: set[tuple[str, str]] = set()
    while places:
        # Two refs at the same commit are two catalogs, because one can move on alone
        read = {
            (catalog.url, catalog.follows): (catalog, entries)
            for catalog, entries in together(
                partial(read_catalog, git_lookup=git_lookup), places
            )
            if (catalog.url, catalog.follows) not in known
        }
        known |= read.keys()
        yield list(read.values())
        readable = [catalog for catalog, _ in read.values() if not catalog.problem]
        places = extended_by(readable, name, git_lookup)


def local_catalogs(project_catalog: Path, git_lookup: GitLookup) -> list[Path]:
    """Get a project's catalog and those on this computer that it extends."""
    url = project_catalog.as_uri()
    places = [SchemaInfo("The catalog", url, "project", implied=False)]
    found: dict[str, Path] = {}
    while places:
        catalog = places.pop(0)
        file = local_path(catalog.url)
        side_file = side_file_of(catalog)
        is_there = file_exists(file) or (
            side_file is not None and file_exists(local_path(side_file.url))
        )
        # The path of a missing one can be a mistake, so its folder does not count either
        if catalog.url in found or not is_there:
            continue
        found[catalog.url] = file
        places += [
            place
            for place, _ in read_extends(catalog, git_lookup)
            if place.url.startswith("file:") and not place.problem
        ]
    return list(found.values())


def read_catalog(
    place: SchemaInfo, git_lookup: GitLookup
) -> tuple[SchemaInfo, list[SchemaEntry]]:
    """Read the entries of a catalog, which has none if only its side file is there.

    Returns:
        The place, with the full commit if it is in a Git repository, and its entries. If
        it cannot be read, the place has the problem.
    """
    if place.problem:
        return place, []
    try:
        place, file = find_file(place, git_lookup)
        if file:
            return place, read_project_catalog(file)
        side_file = side_file_of(place)
        if side_file and find_file(side_file, git_lookup)[1]:
            return place, []
    except UnusableSchemaError as e:
        return replace(place, problem=str(e)), []
    return replace(place, problem="there is no such file"), []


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


def extended_by(
    catalogs: list[SchemaInfo], name: Path | None, git_lookup: GitLookup
) -> list[SchemaInfo]:
    """Get the catalogs that others extend for a file.

    Args:
        catalogs: The other ones, as ``read_catalog`` returns them.
        name: Path of the file from the folder that the patterns start in, if there is
            one.
        git_lookup: Reads the side files in other repositories.

    Returns:
        Each catalog once. A side file that cannot be read stands for those that it would
        name, with its problem.
    """
    found: dict[tuple[str, str], SchemaInfo] = {}
    for places in together(partial(read_extends, git_lookup=git_lookup), catalogs):
        for place, files in places:
            if not name or any(match_from_top(name, pattern) for pattern in files):
                found.setdefault((place.url, place.follows), place)
    return list(found.values())


def read_extends(
    catalog: SchemaInfo, git_lookup: GitLookup
) -> list[tuple[SchemaInfo, list[str]]]:
    """Read which catalogs another one extends, each with the patterns of its files."""
    side_file = side_file_of(catalog)
    if not side_file:
        return []
    try:
        side_file, file = find_file(side_file, git_lookup)
        if not file:
            return []
        said = parse_side_file(file.read_bytes())
    except (OSError, UnusableSchemaError) as e:
        return [(replace(side_file, problem=str(e)), EVERY_FILE)]
    if said.unknown_keys:
        keys = ", ".join(said.unknown_keys)
        git_lookup.told["unknown_keys"][written_in(side_file.url)] = keys
    return [(extended_place(text, side_file), files) for text, files in said.extends]


def is_side_file(path: Path) -> bool:
    """Tell whether a path leads to the side file of a project, also through a link."""
    paths = (path.absolute(), path.resolve())
    return any(place.as_posix().endswith(f"/{SIDE_FILE_PATH}") for place in paths)


def unread_catalogs(side_file: Path, git_lookup: GitLookup) -> list[SchemaInfo]:
    """Find the catalogs that a side file names and that cannot be read, with the reason.

    What is wrong with the side file itself is not told here.
    """
    try:
        said = parse_side_file(side_file.read_bytes())
    except (OSError, UnusableSchemaError):
        return []
    url = side_file.absolute().as_uri()
    place = SchemaInfo("The side file", url, "project", implied=False)
    named = [extended_place(text, place) for text, _ in said.extends]
    read = together(partial(read_catalog, git_lookup=git_lookup), named)
    unread = {catalog.url: catalog for catalog, _ in read if catalog.problem}
    return list(unread.values())


def side_file_of(catalog: SchemaInfo) -> SchemaInfo | None:
    """Get the place of the side file of a catalog, if it can have one.

    Only ``.schemas/catalog.json`` can. Another catalog in that folder shares its own
    entries and nothing else, and in another folder a config.json can be any file.
    """
    if not catalog.url.endswith((f"/{CATALOG_PATH}", f":{CATALOG_PATH}")):
        return None
    url = catalog.url.removesuffix(CATALOG_PATH) + SIDE_FILE_PATH
    return replace(catalog, name="the side file, which names other catalogs", url=url)


def find_file(
    place: SchemaInfo, git_lookup: GitLookup
) -> tuple[SchemaInfo, Path | None]:
    """Find a file on this computer or in a Git repository, as ``GitLookup.find`` does."""
    if address := parse_git_address(place.url):
        return git_lookup.find(place, address)
    file = local_path(place.url)
    return place, file if file_exists(file) else None


@cache
def side_file_validator() -> Draft202012Validator:
    """Get the validator for the form of a side file."""
    return Draft202012Validator(load_json(SIDE_FILE_SCHEMA.read_bytes()))


def parse_side_file(content: bytes) -> SideFile:
    """Read the content of a side file. An unknown key has no effect on the others.

    Raises:
        UnusableSchemaError: If it does not fit its schema otherwise.
    """
    try:
        data = load_json_with_comments(content)
    except ValueError as e:
        raise UnusableSchemaError(f"it is not valid JSON: {e}") from e
    unknown_keys = []
    for error in side_file_validator().iter_errors(data):
        match error.validator, error.instance, error.schema:
            case "additionalProperties", dict(keys), {"properties": dict(known)}:
                unknown_keys += [
                    f"{error.json_path}.{without_login(key)}"
                    for key in keys.keys() - known.keys()
                ]
            case _:
                raise UnusableSchemaError(f"{error.json_path}: {error.message}")
    extends = [
        Extended(named, EVERY_FILE)
        if isinstance(named, str)
        else Extended(named["catalog"], named.get("files", EVERY_FILE))
        for named in data.get("extends", [])
    ]
    return SideFile(extends, sorted(unknown_keys))


def extended_place(text: str, side_file: SchemaInfo) -> SchemaInfo:
    """Get the catalog that a text in a side file names, or its problem."""
    place = replace(
        side_file,
        name="a catalog that the side file names",
        source="shared" if parse_git_address(side_file.url) else "project",
        named_by=written_in(side_file.url),
        # A path stays in the commit that the side file was read from
        follows="" if text.startswith(PREFIX) else side_file.follows,
    )
    try:
        return replace(place, url=extended_url(text, side_file.url))
    except UnusableSchemaError as e:
        return replace(place, url=without_login(text), problem=str(e))


def extended_url(text: str, side_file: str) -> str:
    """Get the address of the catalog that a text in a side file names.

    Raises:
        UnusableSchemaError: If it must not be used.
    """
    if address := parse_git_address(text, CATALOG_PATH):
        return str(replace(address, path=catalog_at(address.path)))
    if base := parse_git_address(side_file):
        return base.beside(catalog_at(text))
    folder = local_path(side_file).resolve().parent
    path = Path(os.path.normpath(folder / unquote(catalog_at(text))))
    top = next(filter(is_repository, folder.parents), None)
    if top and not path.is_relative_to(top):
        raise UnusableSchemaError(
            f"it leads out of the repository {top}, to {path}. A catalog in another "
            "repository has an address in the form "
            "git+https://host/team/repository.git#version"
        )
    return path.as_uri()


def catalog_at(path: str) -> str:
    """Get the path of a catalog from its own path or from that of a project's folder."""
    return path if path.endswith(".json") else posixpath.join(path, CATALOG_PATH)


def written_in(url: str) -> str:
    """Name a file by its path if it is on this computer, or else by its address."""
    return str(local_path(url)) if url.startswith("file://") else url
