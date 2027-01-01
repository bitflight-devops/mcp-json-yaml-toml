"""The search for the schema of a file, one step after another.

What a step finds counts before what a later one finds. The steps come one at a time, so a
reader that stops early reads no file and asks no repository for the rest.
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass, field, replace
from enum import IntEnum
from pathlib import Path
from typing import TYPE_CHECKING
from urllib.parse import unquote

from mcp_json_yaml_toml.schemas.config_file import file_exists
from mcp_json_yaml_toml.schemas.git_files import (
    CATALOG_PATH,
    ON_THIS_COMPUTER,
    PREFIX,
    leads_to_catalog,
    parse_git_address,
    without_login,
)
from mcp_json_yaml_toml.schemas.loading import (
    match_from_top,
    names_folder,
    normalize_schema_url,
    parse_catalog,
    read_own_files,
    resolve_reference,
    try_load_local_schema,
)
from mcp_json_yaml_toml.schemas.models import SchemaInfo, UnusableSchemaError

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable, Iterator

    from mcp_json_yaml_toml.schemas.git_files import GitLookup
    from mcp_json_yaml_toml.schemas.models import SchemaEntry


PLANTED = "it belongs to another user, who put it in a folder of somebody else"


class Fit(IntEnum):
    """What links a file to a schema. The highest one in a step counts."""

    NONE = 0
    NAME = 1  # A pattern for the name of the file
    FOLDER = 2  # A pattern that also names a folder
    NAMED = 3  # No pattern: the call, the user, or the file names the schema


@dataclass(frozen=True)
class KnownSchema:
    """A schema that a step found, with the patterns of all files that it is for."""

    schema: SchemaInfo
    fit: Fit
    patterns: list[str] = field(default_factory=list)


@dataclass(frozen=True)
class Step:
    """What the search finds at one distance from the file.

    Attributes:
        known: The schemas that fit the file, or all schemas if no file is given.
        unread: The places of schemas that cannot be read, each with its problem.
        turns_off: Whether the file says that it has no schema.
    """

    known: list[KnownSchema] = field(default_factory=list)
    unread: list[SchemaInfo] = field(default_factory=list)
    turns_off: bool = False

    def best(self) -> list[SchemaInfo]:
        """Get the schemas that fit the file best, each once."""
        fit = max((known.fit for known in self.known), default=Fit.NONE)
        found: dict[str, SchemaInfo] = {}
        for known in self.known:
            if known.fit == fit:
                found.setdefault(normalize_schema_url(known.schema.url), known.schema)
        return list(found.values())


def decide(steps: Iterable[Step]) -> list[SchemaInfo]:
    """Get the schemas of the first step that decides, and read no further step.

    Returns:
        Several schemas if they fit equally. If a place of schemas that counts before all
        others cannot be read, that place, so that no schema further away takes over.
    """
    for step in steps:
        if step.unread:
            return step.unread[:1]
        if step.known or step.turns_off:
            return step.best()
    return []


def named_step(schema: SchemaInfo) -> Step:
    """Make the step of a schema that is named without a pattern."""
    if schema.problem:
        return Step(unread=[schema])
    return Step([KnownSchema(schema, Fit.NAMED)])


def best_fit(
    file: Path | None, patterns: Iterable[str], fits: Callable[[Path, str], bool]
) -> tuple[Fit, str]:
    """Find the pattern that names a file most closely, or empty text if none fits."""
    found = Fit.NONE, ""
    if file is None:
        return found
    for pattern in patterns:
        if fits(file, pattern):
            if names_folder(pattern):
                return Fit.FOLDER, pattern
            found = found if found[1] else (Fit.NAME, pattern)
    return found


def project_catalogs(folder: Path) -> Iterator[Path]:
    """Find the catalogs for the files of a folder, the closest first.

    A catalog applies below its project's folder, up to the top of a Git repository.

    Yields:
        The path of each catalog that exists.
    """
    for place in (folder, *folder.parents):
        if file_exists(place / CATALOG_PATH):
            yield place / CATALOG_PATH
        if (place / ".git").exists():
            break


def owner_of(path: Path) -> int:
    """Get the number of the user who made a file, a folder, or a link."""
    return path.lstat().st_uid  # On Windows, it is always 0


def is_foreign(path: Path) -> bool:
    """Tell whether another user put a file or a folder where neither is theirs.

    Whoever owns a folder decides what is in it, and so does an administrator.
    """
    owner = owner_of(path)
    return owner not in {0, owner_of(path.parent)} and owner != os.getuid()


def is_planted(catalog: Path) -> bool:
    """Tell whether another user put a catalog above the files of a person.

    In a shared folder such as /tmp, anyone can do that. All who work in a repository can
    add files to it.
    """
    repositories = (top / ".git" for top in catalog.parents if (top / ".git").exists())
    repository = next(repositories, None)
    if repository and not is_foreign(repository):
        return False
    return is_foreign(catalog.parent)


def is_address(url: str) -> bool:
    """Tell whether a schema can have a text as its $id, unlike a path or a Git address."""
    # One letter and a colon begin a path on Windows
    has_scheme = re.match(r"[a-z][a-z0-9+.-]+:", url, re.IGNORECASE)
    return bool(has_scheme) and not url.startswith(("file:", PREFIX))


def with_own_files(schemas: list[SchemaInfo], folder: Path) -> list[SchemaInfo]:
    """Name the project's file for each schema whose address is the $id of one.

    So an address leads to the same schema, whether a catalog, a file, or a call names it.

    Args:
        schemas: The schemas.
        folder: The folder whose project counts.

    Returns:
        The schemas. One has a problem if the file named like it cannot be read, so that
        no other schema takes its place.
    """
    if not any(is_address(schema.url) for schema in schemas):
        return schemas
    projects = [
        read_own_files(catalog)
        for catalog in project_catalogs(folder)
        if not is_planted(catalog)
    ]

    def with_own_file(schema: SchemaInfo) -> SchemaInfo:
        if not is_address(schema.url):
            return schema
        for own in projects:
            file = own.find(schema.url)
            if problem := own.unlisted or own.unread.get(file):
                return replace(schema, problem=f"{problem}, and could be this schema")
            if file:
                return replace(schema, file=str(file))
        return schema

    return [with_own_file(schema) for schema in schemas]


def catalog_to_edit(folder: Path) -> Path | None:
    """Get the project's catalog whose entries count first for the files of a folder.

    Returns:
        The closest one, or the place for one at the top of the Git repository. None
        without any of the two.
    """
    top = next((p for p in (folder, *folder.parents) if (p / ".git").exists()), None)
    own = (catalog for catalog in project_catalogs(folder) if not is_planted(catalog))
    return next(own, top and top / CATALOG_PATH)


def equal_entries(file: Path, catalog: Path) -> list[str]:
    """Name the entries of a project's catalog that fit a file as closely as its path.

    Args:
        file: Path of the file from the folder that the patterns start in.
        catalog: The project's catalog.

    Raises:
        UnusableSchemaError: If the file is not a catalog.
    """
    own_fit = Fit.FOLDER if len(file.parts) > 1 else Fit.NAME
    return [
        entry.name or entry.url
        for entry in read_project_catalog(catalog)
        if not leads_to_catalog(entry.url)
        and best_fit(file, entry.fileMatch, match_from_top)[0] >= own_fit
    ]


def project_steps(file_path: Path, git_lookup: GitLookup) -> Iterator[Step]:
    """Search the project schema associations of a file.

    Yields:
        The steps of each catalog.
    """
    path = file_path.resolve()
    for catalog in project_catalogs(path.parent):
        name = path.relative_to(catalog.parents[1])
        yield from catalog_steps(name, catalog, git_lookup)


def catalog_steps(
    name: Path | None, project_catalog: Path, git_lookup: GitLookup
) -> Iterator[Step]:
    """Search a project's catalog, and then those that it leads to for a file.

    Args:
        name: Path of the file from the folder that the patterns start in. Without it,
            all schemas and all other catalogs count, whatever files they are for.
        project_catalog: The project's own catalog.
        git_lookup: Reads the catalogs in other repositories.

    Yields:
        One step for all catalogs at the same distance, whose schemas count alike.
    """
    url = project_catalog.as_uri()
    catalogs = [
        SchemaInfo(
            "The project schema associations",
            url,
            "project",
            implied=False,
            problem=PLANTED if is_planted(project_catalog) else "",
        )
    ]
    seen: set[str] = set()
    while catalogs:
        step = Step()
        further: dict[str, SchemaInfo] = {}
        for catalog in catalogs:
            if catalog.problem:
                step.unread.append(catalog)
                continue
            if catalog.url in seen:
                continue
            seen.add(catalog.url)
            address = parse_git_address(catalog.url)
            try:
                entries = read_project_catalog(
                    git_lookup.files.read(address, git_lookup.deadline).file
                    if address
                    else project_catalog
                )
            except UnusableSchemaError as e:
                step.unread.append(replace(catalog, problem=str(e)))
                continue
            for entry in entries:
                is_route = leads_to_catalog(entry.url)
                if is_route and not entry.fileMatch:
                    further.setdefault(catalog.url, without_files(catalog, entry))
                    continue
                fit, pattern = best_fit(name, entry.fileMatch, match_from_top)
                if name and not fit:
                    continue
                named = named_in(catalog, entry, project_catalog)
                if is_route:
                    further.setdefault(named.url, named)
                else:
                    schema = replace(named, pattern=pattern)
                    step.known.append(KnownSchema(schema, fit, entry.fileMatch))
        yield step
        catalogs = git_lookup.at_commits(list(further.values()))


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


def address_in(project_catalog: Path, reference: str) -> tuple[str, str]:
    """Get the address that an entry of a project's catalog means, and its problem.

    A path starts in the folder of the catalog, also if there is no such file. As a path,
    it would mean a file beside the data file once a reply passes it on.
    """
    url = resolve_reference(reference, project_catalog)
    # A colon in the first part ends a scheme, as in urn:acme:config, or a Windows drive
    if url.startswith(PREFIX) or ":" in url.partition("/")[0]:
        return url, ""
    path = project_catalog.resolve().parent / unquote(url.partition("#")[0])
    return Path(os.path.normpath(path)).as_uri(), "there is no such file"


def named_in(
    catalog: SchemaInfo, entry: SchemaEntry, project_catalog: Path
) -> SchemaInfo:
    """Get what an entry of a project's or a shared catalog names."""
    address = parse_git_address(catalog.url)
    if not address:
        url, problem = address_in(project_catalog, entry.url)
        return SchemaInfo(
            entry.name,
            url,
            "project",
            implied=False,
            problem=problem,
            named_by=str(project_catalog),
            description=entry.description,
        )
    url = address.beside(entry.url)
    return SchemaInfo(
        entry.name,
        url,
        "shared",
        implied=False,
        problem=ON_THIS_COMPUTER if url.lower().startswith("file:") else "",
        named_by=catalog.url,
        description=entry.description,
        # A path stays in the commit that the catalog was read from
        follows="" if url == entry.url else catalog.follows,
    )


def without_files(catalog: SchemaInfo, entry: SchemaEntry) -> SchemaInfo:
    """Say of a catalog that an entry leads to another one, but not for which files."""
    entry_name = entry.name or without_login(entry.url)
    problem = (
        f'its entry "{entry_name}" leads to another catalog and has no fileMatch, '
        'which says for which files. "**" stands for all files'
    )
    return replace(catalog, problem=problem)
