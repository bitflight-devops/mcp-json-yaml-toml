"""IDE extension schema discovery -- VS Code extension schema parsing and caching."""

from __future__ import annotations

import contextlib
import datetime
import re
from pathlib import Path
from typing import TYPE_CHECKING, Any

from strong_typing.exception import JsonKeyError, JsonTypeError, JsonValueError
from strong_typing.serialization import json_to_object, object_to_json

from mcp_json_yaml_toml.json_utils import dump_json, load_json
from mcp_json_yaml_toml.schemas.models import (
    ExtensionSchemaMapping,
    IDESchemaIndex,
    SchemaInfo,
)
from mcp_json_yaml_toml.schemas.scanning import expand_ide_patterns, schema_cache_dir

if TYPE_CHECKING:
    from collections.abc import Iterator

# VS Code names the folder <publisher>.<name>-<version>, then -<platform> if any:
# https://github.com/microsoft/vscode/blob/1.151.1/src/vs/platform/extensionManagement/common/extensionManagementUtil.ts#L30-L57
EXTENSION_FOLDER_RE = re.compile(r"(.+)-\d+\.\d+\.\d+(?:-.+)?")


def path_in_extension(schema_path: str) -> tuple[str, ...]:
    """Get the part of a schema's path that is the same in each copy of an extension."""
    parts = Path(schema_path).parts
    for index, part in enumerate(parts):
        if EXTENSION_FOLDER_RE.fullmatch(part):
            return parts[index + 1 :]
    return parts


def get_ide_schema_index_path() -> Path:
    """Get the path to the IDE schema index cache file."""
    return schema_cache_dir() / "ide_schema_index.json"


def extract_validation_mapping(
    validation: dict[str, Any], extension_dir: Path, extension_id: str
) -> ExtensionSchemaMapping | None:
    """Extract schema mapping from a validation entry."""
    file_match = validation.get("fileMatch")
    url = validation.get("url")

    if not file_match or not url:
        return None

    if isinstance(file_match, str):
        file_match = [file_match]
    elif not isinstance(file_match, list):
        return None

    if url.startswith("./"):
        schema_path = extension_dir / url[2:]
    elif url.startswith("/"):
        schema_path = Path(url)
    else:
        schema_path = extension_dir / url

    if schema_path.exists():
        return ExtensionSchemaMapping(
            file_match=file_match,
            schema_path=str(schema_path.resolve()),
            extension_id=extension_id,
        )
    return None


def parse_extension_schemas(extension_dir: Path) -> list[ExtensionSchemaMapping]:
    """Parse a VS Code extension's package.json for schema mappings.

    Extracts `contributes.jsonValidation` and `contributes.yamlValidation`
    entries that map file patterns to bundled schema files.
    """
    mappings: list[ExtensionSchemaMapping] = []
    package_json = extension_dir / "package.json"

    if not package_json.exists():
        return mappings

    try:
        data = load_json(package_json.read_bytes())
    except (OSError, ValueError):
        return mappings

    if not isinstance(data, dict):
        return mappings

    extension_id = data.get("publisher", "")
    extension_name = data.get("name", "")
    if extension_id and extension_name:
        extension_id = f"{extension_id}.{extension_name}"
    else:
        folder = EXTENSION_FOLDER_RE.fullmatch(extension_dir.name)
        extension_id = folder[1] if folder else extension_dir.name

    contributes = data.get("contributes", {})
    if not isinstance(contributes, dict):
        return mappings

    for validation_key in ("jsonValidation", "yamlValidation"):
        validations = contributes.get(validation_key, [])
        if not isinstance(validations, list):
            continue

        for validation in validations:
            if not isinstance(validation, dict):
                continue

            mapping = extract_validation_mapping(
                validation, extension_dir, extension_id
            )
            if mapping:
                mappings.append(mapping)

    return mappings


