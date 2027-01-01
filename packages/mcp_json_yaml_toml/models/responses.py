"""Pydantic response models for all MCP tool return shapes.

These models define the typed response contracts for every tool in the server.
They are the foundation for FMCP-04 typed return values.

All response models support dict-like access (``resp["key"]``, ``"key" in resp``,
``resp.get("key")``) so that existing code consuming ``dict[str, Any]`` continues
to work unchanged after the migration to typed returns.
"""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, Field

from mcp_json_yaml_toml.schemas import SchemaInfo
from mcp_json_yaml_toml.schemas.models import OptionalText


class DictAccessMixin:
    """Mixin that gives Pydantic models dict-like read access.

    Supports ``model["key"]``, ``"key" in model``, and ``model.get(key, default)``.
    Keys whose value is ``None`` are treated as absent (matching the dict behaviour
    of the prior ``exclude_none=True`` pattern).

    Alias-aware: if a key matches a field's alias (e.g. ``"schema"`` for field
    ``schema_``), the field value is returned instead of an unrelated attribute.
    """

    def resolve_field_name(self, key: str) -> str:
        """Resolve an alias to its field name, or return key unchanged."""
        fields: dict[str, Any] = getattr(self, "model_fields", {})
        if key in fields:
            return key
        for name, field_info in fields.items():
            if field_info.alias == key:
                return str(name)
        return key

    def __getitem__(self, key: str) -> Any:
        resolved = self.resolve_field_name(key)
        try:
            return getattr(self, resolved)
        except AttributeError:
            raise KeyError(key) from None

    def __contains__(self, key: object) -> bool:
        if not isinstance(key, str):
            return False
        resolved = self.resolve_field_name(key)
        try:
            return getattr(self, resolved) is not None
        except AttributeError:
            return False

    def get(self, key: str, default: Any = None) -> Any:
        resolved = self.resolve_field_name(key)
        try:
            val = getattr(self, resolved)
        except AttributeError:
            return default
        return val if val is not None else default


class ToolResponse(DictAccessMixin, BaseModel):
    """Base response model for all tool returns."""

    success: bool
    file: str | None = None

    model_config = {"extra": "allow"}


class DataResponse(ToolResponse):
    """The outline that ``data`` returns."""

    result: str
    page: int
    pages: int
    advisory: str | None = None
    schema_info: SchemaInfo | None = None


class ServerInfoResponse(ToolResponse):
    """Response for data_type='meta' server info requests."""

    version: str = ""
    uptime_seconds: float = 0.0
    start_time_epoch: float = 0.0


class SchemaResponse(DictAccessMixin, BaseModel):
    """The schema of a file, or an outline if it does not fit on a page."""

    success: bool
    file: str
    message: str
    title: OptionalText = ""
    description: OptionalText = ""
    outline: OptionalText = ""
    page: int | None = Field(default=None, exclude_if=lambda page: page is None)
    pages: int | None = Field(default=None, exclude_if=lambda pages: pages is None)
    schema_: Any = Field(default=None, alias="schema")
    schema_info: SchemaInfo | None = None
    schema_file: str | None = None

    model_config = {"populate_by_name": True, "serialize_by_alias": True}


__all__ = ["DataResponse", "SchemaResponse", "ServerInfoResponse", "ToolResponse"]
