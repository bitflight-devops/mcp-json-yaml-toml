"""MCP server for querying and modifying JSON, YAML, and TOML files.

Composes the FastMCP server from the components in ``tools/`` and defines
``main()``. Business logic lives in ``services/``.
"""

from __future__ import annotations

import sys
from pathlib import Path

from fastmcp import FastMCP
from fastmcp.skills.provider import SkillsDirectoryProvider

from mcp_json_yaml_toml.logging import configure_logging
from mcp_json_yaml_toml.models.responses import SchemaResponse
from mcp_json_yaml_toml.runtime import schema_manager
from mcp_json_yaml_toml.tools.constraints import (
    complete_argument,
    constraint_list,
    constraint_validate,
    convert_to_schema,
    explain_config,
    get_constraint_definition,
    list_all_constraints,
    suggest_improvements,
)
from mcp_json_yaml_toml.tools.convert import data_convert, data_merge
from mcp_json_yaml_toml.tools.data import data
from mcp_json_yaml_toml.tools.diff import data_diff
from mcp_json_yaml_toml.tools.hook import check_changed_files
from mcp_json_yaml_toml.tools.query import data_query
from mcp_json_yaml_toml.tools.schema import data_schema
from mcp_json_yaml_toml.version import __version__

mcp = FastMCP(
    "mcp-json-yaml-toml",
    version=__version__,
    description="Query, edit, validate, convert, merge, and diff JSON, YAML, and TOML files.",
    # Clients may show only this text until an agent searches for the tools, so it has
    # to say when to use them
    instructions=(
        "For work on JSON, YAML and TOML files. After you change such a file, by any "
        "means, check it with data_schema: it finds keys and values that the file's "
        "schema does not allow, which are easy to miss. Do the same when you are asked "
        "whether a file is right. For a large or unknown file, or to change many values, "
        "use data: operation get with return_type keys gives an outline, and operation "
        "edit changes all values that a yq expression selects. data also sets or deletes "
        "one key path and keeps comments. data_query reads values with a yq expression. "
        "When a response contains nextCursor, pass it back as cursor to read the next "
        "page."
    ),
    website_url="https://github.com/bitflight-devops/mcp-json-yaml-toml",
    mask_error_details=False,
    tools=[
        constraint_validate,
        constraint_list,
        data_convert,
        data_merge,
        data,
        data_diff,
        data_query,
        data_schema,
    ],
)
for resource in (list_all_constraints, get_constraint_definition):
    mcp.add_resource(resource)
for prompt in (explain_config, suggest_improvements, convert_to_schema):
    mcp.add_prompt(prompt)
mcp.completion(complete_argument)
mcp.add_provider(SkillsDirectoryProvider(Path(__file__).parent / "skills"))

__all__ = [
    "SchemaResponse",
    "complete_argument",
    "constraint_list",
    "constraint_validate",
    "convert_to_schema",
    "data",
    "data_convert",
    "data_diff",
    "data_merge",
    "data_query",
    "data_schema",
    "explain_config",
    "get_constraint_definition",
    "list_all_constraints",
    "main",
    "mcp",
    "schema_manager",
    "suggest_improvements",
]


def main() -> None:  # pragma: no cover
    """Entry point for the MCP server."""
    configure_logging()
    if "--hook" in sys.argv[1:]:
        mcp.add_tool(check_changed_files)
    mcp.run()


if __name__ == "__main__":  # pragma: no cover
    main()
