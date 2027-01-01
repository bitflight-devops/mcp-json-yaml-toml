"""The two files of a catalog: its list of schemas, and the side file with the rest.

The list is in the format of SchemaStore.org. The side file has what that format has no
place for, such as the other catalogs that count too.
"""

from __future__ import annotations

import os
import posixpath
import re
from dataclasses import dataclass, field, replace
from functools import cache, partial
from pathlib import Path, PurePosixPath, PureWindowsPath
from typing import TYPE_CHECKING, Any, NamedTuple
from urllib.parse import quote, unquote

from jsonschema import Draft202012Validator, ValidationError
from jsonschema.validators import extend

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
    one_spelling,
    parse_catalog,
    try_load_local_schema,
)
from mcp_json_yaml_toml.schemas.models import SchemaInfo, UnusableSchemaError
from mcp_json_yaml_toml.schemas.shared_folders import top_of

if TYPE_CHECKING:
    from collections.abc import Iterator

    from jsonschema.protocols import Validator

    from mcp_json_yaml_toml.schemas.git_files import GitLookup
    from mcp_json_yaml_toml.schemas.models import SchemaEntry, Source

__all__ = [
    "CATALOG_PATH",
    "SIDE_FILE_PATH",
    "SIDE_FILE_SCHEMA",
    "Catalog",
    "SideFile",
    "can_extend",
    "extended_by",
    "holds_catalog",
    "is_side_file",
    "read_catalog",
    "read_project_catalog",
    "read_side_file",
    "side_file_faults",
    "side_file_validator",
    "source_of_named",
    "unusable_places",
    "written_in",
]

# Where a project keeps the catalog that holds its schema associations
CATALOG_PATH = ".schemas/catalog.json"
SIDE_FILE_PATH = ".schemas/config.json"
SIDE_FILE_SCHEMA = Path(__file__).with_name("side-file.schema.json")

# Each can have a mistake in every entry
MAX_FAULTS = 10

EVERY_FILE = ["**"]


class LeavesRepositoryError(UnusableSchemaError):
    """A path in a side file leads out of its repository."""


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
    """What a side file says. Nothing if there is none.

    Attributes:
        url: Where it is, with the full commit if it is in a Git repository.
        problem: Why it cannot be read. Then nobody knows what it says.
        extends: The other catalogs.
        sources: The folder of all schemas whose addresses start alike, by that start in
            its one spelling. Both end with a slash.
        explicit_only: The patterns of the files that no public schema counts for.
        root: Whether no folder further up counts, and not the home folder.
        unknown_keys: The paths of the keys that this server does not know.
    """

    url: str = ""
    problem: str = ""
    extends: list[Extended] = field(default_factory=list)
    sources: dict[str, str] = field(default_factory=dict)
    explicit_only: list[str] = field(default_factory=list)
    root: bool = False
    unknown_keys: list[str] = field(default_factory=list)

    def source_of(self, address: str) -> str:
        """Get the URL of the file that the longest start of an address leads to.

        Returns:
            The URL, whether or not the file is there. Empty text if no start fits.

        Raises:
            UnusableSchemaError: If the file must not be used for the address.
        """
        whole = one_spelling(address).partition("#")[0]
        path, _, query = whole.partition("?")
        start = max(filter(path.startswith, self.sources), key=len, default="")
        if not start:
            return ""
        if query:
            raise UnusableSchemaError(
                "what follows the ? can name a version, and a folder has only one"
            )
        folder = self.sources[start]
        names = [unquote(name) for name in path.removeprefix(start).split("/")]
        # Without its escape, a slash starts another name. Windows has backslashes and
        # drives too, and an address has to mean the same on each system.
        if any(
            name == ".." or set(name) & set("/\\\0") or PureWindowsPath(name).drive
            for name in names
        ):
            raise UnusableSchemaError(
                f"after {start}, the address can lead out of the folder {folder}"
            )
        return source_beside(self.url, folder + quote("/".join(names)))


@dataclass(frozen=True)
class Catalog:
    """A schema catalog, as a search reads it.

    Attributes:
        place: Where it is, and its problem if it cannot be read.
        entries: Its associations.
        is_there: Whether it or its side file was found. If not, nobody knows its folder.
    """

    place: SchemaInfo
    entries: list[SchemaEntry] = field(default_factory=list)
    is_there: bool = True


def holds_catalog(folder: Path) -> bool:
    """Tell whether a project's folder has a catalog, a side file, or both."""
    return any(file_exists(folder / path) for path in (CATALOG_PATH, SIDE_FILE_PATH))


