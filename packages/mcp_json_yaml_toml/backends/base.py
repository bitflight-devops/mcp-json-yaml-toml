"""The formats of the data files."""

from __future__ import annotations

from enum import StrEnum


class FormatType(StrEnum):
    """Supported file format types."""

    JSON = "json"
    JSONL = "jsonl"
    YAML = "yaml"
    TOML = "toml"


__all__ = ["FormatType"]
