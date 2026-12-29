"""Pagination logic for cursor-based result chunking and structure summarization.

Extracted from server.py to reduce complexity and create a focused, testable module.
"""

from __future__ import annotations

import base64
from typing import Any

from fastmcp.exceptions import ToolError

from mcp_json_yaml_toml.json_utils import dump_json, load_json

__all__ = [
    "ADVISORY_PAGE_THRESHOLD",
    "MAX_PRIMITIVE_DISPLAY_LENGTH",
    "PAGE_SIZE_CHARS",
    "decode_cursor",
    "encode_cursor",
    "get_pagination_hint",
    "paginate_result",
    "summarize_depth_exceeded",
    "summarize_list_structure",
    "summarize_primitive",
    "summarize_structure",
]

PAGE_SIZE_CHARS = 10000
ADVISORY_PAGE_THRESHOLD = 2
MAX_PRIMITIVE_DISPLAY_LENGTH = 100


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


def summarize_list_structure(
    data: list[Any], depth: int, max_depth: int, full_keys_mode: bool
) -> Any:
    """Summarize list structure for summarize_structure.

    Args:
        data: List to summarize
        depth: Current recursion depth
        max_depth: Maximum depth to traverse
        full_keys_mode: If True, show representative structure
    """
    if not data:
        return []

    if full_keys_mode:
        first_item = data[0]
        if isinstance(first_item, (dict, list)):
            return [
                summarize_structure(first_item, depth + 1, max_depth, full_keys_mode)
            ]
        return [type(first_item).__name__]
    summary = f"<list with {len(data)} items>"
    sample = summarize_structure(data[0], depth + 1, max_depth, full_keys_mode)
    return {"__summary__": summary, "first_item_sample": sample}


def summarize_depth_exceeded(data: Any) -> Any:
    """Return summary showing keys for dicts (recursively) when max depth is exceeded.

    Returns:
        Dict with keys mapped to summaries, or type string for primitives
    """
    if isinstance(data, dict):
        return {k: summarize_depth_exceeded(v) for k, v in data.items()}
    if isinstance(data, list):
        return f"<list with {len(data)} items>"
    return type(data).__name__


def summarize_primitive(data: Any, full_keys_mode: bool) -> Any:
    """Summarize a primitive value.

    Args:
        data: The primitive value
        full_keys_mode: If True, return type name only

    Returns:
        Type name or truncated string value
    """
    if full_keys_mode:
        return type(data).__name__
    s = str(data)
    if len(s) <= MAX_PRIMITIVE_DISPLAY_LENGTH:
        return s
    return s[: MAX_PRIMITIVE_DISPLAY_LENGTH - 3] + "..."


def summarize_structure(
    data: Any, depth: int = 0, max_depth: int = 1, full_keys_mode: bool = False
) -> Any:
    """Create a summary of the data structure.

    Args:
        data: The data to summarize
        depth: Current recursion depth
        max_depth: Maximum depth to traverse (ignored if full_keys_mode=True)
        full_keys_mode: If True, recursively show all keys and types without depth limits
    """
    if not full_keys_mode and depth > max_depth:
        return summarize_depth_exceeded(data)

    if isinstance(data, dict):
        return {
            k: summarize_structure(v, depth + 1, max_depth, full_keys_mode)
            for k, v in data.items()
        }
    if isinstance(data, list):
        return summarize_list_structure(data, depth, max_depth, full_keys_mode)
    return summarize_primitive(data, full_keys_mode)


def get_pagination_hint(data: Any) -> str | None:
    """Get advisory hint for paginated data."""
    if isinstance(data, list):
        return "Result is a list. Use '.[start:end]' to slice or '. | length' to count."
    if isinstance(data, dict):
        return "Result is an object. Use '.key' to select or '. | keys' to list keys."
    return None