def read_catalog(place: SchemaInfo, git_lookup: GitLookup) -> Catalog:
    """Read a catalog, which has no entries if only its side file is there.

    Returns:
        Its place has the full commit if it is in a Git repository.
    """
    if place.problem:
        return Catalog(place, is_there=False)
    try:
        place, file = find_file(place, git_lookup)
    except UnusableSchemaError as e:
        return Catalog(replace(place, problem=str(e)), is_there=False)
    try:
        if file:
            return Catalog(place, read_project_catalog(file))
        # Only the catalog that the side file is for can be left out
        side_file = side_file_of(place) if can_extend(place) else None
        if side_file and find_file(side_file, git_lookup)[1]:
            return Catalog(place)
    except UnusableSchemaError as e:
        return Catalog(replace(place, problem=str(e)))
    return Catalog(replace(place, problem="there is no such file"), is_there=False)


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


def read_side_file(catalog: SchemaInfo, git_lookup: GitLookup) -> SideFile:
    """Read the side file of a catalog, if it has one."""
    place = side_file_of(catalog)
    if not place:
        return SideFile()
    try:
        place, file = find_file(place, git_lookup)
        if not file:
            return SideFile()
        side = parse_side_file(file.read_bytes(), place.url)
    except (OSError, UnusableSchemaError) as e:
        return SideFile(place.url, str(e))
    if side.unknown_keys:
        keys = ", ".join(side.unknown_keys)
        git_lookup.told["unknown_keys"][written_in(side.url)] = keys
    return side


def extended_by(
    catalog: SchemaInfo, side: SideFile, name: Path | None
) -> list[SchemaInfo]:
    """Get the catalogs that another one extends for a file.

    Args:
        catalog: The other one.
        side: Its side file.
        name: Path of the file from the folder that the patterns start in, if there is
            one.

    Returns:
        The catalogs. A side file that cannot be read stands for those that it would
        name, with its problem.
    """
    place = replace(
        catalog, name="the side file, which says what else counts", url=side.url
    )
    if side.problem:
        return [replace(place, problem=side.problem)]
    return [
        extended_place(text, place)
        for text, files in side.extends
        if not name or any(match_from_top(name, pattern) for pattern in files)
    ]


def is_side_file(path: Path) -> bool:
    """Tell whether a path leads to the side file of a project, also through a link."""
    paths = (path.absolute(), path.resolve())
    return any(place.as_posix().endswith(f"/{SIDE_FILE_PATH}") for place in paths)


def unusable_places(side_file: Path, git_lookup: GitLookup) -> list[SchemaInfo]:
    """Find what a side file names and nobody can use, with the reason.

    That is a catalog that cannot be read, or a folder that is not there. What is wrong
    with the side file itself is not told here.
    """
    url = side_file.absolute().as_uri()
    try:
        side = parse_side_file(side_file.read_bytes(), url)
    except (OSError, UnusableSchemaError):
        return []
    place = SchemaInfo("The side file", url, "project", implied=False)
    named = [extended_place(text, place) for text, _ in side.extends]
    read = together(partial(read_catalog, git_lookup=git_lookup), named)
    unusable = {found.place.url: found.place for found in read if found.place.problem}
    for folder in side.sources.values():
        try:
            path = local_path(source_beside(url, folder))
            problem = "" if path.is_dir() else f"there is no folder {path}"
        except (OSError, UnusableSchemaError) as e:
            problem = str(e)
        if problem:
            unusable[folder] = replace(place, url=folder, problem=problem)
    return list(unusable.values())


def side_file_of(catalog: SchemaInfo) -> SchemaInfo | None:
    """Get the place of the side file of a catalog, if it can have one.

    Only a catalog in ``.schemas`` can. In another folder, a config.json can be any file.
    """
    folder = catalog.url.rpartition("/")[0]
    if not folder.endswith(("/.schemas", ":.schemas")):
        return None
    return replace(catalog, url=f"{folder}/{PurePosixPath(SIDE_FILE_PATH).name}")


def can_extend(catalog: SchemaInfo) -> bool:
    """Tell whether the catalogs that the side file names count for a catalog.

    Another one in the same folder shares its own entries and nothing else.
    """
    return catalog.url.endswith((f"/{CATALOG_PATH}", f":{CATALOG_PATH}"))


def find_file(
    place: SchemaInfo, git_lookup: GitLookup
) -> tuple[SchemaInfo, Path | None]:
    """Find a file on this computer or in a Git repository, as ``GitLookup.find`` does."""
    if address := parse_git_address(place.url):
        return git_lookup.find(place, address)
    file = local_path(place.url)
    return place, file if file_exists(file) else None


