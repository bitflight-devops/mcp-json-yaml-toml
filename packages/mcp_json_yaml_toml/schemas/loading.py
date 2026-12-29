"""Schema content extraction -- functions that extract $schema URLs from file content."""

from __future__ import annotations

import fnmatch
import re
from pathlib import Path
from typing import TYPE_CHECKING

import tomlkit
from tomlkit.exceptions import ParseError, TOMLKitError

from mcp_json_yaml_toml.backends.base import YQError
from mcp_json_yaml_toml.json_utils import load_json
from mcp_json_yaml_toml.yaml_utils import query_first_document

if TYPE_CHECKING:
    from collections.abc import Iterable

    from mcp_json_yaml_toml.schemas.models import SchemaInfo

# Matches strings as well as comments, so that "https://..." is not a comment.
# An unterminated string is matched to the end, so that it is scanned only once.
STRING_OR_COMMENT_RE = re.compile(
    r'("(?:\\.|[^"\\])*+"?)|//.*?$|/\*.*?\*/', re.DOTALL | re.MULTILINE
)


def strip_json_comments(text: str) -> str:
    """Strip C-style and C++-style comments from JSON text."""
    return STRING_OR_COMMENT_RE.sub(lambda match: match[1] or "", text)


def extract_from_json(content: str) -> str | None:
    """Extract $schema from JSON/JSONC content."""
    try:
        data = load_json(content)
    except ValueError:
        try:
            clean_content = strip_json_comments(content)
            data = load_json(clean_content)
        except ValueError:
            return None

    url = data.get("$schema") if isinstance(data, dict) else None
    return url if isinstance(url, str) else None


def extract_from_yaml(content: str) -> str | None:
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


def extract_from_toml(content: str) -> str | None:
    """Extract schema URL from TOML content.

    Supports:
    - Taplo directive: #:schema URL
    - Top-level $schema key
    """
    directive_match = re.search(r"#:schema\s+(\S+)", content)
    if directive_match:
        return directive_match.group(1)

    try:
        url = tomlkit.parse(content).get("$schema")
    except (ParseError, TOMLKitError):
        return None
    return url if isinstance(url, str) else None


def extract_schema_url_from_content(file_path: Path) -> str | None:
    """Get the schema URL that a file names, or None if it names none."""
    if not file_path.exists():
        return None

    try:
        content = file_path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return None
    return schema_url_in(content, file_path.name)


def schema_url_in(content: str, filename: str) -> str | None:
    """Get the schema URL that JSON, YAML, or TOML text names.

    It is the value of a top-level "$schema" key, or stands in a YAML comment.
    """
    # Path.suffix is empty for a dotfile such as ".jsonc"
    match filename.lower().rpartition(".")[2]:
        case "json" | "jsonc":
            return extract_from_json(content)
        case "yaml" | "yml":
            # YAML files might contain JSON, so fall back to JSON extraction
            return extract_from_yaml(content) or extract_from_json(content)
        case "toml":
            return extract_from_toml(content)
        case _:
            return None


def match_glob_pattern(file_path: Path, pattern: str) -> bool:
    """Match a file path against a SchemaStore glob pattern.

    Supports:
    - ** for matching any directory depth
    - * for matching any filename part
    - A pattern without **, which matches in any folder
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

    if "/" not in pattern:
        return fnmatch.fnmatch(file_path.name, pattern)

    suffix = pattern.split("**/", 1)[-1].removeprefix("/")
    return fnmatch.fnmatch(path_str, "*/" + suffix) or fnmatch.fnmatch(path_str, suffix)


def normalize_schema_url(url: str) -> str:
    """Give the URLs that serve the same schema one form."""
    url = url.removesuffix("#")
    if url.startswith("http://"):
        url = f"https://{url.removeprefix('http://')}"
    for host in ("https://www.schemastore.org/", "https://json.schemastore.org/"):
        if url.startswith(host):
            return (
                f"https://json.schemastore.org/{url[len(host) :].removesuffix('.json')}"
            )
    return url


def names_folder(pattern: str) -> bool:
    """Tell whether a file pattern spells out a folder, or only the file's name."""
    folders = pattern.replace("\\", "/").split("/")[:-1]
    return any(folder.strip("*?") for folder in folders)


def best_matches(
    file_path: Path, schemas: Iterable[tuple[SchemaInfo, list[str]]]
) -> list[SchemaInfo]:
    """Find the schemas whose patterns fit a file.

    Args:
        file_path: File to find schemas for.
        schemas: Each schema with its file patterns.

    Returns:
        Each schema once. If the pattern of one also names the folder, those that fit
        only the file's name are left out.
    """
    by_folder: dict[str, SchemaInfo] = {}
    by_name: dict[str, SchemaInfo] = {}
    for schema, patterns in schemas:
        for pattern in patterns:
            if file_path.name == pattern or match_glob_pattern(file_path, pattern):
                found = by_folder if names_folder(pattern) else by_name
                found.setdefault(normalize_schema_url(schema.url), schema)
    return list((by_folder or by_name).values())
