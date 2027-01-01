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

from mcp_json_yaml_toml.schemas.catalog_files import (
    CATALOG_PATH,
    catalogs_by_distance,
    holds_catalog,
    local_catalogs,
    read_project_catalog,
    written_in,
)
from mcp_json_yaml_toml.schemas.git_files import (
    ON_THIS_COMPUTER,
    PREFIX,
    parse_git_address,
)
from mcp_json_yaml_toml.schemas.loading import (
    local_path,
    match_from_top,
    names_folder,
    normalize_schema_url,
    resolve_reference,
)
from mcp_json_yaml_toml.schemas.models import SchemaInfo
from mcp_json_yaml_toml.schemas.own_files import read_own_files
from mcp_json_yaml_toml.schemas.shared_folders import distrust, is_repository

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable, Iterator

    from mcp_json_yaml_toml.schemas.git_files import GitLookup
    from mcp_json_yaml_toml.schemas.models import SchemaEntry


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
        missed: Why each list of schemas that could not be loaded is missing, by its URL.
    """

    known: list[KnownSchema] = field(default_factory=list)
    unread: list[SchemaInfo] = field(default_factory=list)
    turns_off: bool = False
    missed: dict[str, str] = field(default_factory=dict)

    def candidates(self) -> int:
        """Count the schemas that fit the file, each once."""
        return len({normalize_schema_url(known.schema.url) for known in self.known})

    def chosen(self) -> list[SchemaInfo]:
        """Get the schemas that fit the file best, each once.

        Returns:
            Several schemas if they fit equally. If a place of schemas that counts before
            all others cannot be read, that place, so that no schema further away takes
            over.
        """
        if self.unread:
            return self.unread[:1]
        fit = max((known.fit for known in self.known), default=Fit.NONE)
        found: dict[str, SchemaInfo] = {}
        for known in self.known:
            if known.fit == fit:
                found.setdefault(normalize_schema_url(known.schema.url), known.schema)
        return list(found.values())


def decide(steps: Iterable[Step]) -> Step:
    """Get the first step that decides, and read no further step.

    Returns:
        An empty step if none decides.
    """
    return next(
        (step for step in steps if step.unread or step.known or step.turns_off), Step()
    )


def each_once(schemas: list[SchemaInfo]) -> list[SchemaInfo]:
    """Keep the first of the schemas whose refs lead to the same commit."""
    found: dict[str, SchemaInfo] = {}
    for schema in schemas:
        found.setdefault(schema.url, schema)
    return list(found.values())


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


def catalogs_above(folder: Path) -> Iterator[tuple[Path, str]]:
    """Find the catalogs above the files of a folder, the closest first.

    A catalog applies below its project's folder, up to the top of a Git repository.

    Yields:
        The path of each catalog that exists, or where it would be if only its side file
        does, and why it must not be used. Empty text if it can be.
    """
    for place in (folder, *folder.parents):
        if holds_catalog(place):
            catalog = place / CATALOG_PATH
            yield catalog, distrust(catalog.parent)
        if is_repository(place):
            break


def project_catalogs(folder: Path, git_lookup: GitLookup) -> Iterator[Path]:
    """Get the catalogs that count for the files of a folder, the closest first.

    Args:
        folder: The folder.
        git_lookup: Reads the side files, and gets a note about each catalog that is left
            out, unless one before it extends that one.

    Yields:
        The path of each, as ``catalogs_above`` finds it.
    """
    trusted: list[Path] = []
    for catalog, problem in catalogs_above(folder):
        if not problem:
            trusted.append(catalog)
            yield catalog
        elif not any(catalog in local_catalogs(own, git_lookup) for own in trusted):
            git_lookup.told["catalogs_not_trusted"][str(catalog)] = problem


def is_address(url: str) -> bool:
    """Tell whether a schema can have a text as its $id, unlike a path or a Git address."""
    # One letter and a colon begin a path on Windows
    has_scheme = re.match(r"[a-z][a-z0-9+.-]+:", url, re.IGNORECASE)
    return bool(has_scheme) and not url.startswith(("file:", PREFIX))


def with_own_files(
    schemas: list[SchemaInfo], folder: Path, git_lookup: GitLookup
) -> list[SchemaInfo]:
    """Name the project's file for each schema whose address is the $id of one.

    So an address leads to the same schema, whether a catalog, a file, or a call names it.

    Args:
        schemas: The schemas.
        folder: The folder whose project counts.
        git_lookup: Reads the side files.

    Returns:
        The schemas. One has a problem if the file named like it cannot be read, so that
        no other schema takes its place.
    """
    if not any(is_address(schema.url) for schema in schemas):
        return schemas
    projects = [
        read_own_files(catalog)
        for own_catalog in project_catalogs(folder, git_lookup)
        for catalog in local_catalogs(own_catalog, git_lookup)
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
    catalogs = dict(catalogs_above(folder))
    if top := next(filter(is_repository, (folder, *folder.parents)), None):
        place = top / CATALOG_PATH
        problem = distrust(place.parent) if place.parent.exists() else ""
        catalogs.setdefault(place, problem)
    return next((catalog for catalog, problem in catalogs.items() if not problem), None)


def equal_entries(file: Path, catalog: Path) -> list[str]:
    """List the entries of a project's catalog that fit a file as closely as its path.

    Args:
        file: Path of the file from the folder that the patterns start in.
        catalog: The project's catalog.

    Returns:
        The name of each, with the pattern that fits.

    Raises:
        UnusableSchemaError: If the file is not a catalog.
    """
    own_fit = Fit.FOLDER if len(file.parts) > 1 else Fit.NAME
    found = []
    for entry in read_project_catalog(catalog):
        fit, pattern = best_fit(file, entry.fileMatch, match_from_top)
        if fit >= own_fit:
            found.append(f"{entry.name or entry.url} ({pattern})")
    return found


def project_steps(file_path: Path, git_lookup: GitLookup) -> Iterator[Step]:
    """Search the project schema associations of a file.

    Yields:
        The steps of each catalog.
    """
    path = file_path.resolve()
    for catalog in project_catalogs(path.parent, git_lookup):
        name = path.relative_to(catalog.parents[1])
        yield from catalog_steps(name, catalog, git_lookup)


def catalog_steps(
    name: Path | None, project_catalog: Path, git_lookup: GitLookup
) -> Iterator[Step]:
    """Search a project's catalog, and then those that it extends for a file.

    Args:
        name: Path of the file from the folder that the patterns start in. Without it,
            all schemas and all other catalogs count, whatever files they are for.
        project_catalog: The project's own catalog.
        git_lookup: Reads the catalogs in other repositories.

    Yields:
        One step for all catalogs at the same distance, whose schemas count alike.
    """
    for catalogs in catalogs_by_distance(project_catalog, name, git_lookup):
        step = Step()
        for catalog, entries in catalogs:
            if catalog.problem:
                step.unread.append(catalog)
            for entry in entries:
                fit, pattern = best_fit(name, entry.fileMatch, match_from_top)
                if fit or not name:
                    schema = replace(named_in(catalog, entry), pattern=pattern)
                    step.known.append(KnownSchema(schema, fit, entry.fileMatch))
        yield step


def address_in(catalog: Path, reference: str) -> tuple[str, str]:
    """Get the address that an entry of a catalog on this computer means, and its problem.

    A path starts in the folder of the catalog, also if there is no such file. As a path,
    it would mean a file beside the data file once a reply passes it on.
    """
    url = resolve_reference(reference, catalog)
    # A colon in the first part ends a scheme, as in urn:acme:config, or a Windows drive
    if url.startswith(PREFIX) or ":" in url.partition("/")[0]:
        return url, ""
    path = catalog.resolve().parent / unquote(url.partition("#")[0])
    return Path(os.path.normpath(path)).as_uri(), "there is no such file"


def named_in(catalog: SchemaInfo, entry: SchemaEntry) -> SchemaInfo:
    """Get the schema that an entry of a project's or a shared catalog names."""
    named_by = written_in(catalog.url)
    address = parse_git_address(catalog.url)
    if not address:
        url, problem = address_in(local_path(catalog.url), entry.url)
        return SchemaInfo(
            entry.name,
            url,
            "project",
            implied=False,
            problem=problem,
            named_by=named_by,
            extended_by=catalog.named_by,
            description=entry.description,
        )
    url = address.beside(entry.url)
    return SchemaInfo(
        entry.name,
        url,
        "shared",
        implied=False,
        problem=ON_THIS_COMPUTER if url.lower().startswith("file:") else "",
        named_by=named_by,
        extended_by=catalog.named_by,
        description=entry.description,
        # A path stays in the commit that the catalog was read from
        follows="" if url == entry.url else catalog.follows,
    )
