"""The search for the schema of a file, one step after another.

What a step finds counts before what a later one finds. The steps come one at a time, so a
reader that stops early reads no file and asks no repository for the rest.
"""

from __future__ import annotations

import os
import posixpath
import re
from dataclasses import dataclass, field, replace
from enum import IntEnum
from functools import cache, partial
from itertools import tee
from pathlib import Path
from typing import TYPE_CHECKING, NamedTuple
from urllib.parse import unquote

from mcp_json_yaml_toml.schemas.catalog_files import (
    CATALOG_PATH,
    can_extend,
    extended_by,
    holds_catalog,
    read_catalog,
    read_project_catalog,
    read_side_file,
    source_of_named,
    written_in,
)
from mcp_json_yaml_toml.schemas.git_files import (
    ON_THIS_COMPUTER,
    PREFIX,
    checked_address,
    parse_git_address,
    together,
)
from mcp_json_yaml_toml.schemas.loading import (
    local_path,
    match_from_top,
    names_folder,
    normalize_schema_url,
    resolve_reference,
)
from mcp_json_yaml_toml.schemas.models import SchemaInfo, Stop, UnusableSchemaError
from mcp_json_yaml_toml.schemas.own_files import read_own_files
from mcp_json_yaml_toml.schemas.shared_folders import distrust, distrust_above, top_of

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable, Iterator

    from mcp_json_yaml_toml.schemas.catalog_files import Catalog, SideFile
    from mcp_json_yaml_toml.schemas.git_files import GitLookup
    from mcp_json_yaml_toml.schemas.models import FolderSource, SchemaEntry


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
        stop: Why no later step counts, although this one has no schema.
        missed: Why each list of schemas that could not be loaded is missing, by its URL.
    """

    known: list[KnownSchema] = field(default_factory=list)
    unread: list[SchemaInfo] = field(default_factory=list)
    stop: Stop | None = None
    missed: dict[str, str] = field(default_factory=dict)

    def is_assigned(self) -> bool:
        """Tell whether somebody decided for the file, and not only a public pattern."""
        by_file = self.stop is not None and self.stop.source == "content"
        return by_file or any(not schema.implied for schema in self.chosen())

    def candidates(self) -> int:
        """Count the schemas that fit the file, each once."""
        return len({normalize_schema_url(known.schema.url) for known in self.known})

    def chosen(self) -> list[SchemaInfo]:
        """Get the schemas that fit the file best, each once.

        Returns:
            Several schemas if they fit equally. If a place of schemas that counts before
            all others cannot be read, that place, so that no schema further away takes
            over. Each is as ``checked_address`` returns it, which hides the login of a
            Git address that must not be used.
        """
        if self.unread:
            return self.unread[:1]
        fit = max((known.fit for known in self.known), default=Fit.NONE)
        found: dict[str, SchemaInfo] = {}
        for known in self.known:
            if known.fit == fit:
                found.setdefault(normalize_schema_url(known.schema.url), known.schema)
        return [checked_address(schema) for schema in found.values()]


def decide(steps: Iterable[Step]) -> Step:
    """Get the first step that decides, and read no further step.

    Returns:
        The step, with the lists that were missing on the way to it. If none decides, a
        step with nothing else.
    """
    missed: dict[str, str] = {}
    for step in steps:
        missed |= step.missed
        if step.unread or step.known or step.stop:
            return replace(step, missed=missed)
    return Step(missed=missed)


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


class Folder(NamedTuple):
    """A folder with a catalog, a side file, or both, that can count for a file.

    Attributes:
        catalog: The path of its catalog, or where that would be.
        start: The folder that the patterns start in.
        source: "project", or "computer" if somebody else with the same project need not
            have it.
        problem: Why it must not count. Empty text if it can.
    """

    catalog: Path
    start: Path
    source: FolderSource
    problem: str

    @property
    def place(self) -> SchemaInfo:
        """The place of its catalog."""
        name = (
            "The project schema associations"
            if self.source == "project"
            else "The schema associations outside the project"
        )
        return SchemaInfo(name, self.catalog.as_uri(), self.source, implied=False)


def home_folder() -> Path:
    """Get the home folder of this user."""
    return Path.home().resolve()


def folders_for(folder: Path | None) -> list[Folder]:
    """Get the folders that can count for the files of a folder, the nearest first.

    A project ends at the top of its Git repository. Somebody else can have the repository
    in another place, so the folders above it belong to this computer. Without a
    repository, nothing says where the project ends.

    The home folder belongs to this computer and comes last, wherever it is. Only in the
    repository itself, it is a folder like the others, because everyone has it there.

    Args:
        folder: The folder. Without one, only the home folder counts.
    """
    home = home_folder()
    above = [folder, *folder.parents] if folder else []
    top = top_of(folder) if folder else None
    end = above.index(top) + 1 if top else len(above)
    home_is_inside = top is not None and home.is_relative_to(top)
    places: list[tuple[Path, Path, FolderSource]] = [
        (path, path, "project" if n < end else "computer")
        for n, path in enumerate(above)
        if home_is_inside or path != home
    ]
    if not home_is_inside:
        # So one pattern there fits the same file in each repository
        start = top or (above[-1] if above and home not in above else home)
        places.append((home, start, "computer"))
    found = []
    for path, start, source in places:
        if holds_catalog(path):
            # Whoever sets the home folder chooses what is in it
            is_above = source == "computer" and path != home
            catalog = path / CATALOG_PATH
            problem = (distrust_above if is_above else distrust)(catalog.parent)
            found.append(Folder(catalog, start, source, problem))
    return found


def is_address(url: str) -> bool:
    """Tell whether a schema can have a text as its $id, unlike a path or a Git address."""
    # One letter and a colon begin a path on Windows
    has_scheme = re.match(r"[a-z][a-z0-9+.-]+:", url, re.IGNORECASE)
    return bool(has_scheme) and not url.startswith(("file:", PREFIX))


@dataclass(frozen=True)
class Level:
    """The catalogs at one distance from a file, whose schemas count alike.

    Attributes:
        name: Path of the file from the folder that the patterns start in. None if the
            search is not about one file.
        catalogs: The catalogs, each once.
    """

    name: Path | None
    catalogs: list[Catalog]


class Beside(NamedTuple):
    """What is beside a catalog for the address of a schema. All empty if nothing is.

    Attributes:
        file: The file that has the address: its path, or its address with the full
            commit.
        missing: Where a source leads, if there is no such file.
        problem: Why nobody knows whether a file there has the address.
    """

    file: str = ""
    missing: str = ""
    problem: str = ""


class Catalogs:
    """The catalogs in folders that count for a file, each read only once.

    The next ones are only read once a reader asks for them, so a search that ends early
    asks no repository for the rest.

    Attributes:
        file: The file, which need not exist. None if the search is not about one. Then
            all catalogs that others extend count, whatever files they are for.
        folder: The folder whose project counts, if any.
        for_everyone: Whether the search leaves out what is outside the project.
    """

    def __init__(
        self, place: Path | None, git_lookup: GitLookup, *, for_everyone: bool = False
    ) -> None:
        """Start a search. No catalog is read yet.

        Args:
            place: The file or folder. Without one, only the home folder counts.
            git_lookup: Reads the catalogs in other repositories.
            for_everyone: Whether to leave out what is outside the project.
        """
        place = place.resolve() if place else None
        self.file = None if place is None or place.is_dir() else place
        self.folder = self.file.parent if self.file else place
        self.git_lookup = git_lookup
        self.for_everyone = for_everyone
        self.side_files: dict[str, SideFile] = {}
        self.own_files = cache(partial(read_own_files, git_lookup=git_lookup))
        self.read: set[str] = set()
        self.walks = {
            folder: self.read_levels(folder)
            for folder in folders_for(self.folder)
            if not (for_everyone and folder.source == "computer")
        }

    def levels(self, *sources: FolderSource) -> Iterator[Level]:
        """Get the catalogs at each distance, the nearest first, up to a root.

        Args:
            sources: Which folders count: those of the "project", those of the
                "computer", or both.

        Yields:
            The levels of the closest folder first. Each is read once, when the first
            reader gets there.
        """
        for folder in self.walks:
            if folder.source == "computer" and "computer" not in sources:
                # All that follow are too, and nobody asked for their side files
                return
            if folder.problem:
                if folder.place.url not in self.read:
                    told = self.git_lookup.told["catalogs_not_trusted"]
                    told[str(folder.catalog)] = folder.problem
                continue
            if folder.source in sources:
                walk, self.walks[folder] = tee(self.walks[folder])
                yield from walk
            # Nobody knows whether a side file that cannot be read is a root
            if (side := self.side_of(folder)).root or side.problem:
                return

    def side_of(self, folder: Folder) -> SideFile:
        """Get the side file of a folder. Nothing that it extends is read."""
        return self.sides([folder.place])[0]

    def find_root(self, *sources: FolderSource) -> Stop | None:
        """Find the root that keeps another folder from the file, if one does.

        Args:
            sources: Which folders would count without it, as for ``levels``.
        """
        folders = iter([
            folder
            for folder in self.walks
            if folder.source in sources and not folder.problem
        ])
        for folder in folders:
            side = self.side_of(folder)
            if side.problem:
                break
            if side.root and (passed := [str(f.catalog.parent) for f in folders]):
                return Stop(
                    folder.source,
                    f"root in {written_in(side.url)} ends the search there, so what is "
                    f"further away does not count: {', '.join(passed)}",
                )
        return None

    def read_levels(self, folder: Folder) -> Iterator[Level]:
        """Read the catalog of a folder, and then those that it extends, the nearest first.

        Yields:
            One level for each distance. A catalog counts only at its first one.
        """
        name = self.file.relative_to(folder.start) if self.file else None
        places = [folder.place]
        known: set[tuple[str, str]] = set()
        while places:
            # Two refs at the same commit are two catalogs, because one can move on alone
            read = {
                (catalog.place.url, catalog.place.follows): catalog
                for catalog in together(
                    partial(read_catalog, git_lookup=self.git_lookup), places
                )
            }
            level = Level(name, [read[key] for key in read if key not in known])
            known |= read.keys()
            for catalog in level.catalogs:
                self.read.add(catalog.place.url)
                # A side file can name one that did not count as a folder above the file
                place = written_in(catalog.place.url)
                self.git_lookup.told["catalogs_not_trusted"].pop(place, None)
            yield level
            places = self.next_places(level)

    def next_places(self, level: Level) -> list[SchemaInfo]:
        """Get the catalogs that those of a level extend for the file, each once."""
        found: dict[tuple[str, str], SchemaInfo] = {}
        for place, side in self.with_sides(level):
            for extended in extended_by(place, side, level.name):
                found.setdefault((extended.url, extended.follows), extended)
        return list(found.values())

    def with_sides(self, level: Level) -> list[tuple[SchemaInfo, SideFile]]:
        """Get the catalogs of a level that a side file is for, each with that file."""
        catalogs = [
            catalog
            for catalog in level.catalogs
            if can_extend(catalog.place) and not catalog.place.problem
        ]
        sides = self.sides([catalog.place for catalog in catalogs])
        return [(c.place, side) for c, side in zip(catalogs, sides, strict=True)]

    def find_stop(self) -> Stop | None:
        """Find the side file that lets no public schema count for the file, if any."""
        for level in self.levels("project", "computer"):
            for place, side in self.with_sides(level):
                fit, pattern = best_fit(level.name, side.explicit_only, match_from_top)
                if fit:
                    return Stop(
                        place.source,
                        f"explicitOnly in {written_in(side.url)} has the pattern "
                        f"{pattern}, so no schema from a public list or an editor "
                        "extension counts",
                    )
        return None

    def sides(self, catalogs: list[SchemaInfo]) -> list[SideFile]:
        """Get the side files of catalogs. Each is read once in a search."""
        new = [place for place in catalogs if place.url not in self.side_files]
        read = together(partial(read_side_file, git_lookup=self.git_lookup), new)
        for place, side in zip(new, read, strict=True):
            self.side_files[place.url] = side
        return [self.side_files[place.url] for place in catalogs]

    def locate(self, schema: SchemaInfo) -> SchemaInfo:
        """Name the file that has the address of a schema, or say why none is known.

        So an address leads to the same schema, whether a catalog, a file, or a call names
        it. The nearest file counts. If a source leads to a file that is missing, and no
        catalog at the same distance has one, nothing further away takes its place, because
        that would hide a wrong path.

        A folder outside the project is only asked for what it or this computer names, so
        it never changes what an address in the project means.
        """
        if schema.problem or not is_address(schema.url):
            return schema
        missing: list[str] = []
        sources: tuple[FolderSource, ...] = (
            ("project", "computer") if schema.is_outside else ("project",)
        )
        for level in self.levels(*sources):
            found = self.find_beside(level, schema.url)
            files = list(dict.fromkeys(one.file for one in found if one.file))
            if missing and files:
                has = "has" if len(files) == 1 else "have"
                missing.append(
                    f"Further away, {' and '.join(files)} {has} this address"
                )
                break
            if missing:
                continue
            if problem := next((one.problem for one in found if one.problem), ""):
                return replace(schema, problem=problem)
            if len(files) > 1:
                both = " and ".join(files)
                why = f"two catalogs at the same distance have this address: {both}"
                return replace(schema, problem=why)
            if files:
                return replace(schema, file=files[0])
            missing = [one.missing for one in found if one.missing]
        if missing:
            return replace(schema, problem=". ".join(missing))
        return replace(schema, looked_in=self.looked_in(*sources))

    def find_beside(self, level: Level, address: str) -> list[Beside]:
        """Find the schema with an address beside each catalog of a level.

        Returns:
            What the sources lead to, if one of them has the file. Somebody wrote a source
            for the address, and another file with it as its $id can be a copy.
        """
        there = [catalog for catalog in level.catalogs if catalog.is_there]
        for catalog in level.catalogs:
            if not catalog.is_there:
                told = self.git_lookup.told["catalogs_not_read"]
                told[written_in(catalog.place.url)] = catalog.place.problem
        sides = self.sides([catalog.place for catalog in there])
        in_sources = [self.find_in_source(side, address) for side in sides]
        if any(one and one.file for one in in_sources):
            return [one for one in in_sources if one]
        found = list(zip([c.place.url for c in there], in_sources, strict=True))
        # Before the search in each, because a folder can wait for its server
        together(self.own_files, list({url for url, one in found if not one}))
        return [one or self.find_own(url, address) for url, one in found]

    def find_in_source(self, side: SideFile, address: str) -> Beside | None:
        """Find the file that a source gives for an address. None if no source fits."""
        place = written_in(side.url)
        if not re.match(r"https?:", address, re.IGNORECASE):
            return None
        if side.problem:
            return Beside(
                problem=f"{place} cannot be read ({side.problem}), and its key sources "
                "could say where this schema is"
            )
        try:
            url = side.source_of(address)
            if not url:
                return None
            if self.git_lookup.holds(url):
                return Beside(written_in(url))
        except UnusableSchemaError as e:
            return Beside(problem=f"sources in {place} cannot be used for it: {e}")
        shared = parse_git_address(url)
        file = f"{shared.path} in that commit" if shared else written_in(url)
        return Beside(
            missing=f"sources in {place} leads to {file}, and there is no such file"
        )

    def find_own(self, catalog: str, address: str) -> Beside:
        """Find the file that has an address as its $id, beside the catalog with a URL."""
        own = self.own_files(catalog)
        shared = parse_git_address(catalog)
        if shared and own.unlisted:
            # A host that does not answer must not stop the files with a public schema
            told = self.git_lookup.told["catalogs_not_read"]
            told[folder_of(catalog)] = own.unlisted
            return Beside()
        if own.unlisted:
            return Beside(problem=f"{own.unlisted}, and could be this schema")
        file = own.find(address)
        if not file:
            return Beside()
        place = str(replace(shared, path=str(file)) if shared else file)
        if file in own.unread:
            why = own.unread[file]
            return Beside(
                problem=f"{place} cannot be read ({why}), and could be this schema"
            )
        return Beside(place)

    def looked_in(self, *sources: FolderSource) -> str:
        """Say in which folders no file has an address, after a search in all of them.

        If a root keeps others away, one of those can have the file, so that is said too.
        """
        folders = {
            folder_of(catalog.place.url): None
            for level in self.levels(*sources)
            for catalog in level.catalogs
            if catalog.is_there and not self.own_files(catalog.place.url).unlisted
        }
        text = "No source and no readable JSON file has this address in"
        looked_in = f"{text} {', '.join(folders)}" if folders else ""
        root = self.find_root(*sources)
        return ". ".join(filter(None, (looked_in, root.why if root else "")))


def folder_of(catalog: str) -> str:
    """Name the folder of the catalog with a URL, as ``written_in`` names a file."""
    address = parse_git_address(catalog)
    if not address:
        return str(local_path(catalog).parent)
    folder = posixpath.dirname(address.path)
    return str(replace(address, path=folder)) if folder else address.source


def project_folders(folder: Path) -> list[Folder]:
    """Get the folders of a project that can count for a folder, the nearest first."""
    return [
        found
        for found in folders_for(folder)
        if found.source == "project" and not found.problem
    ]


def catalog_to_edit(folder: Path) -> Path | None:
    """Get the project's catalog whose entries count first for the files of a folder.

    Returns:
        The closest one, or the place for one at the top of the Git repository. None
        without any of the two.
    """
    if own := project_folders(folder):
        return own[0].catalog
    top = top_of(folder)
    if not top:
        return None
    place = top / CATALOG_PATH
    return None if place.parent.exists() and distrust(place.parent) else place


def top_of_project(folder: Path) -> Path | None:
    """Get the folder that all other folders of a project are in.

    Returns:
        The top of the Git repository, or else the furthest folder that holds a catalog or
        a side file. None without any of the two.
    """
    own = project_folders(folder)
    return top_of(folder) or (own[-1].catalog.parents[1] if own else None)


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


def catalog_step(level: Level) -> Step:
    """Find the schemas that the catalogs of a level have for its file, or all of them."""
    step = Step()
    for catalog in level.catalogs:
        if catalog.place.problem:
            step.unread.append(catalog.place)
        for entry in catalog.entries:
            fit, pattern = best_fit(level.name, entry.fileMatch, match_from_top)
            if fit or not level.name:
                schema = replace(named_in(catalog.place, entry), pattern=pattern)
                step.known.append(KnownSchema(schema, fit, entry.fileMatch))
    return step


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
    """Get the schema that an entry names, in the catalog of a folder or a shared one."""
    named_by = written_in(catalog.url)
    address = parse_git_address(catalog.url)
    if not address:
        url, problem = address_in(local_path(catalog.url), entry.url)
        return SchemaInfo(
            entry.name,
            url,
            source_of_named(catalog),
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
        source_of_named(catalog),
        implied=False,
        problem=ON_THIS_COMPUTER if url.lower().startswith("file:") else "",
        named_by=named_by,
        extended_by=catalog.named_by,
        description=entry.description,
        # A path stays in the commit that the catalog was read from
        follows="" if url == entry.url else catalog.follows,
    )
