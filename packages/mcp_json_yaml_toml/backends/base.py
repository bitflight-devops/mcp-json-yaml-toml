"""Base types for query execution backends.

Defines the shared type foundation used across the MCP server:
- FormatType enum for supported file formats
- Error class hierarchy for execution failures
"""

from __future__ import annotations

from enum import StrEnum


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


class FormatType(StrEnum):
    """Supported file format types for yq operations."""

    JSON = "json"
    JSONL = "jsonl"
    YAML = "yaml"
    TOML = "toml"
    XML = "xml"


__all__ = ["FormatType", "YQBinaryNotFoundError", "YQError", "YQExecutionError"]