def start_of(key: str) -> str:
    """Get the start of addresses that a key of ``sources`` means, which ends a part."""
    return f"{one_spelling(key).rstrip('/')}/"


def unique_starts(
    validator: Validator, _rule: bool, sources: Any, schema: Any
) -> Iterator[ValidationError]:
    """Check the rule ``uniqueStarts`` of the schema of a side file, for jsonschema.

    Yields:
        An error for each key that means the same start as one before it.
    """
    if not validator.is_type(sources, "object"):
        return
    # A key of another form can hold a login or a token, which no message may repeat
    forms = re.compile("|".join(schema["patternProperties"]))
    first: dict[str, str] = {}
    for key in filter(forms.search, sources):
        other = first.setdefault(start_of(key), key)
        if other != key:
            yield ValidationError(
                f"{other!r} and {key!r} are the same start of an address"
            )


@cache
def side_file_validator() -> Validator:
    """Get the validator for the form of a side file."""
    dialect = extend(Draft202012Validator, {"uniqueStarts": unique_starts})
    return dialect(load_json(SIDE_FILE_SCHEMA.read_bytes()))


def side_file_faults(content: bytes) -> list[str]:
    """Say what is wrong with the form of a side file.

    The same words tell why its reader does not use it, and none of them repeats a login.
    """
    errors = side_file_validator().iter_errors(load_json_with_comments(content))
    faults = [f"{error.json_path}: {error.message}" for error in errors]
    if len(faults) > MAX_FAULTS:
        faults[MAX_FAULTS:] = [f"and {len(faults) - MAX_FAULTS:,} more"]
    return faults


def parse_side_file(content: bytes, url: str) -> SideFile:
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
    sources = {
        start_of(key): f"{folder.rstrip('/')}/"
        for key, folder in data.get("sources", {}).items()
    }
    return SideFile(
        url,
        extends=extends,
        sources=sources,
        explicit_only=data.get("explicitOnly", []),
        root=data.get("root", False),
        unknown_keys=sorted(unknown_keys),
    )


def source_of_named(place: SchemaInfo) -> Source:
    """Get the source of what a catalog or a side file names."""
    if place.source == "computer":
        return "computer"
    return "shared" if parse_git_address(place.url) else "project"


def extended_place(text: str, side_file: SchemaInfo) -> SchemaInfo:
    """Get the catalog that a text in a side file names, or its problem."""
    place = replace(
        side_file,
        name="a catalog that the side file names",
        source=source_of_named(side_file),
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
    try:
        return url_beside(side_file, catalog_at(text))
    except LeavesRepositoryError as e:
        raise UnusableSchemaError(
            f"{e}. A catalog in another repository has an address in the form "
            "git+https://host/team/repository.git#version"
        ) from e


def repository_of(side_file: str) -> Path | None:
    """Get the top folder of the repository of a side file on this computer, if any."""
    return top_of(local_path(side_file).resolve().parents[1])


def url_beside(side_file: str, path: str) -> str:
    """Get the URL of the file or folder that a path in a side file means.

    Raises:
        LeavesRepositoryError: If it is outside the repository on this computer.
    """
    if base := parse_git_address(side_file):
        return base.beside(path)
    folder = local_path(side_file).resolve().parent
    place = Path(os.path.normpath(folder / unquote(path)))
    top = repository_of(side_file)
    if top and not place.is_relative_to(top):
        raise LeavesRepositoryError(f"it leads out of the repository {top}, to {place}")
    return place.as_uri()


def source_beside(side_file: str, path: str) -> str:
    """Do what ``url_beside`` does for a source, where a link must not lead out either.

    Git follows no link, so a file outside would only count on this computer.

    Raises:
        UnusableSchemaError: If it is outside the repository.
    """
    url = url_beside(side_file, path)
    if address := parse_git_address(url):
        return str(address)
    place = local_path(url)
    real = Path(os.path.realpath(place))
    top = repository_of(side_file)
    if top and not real.is_relative_to(top):
        raise UnusableSchemaError(
            f"through a link, {place} leads out of the repository, to {real}"
        )
    return url


def catalog_at(path: str) -> str:
    """Get the path of a catalog from its own path or from that of a project's folder."""
    return path if path.endswith(".json") else posixpath.join(path, CATALOG_PATH)


def written_in(url: str) -> str:
    """Name a file by its path if it is on this computer, or else by its address."""
    return str(local_path(url)) if url.startswith("file://") else url
