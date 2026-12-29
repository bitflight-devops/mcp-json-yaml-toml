"""Schema data models -- pure dataclass definitions with no business logic."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Annotated, Any

from strong_typing.auxiliary import Alias

# Given in place of a schema URL, for a file that has no schema
NO_SCHEMA = "none"


class UnusableSchemaError(Exception):
    """A schema that cannot be fetched or cannot check data. The text says why.

    Attributes:
        document_results: The result for each YAML document, if there are several.
    """

    document_results: list[dict[str, Any]] | None = None


@dataclass
class SchemaInfo:
    """Schema metadata information."""

    name: str
    url: str
    source: str
    description: str = ""

    def is_guess(self) -> bool:
        """Tell whether only a public list of file names links the schema to the file."""
        return self.source in {"catalog", "ide"}


class AmbiguousSchemaError(UnusableSchemaError):
    """Several schemas fit a file, and nothing says which one is right."""

    def __init__(self, candidates: list[SchemaInfo]) -> None:
        """Keep the candidates, to show them to the caller."""
        super().__init__(f"{len(candidates)} schemas match the name of this file")
        self.candidates = candidates


class MismatchedSchemaError(UnusableSchemaError):
    """A guessed schema that the file did not fit before it was edited either."""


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
    version: int = 1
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
