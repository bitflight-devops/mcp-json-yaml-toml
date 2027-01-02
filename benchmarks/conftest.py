"""Shared inputs for the benchmarks.

The files look like what an agent reads with this server: a service configuration in
JSON, YAML, and TOML that names its schema, a JSON Lines log, files with mistakes, and a
file whose schema links to others. They are written once per session, so that the
benchmarks measure only the tools.
"""

from __future__ import annotations

import json
from copy import deepcopy
from typing import TYPE_CHECKING, Any

import pytest
import tomlkit

from mcp_json_yaml_toml.runtime import schema_manager
from mcp_json_yaml_toml.schemas.manager import download_path
from mcp_json_yaml_toml.schemas.models import SchemaCatalog, SchemaEntry

if TYPE_CHECKING:
    from collections.abc import Generator
    from pathlib import Path

SERVICE_COUNT = 200
LOG_LINES = 2000
SCHEMA_NAME = "services.schema.json"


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


# What a list of ports breaks in either form, once for each item
FORMS_SCHEMA = {
    "anyOf": [
        {"properties": {"ports": {"items": {"type": "integer"}}}},
        {"properties": {"ports": {"maxItems": 1}}, "required": ["host", "user"]},
    ]
}


def build_linked_schemas() -> dict[str, dict[str, Any]]:
    """Build a schema that links to others, which link further, by address.

    Schema Store's schema for ``pyproject.toml`` has this form: one linked schema for the
    settings of each tool, most of which a file does not use.
    """
    tools = [f"tool-{number}" for number in range(12)]
    option = {"description": "What the option changes. " * 8, "$ref": "common.json"}
    schemas: dict[str, dict[str, Any]] = {
        "project": {"properties": {tool: {"$ref": f"{tool}.json"} for tool in tools}},
        "common": {"type": ["boolean", "integer", "string"]},
    }
    for tool in tools:
        options = {f"option-{number}": option for number in range(200)}
        schemas[tool] = {"properties": options, "additionalProperties": False}
    urls = {name: f"https://schemas.example.com/{name}.json" for name in schemas}
    return {urls[name]: {"$id": urls[name], **schemas[name]} for name in schemas}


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
    """Write a mapping as block YAML.

    Strings are quoted as JSON, which YAML reads the same way.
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


@pytest.fixture(scope="session")
def workspace(tmp_path_factory: pytest.TempPathFactory) -> Generator[Path]:
    """Write the benchmark files, and keep schema lookups local and offline.

    Yields:
        The folder of the files.
    """
    root = tmp_path_factory.mktemp("bench")
    cache_dir = root / "schema-cache"
    cache_dir.mkdir()

    def write(name: str, value: dict[str, Any]) -> None:
        (root / name).write_text(json.dumps(value, indent=2), encoding="utf-8")

    config = build_config()
    write(SCHEMA_NAME, build_schema())
    write("services.json", {"$schema": f"./{SCHEMA_NAME}", **config})
    (root / "services.yaml").write_text(
        f"# yaml-language-server: $schema=./{SCHEMA_NAME}\n{to_yaml(config)}",
        encoding="utf-8",
    )
    (root / "services.toml").write_text(
        f"#:schema ./{SCHEMA_NAME}\n{tomlkit.dumps(config)}", encoding="utf-8"
    )

    broken = deepcopy(config)
    for service in broken["services"][::20]:
        service["replicas"] = 0
        service["unknown"] = True
    write("broken.json", {"$schema": f"./{SCHEMA_NAME}", **broken})

    write("forms.schema.json", FORMS_SCHEMA)
    ports = [f"port {number}" for number in range(2000)]
    write("forms.json", {"$schema": "./forms.schema.json", "ports": ports})

    (root / "linked.toml").write_text(
        "#:schema https://schemas.example.com/project.json\n[tool-3]\noption-7 = true\n",
        encoding="utf-8",
    )
    for url, schema in build_linked_schemas().items():
        download_path(cache_dir, url).write_text(json.dumps(schema), encoding="utf-8")

    write("log.schema.json", LOG_SCHEMA)
    log_file = root / "requests.jsonl"
    log_file.write_text(
        "".join(json.dumps(record) + "\n" for record in build_log_records()),
        encoding="utf-8",
    )

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(schema_manager, "cache_dir", cache_dir)
        patch.setattr(schema_manager, "catalog_path", cache_dir / "catalog.json")
        patch.setattr(schema_manager, "config_path", cache_dir / "schema_config.json")
        # A JSON Lines file cannot name its schema, so the log gets a saved association
        schema_manager.add_file_association(
            log_file, (root / "log.schema.json").as_uri()
        )
        yield root
