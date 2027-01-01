"""Where FastMCP meets the functions behind the tools."""

from __future__ import annotations

import functools
from typing import TYPE_CHECKING, ParamSpec, TypeVar

from fastmcp.exceptions import ToolError
from fastmcp.tools import tool

from mcp_json_yaml_toml.errors import InputError

if TYPE_CHECKING:
    from collections.abc import Callable

P = ParamSpec("P")
R = TypeVar("R")


def agent_tool(
    *, annotations: dict[str, object], timeout: float | None = None
) -> Callable[[Callable[P, R]], Callable[P, R]]:
    """Make a function a tool, and give an agent the text of an ``InputError`` alone.

    FastMCP puts "Error calling tool" before the text of an error that is not its own,
    and logs it with a traceback.
    """

    def register(run: Callable[P, R]) -> Callable[P, R]:
        @functools.wraps(run)
        def run_for_agent(*args: P.args, **kwargs: P.kwargs) -> R:
            try:
                return run(*args, **kwargs)
            except InputError as e:
                raise ToolError(str(e)) from e

        return tool(annotations=annotations, timeout=timeout)(run_for_agent)

    return register
