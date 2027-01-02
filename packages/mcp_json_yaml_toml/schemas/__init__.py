"""Schema management package.

Modules:
    models: Pure dataclass definitions (SchemaInfo, SchemaEntry, etc.)
    config_file: Reading and changing the saved schema settings
    loading: Reading catalogs, addresses, patterns, and the schema that a file names
    git_files: Files in other Git repositories (GitFiles, etc.)
    catalog_files: The two files of a catalog, and the schema of the side file
    own_files: The schema files beside a catalog
    local_copies: The copies of a schema on this computer
    lookup: The steps of the search for the schema of a file
    survey: All schemas that a file could have, and a search of the known ones
    scanning: Directory scanning helpers (get_ide_schema_locations, etc.)
    ide_cache: IDE extension schema discovery (IDESchemaProvider, etc.)
    manager: SchemaManager facade class
    messages: What replies say about the choice of a schema
    refresh: New versions of everything that is saved, on request
"""

from __future__ import annotations

from mcp_json_yaml_toml.schemas.ide_cache import IDESchemaProvider
from mcp_json_yaml_toml.schemas.manager import SchemaManager
from mcp_json_yaml_toml.schemas.models import (
    DefaultSchemaStores,
    ExtensionSchemaMapping,
    FileAssociation,
    IDESchemaIndex,
    SchemaCatalog,
    SchemaConfig,
    SchemaEntry,
    SchemaInfo,
)
from mcp_json_yaml_toml.schemas.scanning import (
    CACHE_EXPIRY_SECONDS,
    SCHEMA_STORE_CATALOG_URL,
)

__all__ = [
    "CACHE_EXPIRY_SECONDS",
    "SCHEMA_STORE_CATALOG_URL",
    "DefaultSchemaStores",
    "ExtensionSchemaMapping",
    "FileAssociation",
    "IDESchemaIndex",
    "IDESchemaProvider",
    "SchemaCatalog",
    "SchemaConfig",
    "SchemaEntry",
    "SchemaInfo",
    "SchemaManager",
]
