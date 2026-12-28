"""Verification tests for MCP JSON/YAML/TOML server features.

This module contains verification tests for data_query tool and pagination hints.
"""

from __future__ import annotations

import json
from pathlib import Path
from tempfile import TemporaryDirectory

from mcp_json_yaml_toml.backends.base import FormatType
from mcp_json_yaml_toml.models.responses import DataResponse
from mcp_json_yaml_toml.server import data_query


def test_hints() -> None:
    """A large result comes with a cursor and a hint for the next page."""
    with TemporaryDirectory() as folder:
        path = Path(folder) / "large.json"
        path.write_text(json.dumps(list(range(10_000))))
        result = data_query(str(path), ".", output_format=FormatType.JSON)

    assert isinstance(result, DataResponse)
    assert result.nextCursor is not None
    assert result.advisory is not None


if __name__ == "__main__":
    test_hints()
