"""Schema directory scanning -- find IDE schema directories from config, environment, and patterns."""

from __future__ import annotations

import logging
import os
from pathlib import Path

import orjson
from strong_typing.exception import JsonKeyError, JsonTypeError, JsonValueError
from strong_typing.serialization import json_to_object

from mcp_json_yaml_toml.schemas.models import DefaultSchemaStores

SCHEMA_STORE_CATALOG_URL = "https://www.schemastore.org/api/json/catalog.json"
CACHE_EXPIRY_SECONDS = 24 * 60 * 60

logger = logging.getLogger(__name__)


def _load_default_ide_patterns() -> list[str]:
    """Load default IDE schema patterns from bundled JSON file."""
    try:
        default_stores_path = (
            Path(__file__).parent.parent / "default_schema_stores.json"
        )
        if default_stores_path.exists():
            raw_data = orjson.loads(default_stores_path.read_bytes())
            stores = json_to_object(DefaultSchemaStores, raw_data)
            return stores.ide_patterns
    except (
        OSError,
        orjson.JSONDecodeError,
        JsonKeyError,
        JsonTypeError,
        JsonValueError,
    ) as e:
        logger.debug("Failed to load default IDE patterns: %s", e)
    return []


def _expand_ide_patterns() -> list[Path]:
    """Expand IDE patterns to actual paths.

    Returns:
        List of existing schema directories from known IDE locations.
    """
    locations: list[Path] = []
    patterns = _load_default_ide_patterns()
    home = Path.home()

    for pattern in patterns:
        expanded_pattern = pattern.replace("~", str(home))
        pattern_path = Path(expanded_pattern)

        if "*" in expanded_pattern:
            parent = pattern_path.parent
            glob_pattern = pattern_path.name
            if parent.exists():
                locations.extend(
                    matched_path
                    for matched_path in parent.glob(glob_pattern)
                    if matched_path.is_dir()
                )
        elif pattern_path.exists() and pattern_path.is_dir():
            locations.append(pattern_path)

    return locations


def get_saved_schema_dirs(config_key: str) -> list[Path]:
    """Get the directories listed under a key of schema_config.json that exist."""
    home = Path.home()

    config_path = (
        home / ".cache" / "mcp-json-yaml-toml" / "schemas" / "schema_config.json"
    )
    if not config_path.exists():
        return []
    try:
        config = orjson.loads(config_path.read_bytes())
    except orjson.JSONDecodeError:
        return []
    return [
        dir_path
        for dir_path in map(Path, config.get(config_key, []))
        if dir_path.is_dir()
    ]


def get_user_schema_dirs() -> list[Path]:
    """Get the directories that the user named as schema directories.

    They come from the add_dir action and from MCP_SCHEMA_CACHE_DIRS.
    """
    locations = get_saved_schema_dirs("custom_cache_dirs")
    env_dirs = os.getenv("MCP_SCHEMA_CACHE_DIRS")
    if env_dirs:
        for dir_str in env_dirs.split(os.pathsep):
            dir_path = Path(dir_str.strip()).expanduser()
            if dir_path.exists() and dir_path.is_dir():
                locations.append(dir_path)
    return locations


def _get_ide_schema_locations() -> list[Path]:
    """Get every directory that may hold a copy of a schema.

    The user's own directories come first, then the ones that a scan found, then
    known IDE patterns from default_schema_stores.json.
    """
    return [
        *get_user_schema_dirs(),
        *get_saved_schema_dirs("discovered_dirs"),
        *_expand_ide_patterns(),
    ]
