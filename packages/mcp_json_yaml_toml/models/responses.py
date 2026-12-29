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
    """Response for data GET and data_query returns."""

    result: Any = None
    format: str = ""
    paginated: bool = False
    nextCursor: str | None = None
    advisory: str | None = None
    schema_info: SchemaInfo | None = None
    structure_summary: str | None = None


class MutationResponse(ToolResponse):
    """Response for data SET/DELETE/EDIT operations.

    ``changed`` counts the changes of an edit or a dry run, and ``changes`` describes
    the first ones. ``result_file`` is where a dry run wrote the result.
    """

    result: str = ""
    optimized: bool = False
    message: str | None = None
    schema_info: SchemaInfo | None = None
    changed: int | None = None
    changes: list[str] | None = None
    result_file: str | None = None


class ServerInfoResponse(ToolResponse):
    """Response for data_type='meta' server info requests."""

    version: str = ""
    uptime_seconds: float = 0.0
    start_time_epoch: float = 0.0


class ConvertResponse(ToolResponse):
    """Response for data_convert tool."""

    input_file: str = ""
    input_format: str = ""
    output_format: str = ""
    result: str | None = None
    output_file: str | None = None
    message: str | None = None


class MergeResponse(ToolResponse):
    """Response for data_merge tool."""

    file1: str = ""
    file2: str = ""
    output_format: str = ""
    result: str | None = None
    output_file: str | None = None
    message: str | None = None


class DiffResponse(ToolResponse):
    """Response for data_diff tool."""

    file1: str = ""
    file2: str = ""
    file1_format: str = ""
    file2_format: str = ""
    has_differences: bool = False
    summary: str = ""
    differences: dict[str, Any] | None = None  # DeepDiff to_dict() output
    statistics: dict[str, int] | None = None  # Count of changes by type


class ConstraintValidateResponse(DictAccessMixin, BaseModel):
    """Response for constraint_validate tool.

    Does NOT inherit ToolResponse -- different shape from the validation API.
    Uses ``extra="allow"`` so dynamic fields from ``ValidationResult.to_dict()``
    (e.g. ``suggestions``, ``remaining_pattern``) are preserved.
    """

    model_config = {"extra": "allow"}

    valid: bool
    constraint: str = ""
    value: str = ""
    error: str | None = None
    is_partial: bool | None = None
    hint: str | None = None


class ConstraintListResponse(DictAccessMixin, BaseModel):
    """Response for constraint_list tool."""

    constraints: list[dict[str, Any]] = []
    usage: str = ""


class SchemaResponse(DictAccessMixin, BaseModel):
    """Response format for schema retrieval.

    Moved from server.py -- preserves the alias for 'schema' field
    to match the existing API contract.
    """

    success: bool
    file: str
    message: str
    schema_: dict[str, Any] | None = Field(default=None, alias="schema")
    schema_info: SchemaInfo | None = None
    schema_file: str | None = None

    model_config = {"populate_by_name": True, "serialize_by_alias": True}


__all__ = [
    "ConstraintListResponse",
    "ConstraintValidateResponse",
    "ConvertResponse",
    "DataResponse",
    "DiffResponse",
    "MergeResponse",
    "MutationResponse",
    "SchemaResponse",
    "ServerInfoResponse",
    "ToolResponse",
]
