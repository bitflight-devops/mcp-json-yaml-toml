"""The search for the schema of a file, one step after another.

What a step finds counts before what a later one finds. The steps come one at a time, so a
reader that stops early reads no file and asks no repository for the rest.
"""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from enum import IntEnum
from typing import TYPE_CHECKING

from mcp_json_yaml_toml.schemas.config_file import file_exists
from mcp_json_yaml_toml.schemas.git_files import (
    CATALOG_PATH,
    ON_THIS_COMPUTER,
    leads_to_catalog,
    parse_git_address,
    without_login,
)
from mcp_json_yaml_toml.schemas.loading import (
    match_from_top,
    names_folder,
    normalize_schema_url,
    parse_catalog,
    resolve_reference,
    try_load_local_schema,
)
from mcp_json_yaml_toml.schemas.models import SchemaInfo, UnusableSchemaError

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable, Iterator
    from pathlib import Path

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
    """A schema that a step found."""

    schema: SchemaInfo
    fit: Fit


@dataclass(frozen=True)
class Step:
    """What the search finds at one distance from the file.

    Attributes:
        known: The schemas that fit the file.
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
    file: Path, patterns: Iterable[str], fits: Callable[[Path, str], bool]
) -> Fit:
    """Find how closely the patterns of a schema name a file."""
    found = Fit.NONE
    for pattern in patterns:
        if fits(file, pattern):
            if names_folder(pattern):
                return Fit.FOLDER
            found = Fit.NAME
    return found


def project_steps(file_path: Path, git_lookup: GitLookup) -> Iterator[Step]:
    """Search the project schema associations of a file.

    They apply to the files below their project's folder, up to the top of a Git
    repository. The closest folder comes first.

    Yields:
        The steps of each catalog.
    """
    path = file_path.resolve()
    for folder in path.parents:
        catalog = folder / CATALOG_PATH
        if file_exists(catalog):
            yield from catalog_steps(path.relative_to(folder), catalog, git_lookup)
        if (folder / ".git").exists():
            break


def catalog_steps(
    name: Path, project_catalog: Path, git_lookup: GitLookup
) -> Iterator[Step]:
    """Search a project's catalog, and then those that it leads to for a file.

    Args:
        name: Path of the file from the folder that the patterns start in.
        project_catalog: The project's own catalog.
        git_lookup: Reads the catalogs in other repositories.

    Yields:
        One step for all catalogs at the same distance, whose schemas count alike.
    """
    url = project_catalog.as_uri()
    catalogs = [
        SchemaInfo("The project schema associations", url, "catalog", implied=False)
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
                if leads_to_catalog(entry.url):
                    if route := next_catalog(entry, catalog, name):
                        further.setdefault(route.url, route)
                elif fit := best_fit(name, entry.fileMatch, match_from_top):
                    schema = named_schema(entry, catalog, project_catalog)
                    step.known.append(KnownSchema(schema, fit))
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


def named_schema(
    entry: SchemaEntry, catalog: SchemaInfo, project_catalog: Path
) -> SchemaInfo:
    """Get the schema that an entry of a project's or a shared catalog names."""
    address = parse_git_address(catalog.url)
    if not address:
        url = resolve_reference(entry.url, project_catalog)
        return replace(catalog, name=entry.name, url=url)
    url = address.beside(entry.url)
    return replace(
        catalog,
        name=entry.name,
        url=url,
        problem=ON_THIS_COMPUTER if url.lower().startswith("file:") else "",
        named_by=catalog.url,
    )


def next_catalog(
    entry: SchemaEntry, catalog: SchemaInfo, name: Path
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
    if not best_fit(name, entry.fileMatch, match_from_top):
        return None
    named_by = catalog.url if parse_git_address(catalog.url) else ""
    return replace(catalog, name=entry.name, url=entry.url, named_by=named_by)
