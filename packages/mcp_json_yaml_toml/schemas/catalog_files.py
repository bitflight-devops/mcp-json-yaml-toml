"""The two files of a catalog: its list of schemas, and the side file with the rest.

The list is in the format of SchemaStore.org. The side file has what that format has no
place for.
"""

from __future__ import annotations

from pathlib import Path

__all__ = ["SIDE_FILE_PATH", "SIDE_FILE_SCHEMA"]

SIDE_FILE_PATH = ".schemas/config.json"
SIDE_FILE_SCHEMA = Path(__file__).with_name("side-file.schema.json")
