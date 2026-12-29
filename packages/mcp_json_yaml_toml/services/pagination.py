"""Pagination logic for cursor-based result chunking.

Extracted from server.py to reduce complexity and create a focused, testable module.
"""

from __future__ import annotations

import base64
from typing import Any

from fastmcp.exceptions import ToolError

from mcp_json_yaml_toml.json_utils import dump_json, load_json

__all__ = [
    "ADVISORY_PAGE_THRESHOLD",
    "PAGE_SIZE_CHARS",
    "decode_cursor",
    "encode_cursor",
    "get_pagination_hint",
    "paginate_result",
]

PAGE_SIZE_CHARS = 10000
ADVISORY_PAGE_THRESHOLD = 2


def encode_cursor(offset: int) -> str:
    """Encode pagination offset into opaque cursor token.

    Args:
        offset: Character offset into result string
    """
    cursor_data = dump_json({"offset": offset}).encode()
    return base64.b64encode(cursor_data).decode()


def decode_cursor(cursor: str) -> int:
    """Decode cursor token to extract offset.

    Raises:
        ToolError: If cursor is invalid or malformed
    """
    try:
        offset = load_json(base64.b64decode(cursor))["offset"]
    except (ValueError, TypeError, KeyError):
        offset = None
    if type(offset) is not int or offset < 0:
        raise ToolError(
            "Invalid cursor. Pass the nextCursor of the previous response unchanged, "
            "or leave out cursor to get the first page."
        )
    return offset


def paginate_result(
    result_str: str, cursor: str | None, advisory_hint: str | None = None
) -> dict[str, Any]:
    """Paginate a result string at PAGE_SIZE_CHARS boundary.

    Returns:
        Dictionary with 'data' (page content), 'nextCursor' (if more pages),
        and 'advisory' (if result spans >2 pages)
    """
    offset = 0 if cursor is None else decode_cursor(cursor)

    if cursor is not None and offset >= len(result_str):
        raise ToolError(f"Cursor offset {offset} exceeds result size {len(result_str)}")

    page_end = offset + PAGE_SIZE_CHARS
    page_data = result_str[offset:page_end]

    response: dict[str, Any] = {"data": page_data}

    if page_end < len(result_str):
        response["nextCursor"] = encode_cursor(page_end)

        total_pages = (len(result_str) + PAGE_SIZE_CHARS - 1) // PAGE_SIZE_CHARS
        if total_pages > ADVISORY_PAGE_THRESHOLD:
            base_advisory = (
                f"Result spans {total_pages} pages ({len(result_str):,} chars). "
                "Consider querying for specific keys (e.g., '.data | keys') or counts "
                "(e.g., '.items | length') to reduce result size."
            )
            response["advisory"] = (
                f"{base_advisory} {advisory_hint}" if advisory_hint else base_advisory
            )

    return response


def get_pagination_hint(data: Any) -> str | None:
    """Get advisory hint for paginated data."""
    if isinstance(data, list):
        return "Result is a list. Use '.[start:end]' to slice or '. | length' to count."
    if isinstance(data, dict):
        return "Result is an object. Use '.key' to select or '. | keys' to list keys."
    return None
