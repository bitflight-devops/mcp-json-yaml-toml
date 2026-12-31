"""MCP server for the structure and the schemas of JSON, YAML, and TOML files.

Composes the FastMCP server from the components in ``tools/`` and defines
``main()``. Business logic lives in ``services/``.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from fastmcp import FastMCP
from fastmcp.skills.provider import SkillsDirectoryProvider

from mcp_json_yaml_toml.check import check_files
from mcp_json_yaml_toml.logging import configure_logging
from mcp_json_yaml_toml.models.responses import SchemaResponse
from mcp_json_yaml_toml.runtime import schema_manager
from mcp_json_yaml_toml.tools.data import data
from mcp_json_yaml_toml.tools.diff import data_diff
from mcp_json_yaml_toml.tools.hook import check_changed_files
from mcp_json_yaml_toml.tools.prompts import (
    convert_to_schema,
    explain_config,
    suggest_improvements,
)
from mcp_json_yaml_toml.tools.schema import data_schema, setup_jyt, setup_schemas
from mcp_json_yaml_toml.version import __version__

mcp = FastMCP(
    "mcp-json-yaml-toml",
    version=__version__,
    description="Show the structure of JSON, JSON Lines, YAML, and TOML files, check them against their schemas, and compare them.",
    # Clients may show only this text until an agent searches for the tools, so it has
    # to say when to use them
    instructions=(
        "For work on JSON, JSON Lines (.jsonl), YAML and TOML files. Before you read values "
        "from a large or unknown file, call data for an outline: it shows the paths in the file, "
        "with type, count and size, so you know what to ask for. Then read the values "
        "with your own tools: jq or Python for JSON, yq for YAML, and Python's tomllib for TOML, "
        "because yq loses values of some TOML files. Check a file with data_schema before "
        "you rely on it, and after you edit it with your own tools: it finds keys and values that the file's "
        "schema does not allow, which are easy to miss. Do the same when you are asked "
        "whether a file is right."
    ),
    website_url="https://github.com/bitflight-devops/mcp-json-yaml-toml",
    mask_error_details=False,
    tools=[data, data_diff, data_schema],
)
for prompt in (
    explain_config,
    suggest_improvements,
    convert_to_schema,
    setup_jyt,
    setup_schemas,
):
    mcp.add_prompt(prompt)
mcp.add_provider(SkillsDirectoryProvider(Path(__file__).parent / "skills"))

__all__ = [
    "SchemaResponse",
    "convert_to_schema",
    "data",
    "data_diff",
    "data_schema",
    "explain_config",
    "main",
    "mcp",
    "schema_manager",
    "setup_jyt",
    "setup_schemas",
    "suggest_improvements",
]


def main() -> None:  # pragma: no cover
    """Check files, or start the MCP server."""
    parser = argparse.ArgumentParser(
        prog="mcp-json-yaml-toml",
        description="Without a command, start the MCP server on standard input and output.",
        allow_abbrev=False,
    )
    parser.add_argument(
        "--hook", action="store_true", help="add the tool that the plugins call"
    )
    commands = parser.add_subparsers(dest="command")
    check = commands.add_parser(
        "check", help="check that files can be parsed and fit their schemas"
    )
    check.add_argument("files", nargs="*", metavar="FILE")
    options = parser.parse_args()
    if options.command == "check":
        sys.exit(check_files(options.files))
    configure_logging()
    if options.hook:
        mcp.add_tool(check_changed_files)
    # The banner asks PyPI for the newest version of FastMCP
    mcp.run(show_banner=False)


if __name__ == "__main__":  # pragma: no cover
    main()
