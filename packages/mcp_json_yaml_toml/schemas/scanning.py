"""Schema directory scanning -- find IDE schema directories from config, environment, and patterns."""

from __future__ import annotations

import logging
import os
import re
from pathlib import Path

from strong_typing.exception import JsonKeyError, JsonTypeError, JsonValueError
from strong_typing.serialization import json_to_object

from mcp_json_yaml_toml.json_utils import load_json
from mcp_json_yaml_toml.schemas.config_file import load_config
from mcp_json_yaml_toml.schemas.models import DefaultSchemaStores, UnusableSchemaError

SCHEMA_STORE_CATALOG_URL = "https://www.schemastore.org/api/json/catalog.json"
CACHE_EXPIRY_SECONDS = 24 * 60 * 60

VERSION_RE = re.compile(r"\d+(?:\.\d+)+")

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


def newest_first(name: str) -> tuple[str, list[int], str]:
    """Get the key that sorts 1.10.0 before 1.10.0-beta, 1.10.0.bak, and 1.9.0."""
    parts = VERSION_RE.search(name)
    if parts is None:
        return name, [], ""
    numbers = [-int(number) for number in parts[0].split(".")]
    # The 1 puts 1.10.1 before 1.10
    return name[: parts.start()], [*numbers, 1], name[parts.end() :]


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
            if parent.exists():
                locations.extend(
                    matched_path
                    for matched_path in sorted(
                        parent.glob(glob_pattern),
                        key=lambda path: newest_first(path.name),
                    )
                    if matched_path.is_dir()
                )
        elif pattern_path.exists() and pattern_path.is_dir():
            locations.append(pattern_path)

    return locations


def get_saved_schema_dirs(config_key: str) -> list[Path]:
    """Get the existing directories that add_dir (custom_cache_dirs) or a scan (discovered_dirs) saved."""
    try:
        config = load_config(schema_cache_dir() / "schema_config.json")
    except UnusableSchemaError:
        return []
    return [
        dir_path
        for dir_path in map(Path, getattr(config, config_key))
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


def get_ide_schema_locations() -> list[Path]:
    """Get every directory to search for schemas, in the order in which they count.

    Those that the user named go first, and those of the editors last. An old version of
    an extension can stay on the disk, so the higher version in an editor goes first.
    """
    # A scan can find the server's own cache, whose copies expire
    own_cache = schema_cache_dir().resolve()
    scanned = get_saved_schema_dirs("discovered_dirs")
    return [
        *get_user_schema_dirs(),
        *(folder for folder in scanned if folder.resolve() != own_cache),
        *expand_ide_patterns(),
    ]
