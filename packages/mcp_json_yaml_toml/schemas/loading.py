"""Schema content extraction -- functions that extract $schema URLs from file content."""

from __future__ import annotations

import fnmatch
import re
from pathlib import Path
from urllib.request import url2pathname

import orjson
import tomlkit
from tomlkit.exceptions import ParseError, TOMLKitError

from mcp_json_yaml_toml.backends.base import YQError
from mcp_json_yaml_toml.yaml_utils import query_first_document

# Matches strings as well as comments, so that "https://..." is not a comment.
# An unterminated string is matched to the end, so that it is scanned only once.
_STRING_OR_COMMENT_RE = re.compile(
    r'("(?:\\.|[^"\\])*+"?)|//.*?$|/\*.*?\*/', re.DOTALL | re.MULTILINE
)


def local_schema_path(url: str) -> Path | None:
    """Get the path that a file:// URL names, or None for any other URL."""
    if not url.startswith("file://"):
        return None
    path = url.removeprefix("file://").removeprefix("localhost").removesuffix("#")
    return Path(url2pathname(path))


def _strip_json_comments(text: str) -> str:
    """Strip C-style and C++-style comments from JSON text."""
    return _STRING_OR_COMMENT_RE.sub(lambda match: match[1] or "", text)


def _extract_from_json(content: str) -> str | None:
    """Extract $schema from JSON/JSONC content."""
    try:
        data = orjson.loads(content)
    except orjson.JSONDecodeError:
        try:
            clean_content = _strip_json_comments(content)
            data = orjson.loads(clean_content)
        except orjson.JSONDecodeError:
            return None

    if isinstance(data, dict):
        return data.get("$schema")
    return None


def _extract_from_yaml(content: str) -> str | None:
    """Extract $schema from YAML content.

    Supports:
    - yaml-language-server modeline: # yaml-language-server: $schema=URL
    - Top-level $schema key
    """
    modeline_match = re.search(
        r"#\s*yaml-language-server:\s*\$schema=(\S+)", content, re.IGNORECASE
    )
    if modeline_match:
        return modeline_match.group(1)

    # A backslash may be part of an escaped spelling of the key
    if "$schema" not in content and "\\" not in content:
        return None
    try:
        url = query_first_document(content, '.["$schema"]')
    except YQError:
        return None
    return url if isinstance(url, str) else None


def _extract_from_toml(content: str) -> str | None:
    """Extract schema URL from TOML content.

    Supports:
    - Taplo directive: #:schema URL
    - Top-level $schema key
    """
    directive_match = re.search(r"#:schema\s+(\S+)", content)
    if directive_match:
        return directive_match.group(1)

    try:
        data = tomlkit.parse(content)
        return data.get("$schema")
    except (ParseError, TOMLKitError):
        pass
    return None


def _extract_schema_url_from_content(file_path: Path) -> str | None:
    """Attempt to extract $schema URL from file content.

    Supports:
    - JSON/JSONC (top-level "$schema" key)
    - YAML (top-level "$schema" key)
    - TOML (top-level "$schema" key)
    """
    if not file_path.exists():
        return None

    try:
        content = file_path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return None

    # Path.suffix is empty for a dotfile such as ".jsonc"
    match file_path.name.lower().rpartition(".")[2]:
        case "json" | "jsonc":
            return _extract_from_json(content)
        case "yaml" | "yml":
            # YAML files might contain JSON, so fall back to JSON extraction
            return _extract_from_yaml(content) or _extract_from_json(content)
        case "toml":
            return _extract_from_toml(content)
        case _:
            return None


def _match_glob_pattern(file_path: Path, pattern: str) -> bool:
    """Match a file path against a SchemaStore glob pattern.

    Supports:
    - ** for matching any directory depth
    - * for matching any filename part
    - Negation patterns like !(config) are not supported

    Args:
        file_path: Absolute or relative path to match.
        pattern: Glob pattern from SchemaStore (e.g., '**/.github/workflows/*.yml').
    """
    if "!(" in pattern:
        return False

    path_str = str(file_path)

    pattern = pattern.replace("\\", "/")
    path_str = path_str.replace("\\", "/")

    if "**/" in pattern:
        suffix = pattern.split("**/", 1)[1]
        return fnmatch.fnmatch(path_str, "*/" + suffix) or fnmatch.fnmatch(
            path_str, suffix
        )

    return fnmatch.fnmatch(path_str, pattern)
