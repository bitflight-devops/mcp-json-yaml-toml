"""All schemas that a file could have, and not only the one that it has."""

from __future__ import annotations

import time
from dataclasses import dataclass, replace
from itertools import chain, islice, tee
from operator import itemgetter
from typing import TYPE_CHECKING

from mcp_json_yaml_toml.schemas.git_files import GitLookup, checked_address
from mcp_json_yaml_toml.schemas.loading import (
    matching_words,
    normalize_schema_url,
    words_of,
)
from mcp_json_yaml_toml.schemas.lookup import (
    Fit,
    catalog_steps,
    decide,
    project_catalogs,
    with_own_files,
)
from mcp_json_yaml_toml.schemas.manager import FETCH_SECONDS

if TYPE_CHECKING:
    from collections.abc import Iterable
    from pathlib import Path

    from mcp_json_yaml_toml.schemas.lookup import KnownSchema, Step
    from mcp_json_yaml_toml.schemas.manager import SchemaManager
    from mcp_json_yaml_toml.schemas.models import SchemaInfo, Source


@dataclass(frozen=True)
class Survey:
    """The schema that a file has, and all others that a search found.

    Attributes:
        chosen: What the search for the schema of the file gives, as ``decide`` does.
        known: The schemas, starting with what counts first. Several places can name the
            same one.
        sources: What names a schema for the file.
        unread: The places of schemas that cannot be read, each with its problem.
        turned_off: Whether the file says that it has no schema.
        old_copies: Why an old commit was used, for each Git repository that could not be
            refreshed.
    """

    chosen: list[SchemaInfo]
    known: list[KnownSchema]
    sources: set[Source]
    unread: list[SchemaInfo]
    turned_off: bool
    old_copies: dict[str, str]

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
            address = normalize_schema_url(known.schema.url)
            # What names a schema without a pattern does not say what it is for
            if address not in found or found[address].fit == Fit.NAMED:
                found[address] = known
        return list(found.values())


def take_survey(
    schema_manager: SchemaManager, place: Path | None, *, everywhere: bool
) -> Survey:
    """Find all schemas that fit a file, and not only the one that it has.

    This can ask more Git repositories than the search for the schema of the file.

    Args:
        schema_manager: Searches the places of schemas.
        place: The file, which need not exist. For a folder, all schemas of its project
            and of the added catalogs count.
        everywhere: Whether to add all other schemas, whatever files they are for: those
            that the project of the place leads to, those of the added catalogs, and the
            public ones.
    """
    git_lookup = GitLookup(schema_manager.git_files, time.monotonic() + FETCH_SECONDS)
    steps: list[Step] = []
    chosen: list[SchemaInfo] = []
    at_commits: list[SchemaInfo] = []
    folder = place
    if place and not place.is_dir():
        folder = place.resolve().parent
        to_decide, all_steps = tee(schema_manager.steps(place, None, git_lookup))
        chosen = decide(to_decide)
        # Before the other repositories can use up the time
        at_commits = git_lookup.at_commits(chosen)
        steps += all_steps
    if everywhere or folder == place:
        for catalog in project_catalogs(folder) if folder else ():
            steps += catalog_steps(None, catalog, git_lookup)
        steps += islice(schema_manager.list_steps(None), None if everywhere else 1)
    survey = make_survey(steps, chosen, at_commits, git_lookup.old_copies)
    if not folder:
        return survey
    own = with_own_files([known.schema for known in survey.known], folder)
    return replace(
        survey,
        chosen=with_own_files(survey.chosen, folder),
        known=[
            replace(known, schema=schema)
            for known, schema in zip(survey.known, own, strict=True)
        ],
    )


def make_survey(
    steps: list[Step],
    chosen: list[SchemaInfo],
    at_commits: list[SchemaInfo],
    old_copies: dict[str, str],
) -> Survey:
    """Collect what all steps found.

    Args:
        steps: The steps of the search.
        chosen: What ``decide`` got from them.
        at_commits: The same, with the full commit in each address of a Git repository.
        old_copies: As in the survey.
    """
    # A shared catalog names its own schemas with the commit already in the address
    linked = {
        normalize_schema_url(address): found
        for schema, found in zip(chosen, at_commits, strict=True)
        for address in (checked_address(schema).url, found.url)
    }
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
        # Two versions can lead to the same commit
        list({schema.url: schema for schema in at_commits}.values()),
        known,
        {one.schema.source for step in steps for one in step.known},
        list(unread.values()),
        any(step.turns_off for step in steps),
        dict(sorted(old_copies.items())),
    )


def search(known: Iterable[KnownSchema], text: str) -> list[KnownSchema]:
    """Find the schemas in catalogs and extensions that match any word of a text.

    The URL is not searched: most name the site that hosts the schema. Nor are numbers
    in the text: the version in "openapi 3.1.0" fits the names of unrelated schemas.

    Returns:
        The schemas that fit the file first, then those with the most words in their
        name, then those with the most words anywhere, then those with the earliest word
        in their name: a tool comes before what it does, as in "github ci".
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
            ranked.append(((one.fit == Fit.NONE, *rank), one))
    return [one for _, one in sorted(ranked, key=itemgetter(0))]
