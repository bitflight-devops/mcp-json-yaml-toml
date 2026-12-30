"""Base types for query execution backends.

Defines the shared type foundation used across the MCP server:
- FormatType enum for supported file formats
- YQResult model for execution results
- Error class hierarchy for execution failures
"""

from __future__ import annotations

from enum import StrEnum
from typing import Any

from pydantic import BaseModel, Field


class YQError(Exception):
    """Base exception for yq execution errors."""


class YQBinaryNotFoundError(YQError):
    """Raised when the platform-specific yq binary cannot be found."""


class YQExecutionError(YQError):
    """Raised when yq execution fails.

    Attributes:
        message: Human-readable error description.
        stderr: Raw stderr output from yq.
        returncode: Process exit code.
    """

    def __init__(self, message: str, stderr: str, returncode: int) -> None:
        """Initialize execution error with details.

        Args:
            message: Human-readable error description.
            stderr: Raw stderr output from yq.
            returncode: Process exit code.
        """
        super().__init__(message)
        self.stderr = stderr
        self.returncode = returncode


class TOMLOutputError(YQExecutionError):
    """Raised when a query succeeds but TOML cannot represent its result."""

    def __init__(self, message: str) -> None:
        """Initialize with the reason the result cannot be written as TOML."""
        super().__init__(message, stderr="", returncode=0)


class YQResult(BaseModel):
    """Result of a yq execution."""

    stdout: str = Field(description="Standard output from yq command")
    stderr: str = Field(default="", description="Standard error from yq command")
    returncode: int = Field(default=0, description="Exit code from yq process")
    data: Any = Field(default=None, description="Parsed output data (if JSON output)")
    rounded: str | None = Field(
        default=None, description="An integer of the input that yq rounded"
    )


class FormatType(StrEnum):
    """Supported file format types for yq operations."""

    JSON = "json"
    JSONL = "jsonl"
    YAML = "yaml"
    TOML = "toml"
    XML = "xml"
    CSV = "csv"
    TSV = "tsv"
    PROPS = "props"


__all__ = [
    "FormatType",
    "TOMLOutputError",
    "YQBinaryNotFoundError",
    "YQError",
    "YQExecutionError",
    "YQResult",
]
