"""Shared inputs for the benchmarks.

The files look like what an agent reads with this server: a service configuration in
JSON, YAML, and TOML that names its schema, and a JSON Lines log. They are written once
per session, so that the benchmarks measure only the tools.
"""

from __future__ import annotations

import copy
import json
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

import pytest
import tomlkit

from mcp_json_yaml_toml.backends.binary_manager import get_yq_binary_path
from mcp_json_yaml_toml.runtime import schema_manager
from mcp_json_yaml_toml.schemas.models import SchemaCatalog, SchemaEntry

if TYPE_CHECKING:
    from collections.abc import Generator
    from pathlib import Path

SERVICE_COUNT = 200
LOG_LINES = 2000
SCHEMA_NAME = "services.schema.json"


@dataclass(frozen=True)
class Workspace:
    """Paths and parsed data that the benchmarks share."""

    config: dict[str, Any]
    changed_config: dict[str, Any]
    schema: dict[str, Any]
    log_records: list[dict[str, Any]]
    schema_file: Path
    json_file: Path
    yaml_file: Path
    toml_file: Path
    changed_yaml_file: Path
    log_file: Path
    log_schema_file: Path


def build_config() -> dict[str, Any]:
    """Build a service configuration with a few hundred entries."""
    services = [
        {
            "name": f"service-{index:03d}",
            "image": f"registry.example.com/team-{index % 7}/app:{index % 13}.{index % 5}.0",
            "enabled": index % 3 != 0,
            "replicas": 1 + index % 4,
            "ports": [8000 + index, 9000 + index],
            "env": {
                "LOG_LEVEL": ["debug", "info", "warning"][index % 3],
                "REGION": ["eu-west-1", "us-east-1", "ap-south-1"][index % 3],
                "TIMEOUT_SECONDS": 30 + index % 60,
            },
            "labels": {
                "tier": ["web", "worker", "batch"][index % 3],
                "owner": f"team-{index % 7}",
            },
            "healthcheck": {"path": "/healthz", "interval": 10, "retries": 3},
        }
        for index in range(SERVICE_COUNT)
    ]
    return {
        "version": 2,
        "project": "benchmark-platform",
        "defaults": {"replicas": 1, "restart": "on-failure", "network": "internal"},
        "services": services,
    }


def build_schema() -> dict[str, Any]:
    """Build the JSON Schema that the configuration fits."""
    service = {
        "type": "object",
        "required": ["name", "image", "enabled", "replicas", "ports"],
        "additionalProperties": False,
        "properties": {
            "name": {"type": "string", "pattern": "^[a-z][a-z0-9-]*$"},
            "image": {"type": "string", "minLength": 1},
            "enabled": {"type": "boolean"},
            "replicas": {"type": "integer", "minimum": 1, "maximum": 10},
            "ports": {
                "type": "array",
                "items": {"type": "integer", "minimum": 1, "maximum": 65535},
                "uniqueItems": True,
            },
            "env": {
                "type": "object",
                "additionalProperties": {"type": ["string", "integer", "boolean"]},
            },
            "labels": {"type": "object", "additionalProperties": {"type": "string"}},
            "healthcheck": {
                "type": "object",
                "properties": {
                    "path": {"type": "string"},
                    "interval": {"type": "integer"},
                    "retries": {"type": "integer"},
                },
            },
        },
    }
    return {
        "$schema": "http://json-schema.org/draft-07/schema#",
        "type": "object",
        "required": ["version", "project", "services"],
        "additionalProperties": False,
        "properties": {
            "$schema": {"type": "string"},
            "version": {"type": "integer", "enum": [1, 2]},
            "project": {"type": "string"},
            "defaults": {"type": "object"},
            "services": {"type": "array", "items": {"$ref": "#/definitions/service"}},
        },
        "definitions": {"service": service},
    }


def build_log_records() -> list[dict[str, Any]]:
    """Build the records of a JSON Lines log, like an agent transcript."""
    return [
        {
            "timestamp": f"2026-01-01T00:{index // 60 % 60:02d}:{index % 60:02d}Z",
            "level": ["info", "debug", "warning", "error"][index % 4],
            "service": f"service-{index % SERVICE_COUNT:03d}",
            "message": f"request {index} handled",
            "duration_ms": index % 250,
            "request": {
                "method": ["GET", "POST"][index % 2],
                "path": f"/api/items/{index % 50}",
            },
        }
        for index in range(LOG_LINES)
    ]


LOG_SCHEMA = {
    "type": "object",
    "required": ["timestamp", "level", "message"],
    "properties": {
        "timestamp": {"type": "string"},
        "level": {"enum": ["debug", "info", "warning", "error"]},
        "service": {"type": "string"},
        "message": {"type": "string"},
        "duration_ms": {"type": "integer", "minimum": 0},
        "request": {"type": "object"},
    },
}


