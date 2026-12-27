"""Process-wide state shared by the tools and services."""

from __future__ import annotations

import datetime

from mcp_json_yaml_toml.schemas import SchemaManager

SERVER_START_TIME = datetime.datetime.now(datetime.UTC)
schema_manager = SchemaManager()

__all__ = ["SERVER_START_TIME", "schema_manager"]
