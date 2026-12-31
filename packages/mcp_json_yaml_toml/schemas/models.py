"""Schema data models -- pure dataclass definitions with no business logic."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Annotated

from pydantic import Field
from strong_typing.auxiliary import Alias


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
            name it. Empty if nothing is known against it, and then replies leave it
            out.
        named_by: The address, with the full commit, of the catalog in another
            repository whose entry names this schema or catalog. Empty for the
            project's own catalog and for any other source, and then replies leave it
            out.
    """

    name: str
    url: str
    source: str
    implied: bool
    problem: Annotated[str, Field(exclude_if=lambda problem: not problem)] = ""
    named_by: Annotated[str, Field(exclude_if=lambda named_by: not named_by)] = ""


@dataclass
class FoundSchemas:
    """What the search for the schema of a file found.

    Attributes:
        schemas: One schema if it is clear which one to use. Several if they fit equally,
            and then none of them may be used. None if nothing fits, or if the file
            turns its schema off.
        old_copies: Why an old commit was used, for each Git repository that the search
            read and could not refresh. A newer one can name other schemas.
    """

    schemas: list[SchemaInfo]
    old_copies: dict[str, str]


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
