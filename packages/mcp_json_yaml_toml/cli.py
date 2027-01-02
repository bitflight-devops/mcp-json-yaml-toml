"""The command line of the package."""

from __future__ import annotations

import argparse
import signal
import sys
from importlib import import_module

from mcp_json_yaml_toml.check import check_files
from mcp_json_yaml_toml.refresh import refresh_schemas

__all__ = ["main"]


def main() -> None:  # pragma: no cover
    """Check files, fetch new versions of schemas, or start the MCP server."""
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
    commands.add_parser(
        "refresh",
        help="fetch new versions of all schemas, schema catalogs, and shared catalogs that "
        "are saved on this computer",
    )
    options = parser.parse_args()
    if options.command == "check":
        # Python would wait for all downloads that run before it ends
        signal.signal(signal.SIGINT, signal.SIG_DFL)
        sys.exit(check_files(options.files))
    if options.command == "refresh":
        sys.exit(refresh_schemas())
    # Only now, because FastMCP takes longer to load than a check of files
    import_module("mcp_json_yaml_toml.server").serve(hook=options.hook)