def build_catalog() -> SchemaCatalog:
    """Build a catalog as large as Schema Store's in December 2026."""
    entries = [
        SchemaEntry(
            name=f"Tool {number}",
            url=f"https://json.schemastore.org/tool-{number}.json",
            fileMatch=[f"tool-{number}.json", f"**/.tool-{number}/*.yaml"],
        )
        for number in range(1700)
    ]
    workflow = SchemaEntry(
        name="GitHub Workflow",
        url="https://json.schemastore.org/github-workflow.json",
        fileMatch=["**/.github/workflows/*.yml", "**/.github/workflows/*.yaml"],
    )
    return SchemaCatalog(schemas=[*entries, workflow])


def yaml_lines(value: Any, indent: int = 0) -> list[str]:
    """Write a mapping as block YAML, without yq.

    yq runs very slowly under CPU simulation, so the setup must not call it. Strings
    are quoted as JSON, which YAML reads the same way.
    """
    pad = " " * indent
    lines: list[str] = []
    for key, item in value.items():
        if isinstance(item, dict):
            lines += [f"{pad}{key}:", *yaml_lines(item, indent + 2)]
        elif isinstance(item, list) and item and isinstance(item[0], dict):
            lines.append(f"{pad}{key}:")
            for entry in item:
                first, *rest = yaml_lines(entry, indent + 4)
                lines += [f"{pad}  - {first.lstrip()}", *rest]
        else:
            lines.append(f"{pad}{key}: {json.dumps(item)}")
    return lines


def to_yaml(value: dict[str, Any]) -> str:
    """Return the YAML text of a mapping."""
    return "\n".join(yaml_lines(value)) + "\n"


def change_config(config: dict[str, Any]) -> dict[str, Any]:
    """Return a copy of the configuration with the edits of a typical change."""
    changed = copy.deepcopy(config)
    changed["version"] = 1
    for service in changed["services"][::10]:
        service["replicas"] += 1
        service["env"]["LOG_LEVEL"] = "error"
    del changed["services"][-5:]
    return changed


@pytest.fixture(scope="session")
def workspace(tmp_path_factory: pytest.TempPathFactory) -> Generator[Workspace]:
    """Write the benchmark files, and keep schema lookups local and offline.

    Yields:
        The paths and the parsed data of the files.
    """
    root = tmp_path_factory.mktemp("bench")
    cache_dir = root / "schema-cache"
    cache_dir.mkdir()
    # Download yq before any benchmark, so that no measurement includes it
    get_yq_binary_path()

    config = build_config()
    changed = change_config(config)
    schema = build_schema()
    records = build_log_records()

    schema_file = root / SCHEMA_NAME
    schema_file.write_text(json.dumps(schema, indent=2), encoding="utf-8")
    log_schema_file = root / "log.schema.json"
    log_schema_file.write_text(json.dumps(LOG_SCHEMA, indent=2), encoding="utf-8")

    json_file = root / "services.json"
    json_file.write_text(
        json.dumps({"$schema": f"./{SCHEMA_NAME}", **config}, indent=2),
        encoding="utf-8",
    )
    yaml_header = f"# yaml-language-server: $schema=./{SCHEMA_NAME}\n"
    yaml_file = root / "services.yaml"
    yaml_file.write_text(yaml_header + to_yaml(config), encoding="utf-8")
    changed_yaml_file = root / "services-changed.yaml"
    changed_yaml_file.write_text(yaml_header + to_yaml(changed), encoding="utf-8")
    toml_file = root / "services.toml"
    toml_file.write_text(
        f"#:schema ./{SCHEMA_NAME}\n" + tomlkit.dumps(config), encoding="utf-8"
    )
    log_file = root / "requests.jsonl"
    log_file.write_text(
        "".join(json.dumps(record) + "\n" for record in records), encoding="utf-8"
    )

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(schema_manager, "cache_dir", cache_dir)
        patch.setattr(schema_manager, "catalog_path", cache_dir / "catalog.json")
        patch.setattr(schema_manager, "config_path", cache_dir / "schema_config.json")
        # A JSON Lines file cannot name its schema, so the log gets a saved association
        schema_manager.add_file_association(log_file, log_schema_file.as_uri())
        yield Workspace(
            config=config,
            changed_config=changed,
            schema=schema,
            log_records=records,
            schema_file=schema_file,
            json_file=json_file,
            yaml_file=yaml_file,
            toml_file=toml_file,
            changed_yaml_file=changed_yaml_file,
            log_file=log_file,
            log_schema_file=log_schema_file,
        )
