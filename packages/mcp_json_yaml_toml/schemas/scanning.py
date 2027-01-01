"""Schema directory scanning -- find IDE schema directories from config, environment, and patterns."""

from __future__ import annotations

import contextlib
import logging
import os
import re
from pathlib import Path

from strong_typing.exception import JsonKeyError, JsonTypeError, JsonValueError
from strong_typing.serialization import json_to_object

from mcp_json_yaml_toml.json_utils import load_json
from mcp_json_yaml_toml.schemas.config_file import folder_exists, load_config
from mcp_json_yaml_toml.schemas.models import DefaultSchemaStores, UnusableSchemaError

SCHEMA_STORE_CATALOG_URL = "https://www.schemastore.org/api/json/catalog.json"
CACHE_EXPIRY_SECONDS = 24 * 60 * 60

logger = logging.getLogger(__name__)


def schema_cache_dir() -> Path:
    """Get the default directory for schemas, the catalog, the IDE index, and settings."""
    return Path.home() / ".cache" / "mcp-json-yaml-toml" / "schemas"


def load_default_ide_patterns() -> list[str]:
    """Load default IDE schema patterns from bundled JSON file."""
    try:
        default_stores_path = (
            Path(__file__).parent.parent / "default_schema_stores.json"
        )
        if default_stores_path.exists():
            raw_data = load_json(default_stores_path.read_bytes())
            stores = json_to_object(DefaultSchemaStores, raw_data)
            return stores.ide_patterns
    except (OSError, ValueError, JsonKeyError, JsonTypeError, JsonValueError) as e:
        logger.debug("Failed to load default IDE patterns: %s", e)
    return []


def last_change(path: Path) -> tuple[int, list[int], str]:
    """Get the key that sorts files or folders by the time of their last change.

    In a restored home folder, all times can be the same. Then 1.10.0 is after 1.9.0.
    """
    try:
        changed = path.stat().st_mtime_ns
    except OSError:
        changed = 0
    return changed, [int(number) for number in re.findall(r"\d+", str(path))], str(path)


def expand_ide_patterns() -> list[Path]:
    """Expand IDE patterns to actual paths.

    Returns:
        List of existing schema directories from known IDE locations.
    """
    locations: list[Path] = []
    patterns = load_default_ide_patterns()
    home = Path.home()

    for pattern in patterns:
        expanded_pattern = pattern.replace("~", str(home))
        pattern_path = Path(expanded_pattern)

        if "*" in expanded_pattern:
            parent = pattern_path.parent
            glob_pattern = pattern_path.name
            if folder_exists(parent):
                locations.extend(
                    matched_path
                    for matched_path in parent.glob(glob_pattern)
                    if folder_exists(matched_path)
                )
        elif folder_exists(pattern_path):
            locations.append(pattern_path)

    # Of two versions of an extension, the first one counts
    return sorted(locations, key=last_change, reverse=True)


def get_saved_schema_dirs(config_key: str) -> list[Path]:
    """Get the existing directories that add_dir (custom_cache_dirs) or a scan (discovered_dirs) saved."""
    try:
        config = load_config(schema_cache_dir() / "schema_config.json")
    except UnusableSchemaError:
        return []
    return [
        dir_path
        for dir_path in map(Path, getattr(config, config_key))
        if folder_exists(dir_path)
    ]


def get_variable_schema_dirs() -> list[Path]:
    """Get the existing directories that MCP_SCHEMA_CACHE_DIRS names."""
    names = os.getenv("MCP_SCHEMA_CACHE_DIRS")
    if not names:
        return []
    folders = []
    for name in names.split(os.pathsep):
        with contextlib.suppress(RuntimeError):  # For ~name, if there is no such user
            folders.append(Path(name.strip()).expanduser())
    return [folder for folder in folders if folder_exists(folder)]


def get_user_schema_dirs() -> list[Path]:
    """Get the directories that the user named, those from the add_dir action first."""
    return [*get_saved_schema_dirs("custom_cache_dirs"), *get_variable_schema_dirs()]


def get_ide_schema_locations() -> list[Path]:
    """Get the directories to search for schemas that a scan found or an editor uses."""
    # A scan can find the server's own cache, whose copies expire
    own_cache = schema_cache_dir().resolve()
    scanned = get_saved_schema_dirs("discovered_dirs")
    return [
        *(folder for folder in scanned if folder.resolve() != own_cache),
        *expand_ide_patterns(),
    ]
