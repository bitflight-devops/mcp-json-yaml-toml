"""Schema data models -- pure dataclass definitions with no business logic."""

from __future__ import annotations

from dataclasses import dataclass, field
from operator import not_
from typing import Annotated, Literal

from pydantic import Field
from strong_typing.auxiliary import Alias

# What assigns a schema to a file: the call, this server, the user, the content of the
# file, the project's catalog, a shared one, one on this computer outside the project, an
# added one, SchemaStore.org, or an editor extension
Source = Literal[
    "call",
    "server",
    "user",
    "content",
    "project",
    "shared",
    "computer",
    "added",
    "schemastore",
    "ide",
]

# Which folders with a catalog a search reads: those of the project, or those outside it
FolderSource = Literal["project", "computer"]

# Replies leave it out if it is empty
OptionalText = Annotated[str, Field(exclude_if=not_)]


class UnusableSchemaError(Exception):
    """A schema that cannot be fetched or cannot check data. The text says why."""


@dataclass
class SchemaInfo:
    """A schema that belongs to a file, and how it was found.

    Attributes:
        implied: Whether only a pattern from a public list or an editor extension links
            the file to it, so that it can be the wrong one. Any other schema is
            explicit: somebody assigned it.
        problem: Why it cannot be used. Then the URL can lead to the catalog that would
            name it. Empty if nothing is known against it.
        named_by: Where the link to the file is written. A path if it can be edited
            there: the file itself, the project's catalog, the side file that names a
            catalog, or an added one. Otherwise the address of a catalog, with the full
            commit if it is in another repository, or the ID of an editor extension.
            Empty for the call and for a user schema association.
        extended_by: The side file that brought in the catalog of ``named_by``, in the
            same form. Empty if the project, the user, or the server has it itself.
        pattern: The pattern of the file that links the two.
        description: What the list that names it says about it.
        follows: The tag or branch that led to the commit in the URL, as an address has
            it.
        file: The file that has the URL as its address: its path, or its address with the
            full commit if it is in another repository. It can be a copy on this
            computer. Empty if none is known.
        looked_in: In which folders no file has the URL as its address, what ended that
            search, and which copy does not count, as sentences. Not in replies.
    """

    name: str
    url: str
    source: Source
    implied: bool
    problem: OptionalText = ""
    named_by: OptionalText = ""
    extended_by: OptionalText = ""
    pattern: OptionalText = ""
    description: OptionalText = ""
    follows: OptionalText = ""
    file: OptionalText = ""
    looked_in: Annotated[str, Field(exclude=True)] = ""

    @property
    def is_outside(self) -> bool:
        """Whether nothing in the file's project assigns it, so ``check`` leaves it out."""
        return self.source in {"user", "computer", "added"}


# What a reader has to know about a search, by its key in a reply, and then by the place
# that it is about: which keys of a side file have no effect, because this server does not
# know them, why a catalog above the file does not count unless a side file names it, why
# nobody could look beside a catalog for the address of a schema, what assigns a schema to
# a file and was left out, because it is not in the file's project, and what assigns the
# schema that counts, if that is not in the project. Then the copies that give a schema its
# content, each with the address: those that only this computer has, and those from
# MCP_SCHEMA_CACHE_DIRS
SearchNotes = dict[
    Literal[
        "unknown_keys",
        "catalogs_not_trusted",
        "catalogs_not_read",
        "left_out",
        "outside_the_project",
        "copies_only_on_this_computer",
        "copies_from_cache_dirs",
    ],
    dict[str, str],
]


@dataclass(frozen=True)
class Stop:
    """Why a search ends without a schema, although more places could have one.

    Attributes:
        source: What says so: the file, or a side file of the project, of a shared
            catalog, or of a folder outside the project.
        why: The reason, as a sentence without its point.
    """

    source: Source
    why: str


@dataclass
class FoundSchemas:
    """What the search for the schema of a file found.

    Attributes:
        schemas: One schema if it is clear which one to use. Several if they fit equally,
            and then none of them may be used. None if nothing fits, or if the file
            turns its schema off.
        candidates: How many schemas fit the file in the step of the search that decided.
            For an implied schema, these are all that fit, because that step is the last.
        unavailable: Why each list of schemas that the search needed and could not load is
            missing, by its URL. It can have another schema for the file.
        notes: What a reader has to know about the search.
        unread: The catalogs and folders that the file itself names and that cannot be
            used, each with its problem. Only if the search was asked for them, and only a
            side file names some.
        stop: What ended the search, if it is no schema.
    """

    schemas: list[SchemaInfo]
    candidates: int = 0
    unavailable: dict[str, str] = field(default_factory=dict)
    notes: SearchNotes = field(default_factory=dict)
    unread: list[SchemaInfo] = field(default_factory=list)
    stop: Stop | None = None


@dataclass
class SchemaEntry:
    """A single schema entry from Schema Store catalog."""

    name: str = ""
    url: str = ""
    description: str = ""
    fileMatch: list[str] = field(default_factory=list)
    versions: dict[str, str] = field(default_factory=dict)


@dataclass
class SchemaCatalog:
    """Schema Store catalog structure."""

    schemas: list[SchemaEntry] = field(default_factory=list)
    version: int | float = 1
    schema_ref: Annotated[str, Alias("$schema")] = ""


@dataclass
class FileAssociation:
    """Association between a file and a schema URL."""

    schema_url: str = ""
    source: str = "user"


@dataclass
class SchemaConfig:
    """Local schema configuration structure."""

    file_associations: dict[str, FileAssociation] = field(default_factory=dict)
    custom_cache_dirs: list[str] = field(default_factory=list)
    custom_catalogs: dict[str, str] = field(default_factory=dict)
    discovered_dirs: list[str] = field(default_factory=list)
    last_scan: str | None = None


@dataclass
class DefaultSchemaStores:
    """Default schema stores configuration."""

    ide_patterns: list[str] = field(default_factory=list)


@dataclass
class ExtensionSchemaMapping:
    """A file match pattern -> local schema path mapping from an IDE extension."""

    file_match: list[str]
    schema_path: str  # Absolute path to local schema file
    extension_id: str  # e.g., "davidanson.vscode-markdownlint"


@dataclass
class IDESchemaIndex:
    """Cached index of schemas discovered from IDE extensions."""

    mappings: list[ExtensionSchemaMapping] = field(default_factory=list)
    extension_mtimes: dict[str, float] = field(default_factory=dict)
    last_built: str | None = None
