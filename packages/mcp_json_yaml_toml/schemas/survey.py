"""All schemas that a file could have, and not only the one that it has."""

from __future__ import annotations

import time
from dataclasses import dataclass, replace
from itertools import chain, tee
from operator import itemgetter
from typing import TYPE_CHECKING

from mcp_json_yaml_toml.schemas.git_files import (
    FETCH_SECONDS,
    GitLookup,
    checked_address,
    followed_url,
)
from mcp_json_yaml_toml.schemas.loading import (
    matching_words,
    normalize_schema_url,
    words_of,
)
from mcp_json_yaml_toml.schemas.lookup import (
    Catalogs,
    Fit,
    Step,
    catalog_step,
    decide,
    each_once,
)

if TYPE_CHECKING:
    from collections.abc import Iterable
    from pathlib import Path

    from mcp_json_yaml_toml.schemas.lookup import KnownSchema
    from mcp_json_yaml_toml.schemas.manager import SchemaManager
    from mcp_json_yaml_toml.schemas.models import SchemaInfo, SearchNotes, Source, Stop


@dataclass(frozen=True)
class Survey:
    """The schema that a file has, and all others that a search found.

    Attributes:
        chosen: What the search for the schema of the file gives, as ``decide`` does.
        known: The schemas, starting with what counts first. Several places can name the
            same one.
        sources: What names a schema for the file, or ends the search for one.
        unread: The places of schemas that cannot be read, each with its problem.
        stop: What ended the search for the schema of the file, if it is no schema.
        missed: Why each list of schemas that could not be loaded is missing, by its URL.
        git_lookup: Read the catalogs of the search.
        catalogs: Those that count for the file or folder.
    """

    chosen: list[SchemaInfo]
    known: list[KnownSchema]
    sources: set[Source]
    unread: list[SchemaInfo]
    stop: Stop | None
    missed: dict[str, str]
    git_lookup: GitLookup
    catalogs: Catalogs

    @property
    def notes(self) -> SearchNotes:
        """What a reader has to know about the search, also in ``located``."""
        return self.git_lookup.notes

    def located(self, schema: SchemaInfo) -> SchemaInfo:
        """Get a schema with the file that has its address, as ``Catalogs.locate`` does."""
        return self.catalogs.locate(schema)

    @property
    def blocked_by(self) -> SchemaInfo | None:
        """The place that has to be read before the file can have a schema, if any."""
        return next((place for place in self.chosen if place in self.unread), None)

    @property
    def used(self) -> SchemaInfo | None:
        """The schema that the file has, or the place that blocks it, if it is only one."""
        return self.chosen[0] if len(self.chosen) == 1 else None

    def listed(self, words: str = "") -> list[KnownSchema]:
        """Get each schema once, or only those that match any of the words."""
        found: dict[str, KnownSchema] = {}
        for known in search(self.known, words) if words else self.known:
            address = normalize_schema_url(followed_url(known.schema))
            # What names a schema without a pattern does not say what it is for
            if address not in found or found[address].fit == Fit.NAMED:
                found[address] = known
        return list(found.values())


def take_survey(
    schema_manager: SchemaManager,
    place: Path | None,
    schema_named: str | None,
    *,
    everywhere: bool,
) -> Survey:
    """Find all schemas that fit a file, and not only the one that it has.

    This can ask more Git repositories than the search for the schema of the file.

    Args:
        schema_manager: Searches the places of schemas.
        place: The file, which need not exist. For a folder, all schemas of its project
            and of this computer count.
        schema_named: The schema that the file names itself, as it stands there.
        everywhere: Whether to add all other schemas, whatever files they are for: those
            that the project of the place leads to, those of this computer, and the
            public ones.
    """
    git_lookup = GitLookup(schema_manager.git_files, time.monotonic() + FETCH_SECONDS)
    steps: list[Step] = []
    decided = Step()
    at_commits: list[SchemaInfo] = []
    catalogs = Catalogs(place, git_lookup)
    of_folder = catalogs
    if place and catalogs.file:
        of_folder = Catalogs(catalogs.folder, git_lookup)
        to_decide, all_steps = tee(
            schema_manager.steps(place, schema_named, None, catalogs)
        )
        decided = decide(to_decide)
        # Before the other repositories can use up the time
        chosen = git_lookup.at_commits(decided.chosen())
        at_commits = [catalogs.locate(schema) for schema in chosen]
        steps += all_steps
    if everywhere or of_folder is catalogs:
        steps += map(catalog_step, of_folder.levels("project"))
        steps += schema_manager.computer_steps(None, of_folder)
        if everywhere:
            steps.append(schema_manager.public_step(None))
    return make_survey(steps, decided, at_commits, git_lookup, catalogs)


def make_survey(
    steps: list[Step],
    decided: Step,
    at_commits: list[SchemaInfo],
    git_lookup: GitLookup,
    catalogs: Catalogs,
) -> Survey:
    """Collect what all steps found.

    Args:
        steps: The steps of the search.
        decided: What ``decide`` got from them.
        at_commits: Its chosen schemas, with the full commit in each address of a Git
            repository.
        git_lookup: As in the survey.
        catalogs: As in the survey.
    """
    # A shared catalog names its own schemas with the commit already in the address
    linked: dict[str, SchemaInfo] = {}
    for schema, found in zip(decided.chosen(), at_commits, strict=True):
        for address in (schema.url, found.url):
            linked.setdefault(normalize_schema_url(address), found)
    known = []
    for step in steps:
        for one in sorted(step.known, key=lambda known: -known.fit):
            schema = checked_address(one.schema)
            # Another place that names the schema of the file does not link the two
            link = linked.get(normalize_schema_url(schema.url), schema)
            if one.fit != Fit.NAMED:
                link = replace(link, name=schema.name, description=schema.description)
            known.append(replace(one, schema=link))
    unread: dict[str, SchemaInfo] = {}
    for place in chain.from_iterable(step.unread for step in steps):
        # The first one is what decides, and it says which catalog led there
        unread.setdefault(place.url, place)
    return Survey(
        each_once(at_commits),
        known,
        {one.schema.source for step in steps for one in step.known if one.fit}
        | {step.stop.source for step in steps if step.stop},
        list(unread.values()),
        decided.stop,
        dict(chain.from_iterable(step.missed.items() for step in steps)),
        git_lookup,
        catalogs,
    )


def search(known: Iterable[KnownSchema], text: str) -> list[KnownSchema]:
    """Find the schemas in catalogs and extensions that match any word of a text.

    The URL is not searched: most name the site that hosts the schema. Nor are numbers
    in the text: the version in "openapi 3.1.0" fits the names of unrelated schemas.

    Returns:
        The schemas that fit the file first, then those that somebody chose for a project
        or for this computer, then the public ones. In each group, those with the most
        words in their name come first, then those with the most words anywhere, then
        those with the earliest word in their name: a tool comes before what it does, as
        in "github ci".
    """
    words = [w for w in dict.fromkeys(words_of(text)) if not w.isdigit()]
    ranked = []
    for one in known:
        name = one.schema.name
        everything = " ".join([name, one.schema.description, *one.patterns])
        matches = len(matching_words(words, everything))
        if matches and one.fit != Fit.NAMED:
            in_name = matching_words(words, name)
            rank = (-len(in_name), -matches, in_name[:1], len(name))
            ranked.append(((one.fit == Fit.NONE, one.schema.implied, *rank), one))
    return [one for _, one in sorted(ranked, key=itemgetter(0))]