def find_potential_extension_dirs(extension_dirs: list[Path]) -> Iterator[Path]:
    """Yield potential extension directories from a list of roots."""
    for ext_parent in extension_dirs:
        if not ext_parent.exists() or not ext_parent.is_dir():
            continue

        if (ext_parent / "package.json").exists():
            yield ext_parent
        else:
            try:
                for subdir in ext_parent.iterdir():
                    if subdir.is_dir() and (subdir / "package.json").exists():
                        yield subdir
            except OSError:
                pass


def get_extension_mtimes(extension_dirs: list[Path]) -> dict[str, float]:
    """Map each installed extension's directory to its modification time."""
    mtimes: dict[str, float] = {}
    for ext_dir in find_potential_extension_dirs(extension_dirs):
        with contextlib.suppress(OSError):
            mtimes[str(ext_dir)] = ext_dir.stat().st_mtime
    return mtimes


def build_ide_schema_index(extension_dirs: list[Path]) -> IDESchemaIndex:
    """Build index of schemas from IDE extensions.

    Scans provided directories for extensions with package.json that define
    jsonValidation or yamlValidation.

    Args:
        extension_dirs: List of IDE extension parent directories to scan
                       (e.g., ~/.antigravity/extensions/).
    """
    all_mappings: list[ExtensionSchemaMapping] = []
    extension_mtimes = get_extension_mtimes(extension_dirs)

    for ext_dir in find_potential_extension_dirs(extension_dirs):
        all_mappings.extend(parse_extension_schemas(ext_dir))

    return IDESchemaIndex(
        mappings=all_mappings,
        extension_mtimes=extension_mtimes,
        last_built=datetime.datetime.now(datetime.UTC).isoformat(),
    )


class IDESchemaProvider:
    """Manages discovery and caching of IDE extension schemas."""

    def __init__(self) -> None:
        """Initialize the IDE schema provider."""
        self.cache: IDESchemaIndex | None = None

    def get_index(self) -> IDESchemaIndex:
        """Get the IDE schema index, building and caching as needed."""
        if self.cache is not None:
            return self.cache

        index = self.load_index()
        if index is not None:
            self.cache = index
            return index

        extension_dirs = expand_ide_patterns()
        index = build_ide_schema_index(extension_dirs)

        self.save_index(index)
        self.cache = index

        return index

    def schemas(self) -> Iterator[tuple[SchemaInfo, list[str]]]:
        """List the schemas of the installed extensions, each with its file patterns.

        Yields:
            Each schema once, even if several versions of its extension are installed,
            or several editors have it.
        """
        schemas: dict[tuple[str, tuple[str, ...]], tuple[SchemaInfo, list[str]]] = {}
        for mapping in self.get_index().mappings:
            place = (mapping.extension_id, path_in_extension(mapping.schema_path))
            schema = SchemaInfo(
                name=mapping.extension_id,
                url=f"file://{mapping.schema_path}",
                source="ide",
                implied=True,
                named_by=mapping.extension_id,
            )
            _, patterns = schemas.setdefault(place, (schema, []))
            patterns.extend(mapping.file_match)
        yield from schemas.values()

    def load_index(self) -> IDESchemaIndex | None:
        """Load IDE schema index from cache if valid."""
        index_path = get_ide_schema_index_path()
        if not index_path.exists():
            return None

        try:
            raw_data = load_json(index_path.read_bytes())
            index = json_to_object(IDESchemaIndex, raw_data)
        except (OSError, ValueError, JsonKeyError, JsonTypeError, JsonValueError):
            return None

        # Rebuild when an extension was added, removed, or updated. The order says which
        # version of an extension counts.
        installed = get_extension_mtimes(expand_ide_patterns())
        if list(index.extension_mtimes.items()) != list(installed.items()):
            return None

        return index

    def save_index(self, index: IDESchemaIndex) -> None:
        """Save IDE schema index to cache file."""
        index_path = get_ide_schema_index_path()
        # Without a writable cache, the index is rebuilt in the next process
        with contextlib.suppress(OSError):
            index_path.parent.mkdir(parents=True, exist_ok=True)
            index_path.write_bytes(dump_json(object_to_json(index), indent=2).encode())
