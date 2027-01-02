"""The search for the schemas of a file, as the tools start it."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from mcp_json_yaml_toml.backends.core import schema_named_in

if TYPE_CHECKING:
    from pathlib import Path

    from mcp_json_yaml_toml.schemas.manager import SchemaManager
    from mcp_json_yaml_toml.schemas.models import FoundSchemas


def find_schemas(manager: SchemaManager, path: Path, **options: Any) -> FoundSchemas:
    """Find the schemas of a file, with the one that it names itself."""
    return manager.find_schemas(path, schema_named_in(path, seconds=10), **options)


TAKES = {
    "string": "a string",
    "integer": "a whole number",
    "boolean": "true or false",
    "array": "a list",
    "object": "an object",
    "null": "null",
}


def breaks(value_type: str, value: str = "7", path: str = ".id") -> str:
    """Say what a check finds if the schema takes another type on the first line.

    The tests of the search give each schema a type of its own, so this tells which one
    was found.
    """
    return f"Line 1: {path} is {value}, and the schema takes {TAKES[value_type]}."
