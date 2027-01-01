"""Shared pytest fixtures for mcp_json_yaml_toml testing.

This module provides reusable test infrastructure following modern pytest patterns
with comprehensive type hints and proper fixture scoping.
"""

from __future__ import annotations

import contextlib
import json
import os
import ssl
import threading
from http.server import BaseHTTPRequestHandler
from pathlib import Path
from socketserver import ThreadingTCPServer
from typing import TYPE_CHECKING, Any

import pytest
from loguru import logger

from mcp_json_yaml_toml.backends.binary_manager import get_yq_binary_path
from mcp_json_yaml_toml.config import parse_enabled_formats
from mcp_json_yaml_toml.programs import REPOSITORY_VARIABLES
from mcp_json_yaml_toml.runtime import schema_manager
from mcp_json_yaml_toml.schemas import lookup
from mcp_json_yaml_toml.schemas.git_files import GitFiles
from mcp_json_yaml_toml.tests.fakes import require_fakes_to_run
from mcp_json_yaml_toml.tests.mcp_protocol_client import MCPClient

if TYPE_CHECKING:
    from collections.abc import Callable, Generator

    import trustme
    from _pytest.logging import LogCaptureFixture
    from pytest_mock import MockerFixture


@pytest.fixture(scope="session", autouse=True)
def isolated_schema_config(tmp_path_factory: pytest.TempPathFactory) -> Generator[None]:
    """Keep the shared schema manager's files out of the developer's home directory.

    The cache lasts for the session so that tests download each schema only once.
    """
    cache_dir = tmp_path_factory.mktemp("schemas")
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(schema_manager, "cache_dir", cache_dir)
        patch.setattr(schema_manager, "catalog_path", cache_dir / "catalog.json")
        patch.setattr(schema_manager, "config_path", cache_dir / "schema_config.json")
        patch.setattr(schema_manager, "git_files", GitFiles(cache_dir / "git"))
        yield


@pytest.fixture(scope="session", autouse=True)
def isolated_home(tmp_path_factory: pytest.TempPathFactory) -> Generator[None]:
    """Keep what is in the developer's home folder out of the tests.

    That is the schema associations and the logins. HOME itself stays, because yq is found
    below it.
    """
    empty = tmp_path_factory.mktemp("home")
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(lookup, "home_folder", lambda: empty)
        patch.setenv("NETRC", str(empty / ".netrc"))
        yield


@pytest.fixture(scope="session", autouse=True)
def no_other_repository() -> Generator[None]:
    """Keep tests that commit out of the repository whose Git hook runs them."""
    with pytest.MonkeyPatch.context() as patch:
        for name in REPOSITORY_VARIABLES:
            patch.delenv(name, raising=False)
        yield


@pytest.fixture
def empty_schema_store(
    tmp_path_factory: pytest.TempPathFactory, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Keep a copy of a list without schemas, so that a test does not depend on the network."""
    copy = tmp_path_factory.mktemp("store") / "catalog.json"
    copy.write_text('{"schemas": []}', "utf-8")
    monkeypatch.setattr(schema_manager, "catalog_path", copy)


@pytest.fixture(autouse=True)
def fakes_must_run(
    request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch
) -> Generator[None]:
    """Fail a test whose own fakes the code never calls."""
    name = getattr(request.node, "originalname", request.node.name)
    with require_fakes_to_run(monkeypatch, name):
        yield


@pytest.fixture
def sample_json_config(tmp_path: Path) -> Path:
    """Create sample JSON file for testing.

    Tests: JSON format handling
    How: Write sample JSON config to temp file
    Why: Enable testing without hardcoded paths

    Args:
        tmp_path: Pytest temporary directory

    Returns:
        Path to created JSON file
    """
    config_data = {
        "name": "test-app",
        "version": "1.0.0",
        "database": {
            "host": "localhost",
            "port": 5432,
            "credentials": {"username": "admin", "password": "secret"},
        },
        "features": {"enabled": True, "beta": False},
        "servers": ["server1.example.com", "server2.example.com"],
    }

    file_path = tmp_path / "config.json"
    file_path.write_text(json.dumps(config_data, indent=2), encoding="utf-8")
    return file_path


@pytest.fixture
def sample_yaml_config(tmp_path: Path) -> Path:
    """Create sample YAML file for testing.

    Tests: YAML format handling
    How: Write sample YAML config to temp file
    Why: Enable testing YAML-specific features

    Args:
        tmp_path: Pytest temporary directory

    Returns:
        Path to created YAML file
    """
    yaml_content = """name: test-app
version: 1.0.0
database:
  host: localhost
  port: 5432
  credentials:
    username: admin
    password: secret
features:
  enabled: true
  beta: false
servers:
  - server1.example.com
  - server2.example.com
"""

    file_path = tmp_path / "config.yaml"
    file_path.write_text(yaml_content, encoding="utf-8")
    return file_path


@pytest.fixture
def sample_multi_document_yaml_config(tmp_path: Path) -> Path:
    """Create a multi-document YAML file for testing."""
    yaml_content = """name: app-one
enabled: true
env: dev
---
name: app-two
enabled: false
env: prod
"""
    file_path = tmp_path / "multi.yaml"
    file_path.write_text(yaml_content, encoding="utf-8")
    return file_path


@pytest.fixture
def sample_json_schema(tmp_path: Path) -> Path:
    """Create sample JSON schema file for validation testing.

    Tests: Schema validation functionality
    How: Write JSON schema to temp file
    Why: Enable testing schema validation

    Args:
        tmp_path: Pytest temporary directory

    Returns:
        Path to created JSON schema file
    """
    schema_data = {
        "$schema": "http://json-schema.org/draft-07/schema#",
        "type": "object",
        "properties": {
            "name": {"type": "string"},
            "version": {"type": "string"},
            "database": {
                "type": "object",
                "properties": {"host": {"type": "string"}, "port": {"type": "number"}},
                "required": ["host", "port"],
            },
        },
        "required": ["name", "version"],
    }

    schema_path = tmp_path / "config.schema.json"
    schema_path.write_text(json.dumps(schema_data, indent=2), encoding="utf-8")
    return schema_path


@pytest.fixture
def sample_multi_document_yaml_schema(tmp_path: Path) -> Path:
    """Create one schema file applied to each document in multi-document YAML tests."""
    schema_data = {
        "$schema": "http://json-schema.org/draft-07/schema#",
        "type": "object",
        "properties": {
            "name": {"type": "string"},
            "enabled": {"type": "boolean"},
            "env": {"type": "string"},
        },
        "required": ["name", "enabled", "env"],
    }
    schema_path = tmp_path / "multi-doc.schema.json"
    schema_path.write_text(json.dumps(schema_data, indent=2), encoding="utf-8")
    return schema_path


@pytest.fixture
def sample_multi_document_yaml_schemas(tmp_path: Path) -> tuple[Path, Path]:
    """Create two distinct per-document schemas for multi-document YAML tests."""
    schema1 = {
        "$schema": "http://json-schema.org/draft-07/schema#",
        "type": "object",
        "properties": {"name": {"type": "string"}, "enabled": {"type": "boolean"}},
        "required": ["name", "enabled"],
    }
    schema2 = {
        "$schema": "http://json-schema.org/draft-07/schema#",
        "type": "object",
        "properties": {"name": {"type": "string"}, "env": {"enum": ["prod"]}},
        "required": ["name", "env"],
    }
    schema1_path = tmp_path / "doc-0.schema.json"
    schema2_path = tmp_path / "doc-1.schema.json"
    schema1_path.write_text(json.dumps(schema1, indent=2), encoding="utf-8")
    schema2_path.write_text(json.dumps(schema2, indent=2), encoding="utf-8")
    return schema1_path, schema2_path


@pytest.fixture
def invalid_json_config(tmp_path: Path) -> Path:
    """Create invalid JSON file for error testing.

    Tests: JSON syntax error handling
    How: Write malformed JSON to temp file
    Why: Verify error handling for invalid syntax

    Args:
        tmp_path: Pytest temporary directory

    Returns:
        Path to created invalid JSON file
    """
    file_path = tmp_path / "invalid.json"
    file_path.write_text('{"name": "test", "unclosed": ', encoding="utf-8")
    return file_path


@pytest.fixture(autouse=True)
def clear_config_cache() -> Generator[None, None, None]:
    """Clear config cache before and after each test for isolation."""
    parse_enabled_formats.cache_clear()
    yield
    parse_enabled_formats.cache_clear()


@pytest.fixture
def clean_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    """Clean environment variables for isolated testing.

    Tests: Environment variable isolation
    How: Remove MCP_CONFIG_FORMATS env var and clear config cache
    Why: Ensure tests don't interfere with each other

    Args:
        monkeypatch: Pytest monkeypatch fixture
    """
    monkeypatch.delenv("MCP_CONFIG_FORMATS", raising=False)
    parse_enabled_formats.cache_clear()


@pytest.fixture
def caplog(caplog: LogCaptureFixture) -> Generator[LogCaptureFixture, None, None]:
    """Override caplog to capture loguru output.

    Routes loguru messages to pytest's caplog handler so that
    caplog.text, caplog.records, and caplog.at_level() work as expected.
    This is the official loguru-recommended pattern for pytest integration.

    The filter lambda respects caplog.at_level() calls by checking the
    loguru record level against the caplog handler's current level.
    """
    handler_id = logger.add(
        caplog.handler,
        format="{message}",
        level=0,
        filter=lambda record: record["level"].no >= caplog.handler.level,
        enqueue=False,  # Immediate delivery for test assertions
    )
    yield caplog
    logger.remove(handler_id)


def pytest_configure(config: Any) -> None:
    """Configure pytest with custom markers.

    Args:
        config: Pytest config object
    """
    config.addinivalue_line(
        "markers", "unit: marks unit tests with mocked dependencies"
    )
    config.addinivalue_line(
        "markers", "integration: marks integration tests with real yq binary"
    )
    config.addinivalue_line(
        "markers", "slow: marks tests as slow (deselect with '-m \"not slow\"')"
    )
    config.addinivalue_line(
        "markers", "protocol: marks tests that use actual MCP JSON-RPC protocol"
    )


@pytest.fixture
def mcp_client() -> Generator[MCPClient, None, None]:
    """Provide an MCP client connected via JSON-RPC protocol.

    Tests: MCP protocol communication
    How: Spawn MCP server subprocess, yield initialized client, cleanup on exit
    Why: Enable tests to verify actual protocol behavior including serialization

    This fixture spawns a new MCP server process for each test function,
    ensuring complete isolation. The server communicates via stdin/stdout
    using JSON-RPC 2.0 protocol.

    Yields:
        MCPClient: Initialized client ready for tool calls
    """
    client = MCPClient()
    client.start()
    yield client
    client.stop()


@pytest.fixture(scope="module")
def mcp_client_module() -> Generator[MCPClient, None, None]:
    """Provide an MCP client shared across a test module.

    Tests: MCP protocol communication (shared instance)
    How: Spawn MCP server subprocess once per module
    Why: Improve test performance when isolation per-test is not needed

    Use this fixture when tests within a module don't modify shared state
    and can safely reuse the same MCP server process.

    Yields:
        MCPClient: Initialized client ready for tool calls
    """
    client = MCPClient()
    client.start()
    yield client
    client.stop()


@pytest.fixture
def extensions(tmp_path: Path, mocker: MockerFixture) -> Path:
    """Make a folder that stands for all folders with editor extensions."""
    folder = tmp_path / "extensions"
    folder.mkdir()
    module = "mcp_json_yaml_toml.schemas.ide_cache"
    mocker.patch(f"{module}.expand_ide_patterns", return_value=[folder])
    mocker.patch(
        f"{module}.get_ide_schema_index_path", return_value=tmp_path / "index.json"
    )
    return folder


@pytest.fixture
def home(tmp_path: Path) -> Path:
    path = tmp_path / "home"
    path.mkdir()
    return path


@pytest.fixture
def start_server(home: Path) -> Generator[Callable[..., MCPClient]]:
    clients: list[MCPClient] = []

    def start(*args: str, **env: str) -> MCPClient:
        variables = {
            **os.environ,
            "HOME": str(home),
            "USERPROFILE": str(home),
            "YQ_BINARY_PATH": str(get_yq_binary_path()),
            **env,
        }
        client = MCPClient(variables, list(args))
        clients.append(client)
        client.start()
        return client

    yield start
    for client in clients:
        client.stop()


@pytest.fixture
def start_web(monkeypatch: pytest.MonkeyPatch) -> Generator[Callable[..., None]]:
    """Send every download to this computer, through a proxy in place of each host."""
    for name in ("SSL_CERT_FILE", "SSL_CERT_DIR"):
        monkeypatch.delenv(name, raising=False)

    def start(
        answer: Callable[[BaseHTTPRequestHandler], None],
        certificate_of: Callable[[str], trustme.LeafCert],
        *,
        own: trustme.LeafCert | None = None,
    ) -> None:
        """Start the proxy. One with a certificate of its own is asked through TLS."""

        class Connection(BaseHTTPRequestHandler):
            def do_CONNECT(self) -> None:
                self.send_response(200)
                self.end_headers()
                context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
                certificate_of(self.path.partition(":")[0]).configure_cert(context)
                # A client that refuses the certificate hangs up
                with (
                    contextlib.suppress(OSError),
                    context.wrap_socket(self.connection, server_side=True) as inside,
                ):
                    self.rfile = inside.makefile("rb")
                    self.wfile = inside.makefile("wb")
                    self.handle_one_request()

            def do_GET(self) -> None:
                answer(self)

        # Not an HTTPServer, which asks for the name of 127.0.0.1. On macOS in GitHub
        # Actions the answer takes 35 seconds
        server = stack.enter_context(ThreadingTCPServer(("127.0.0.1", 0), Connection))
        if own:
            context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
            own.configure_cert(context)
            server.socket = context.wrap_socket(server.socket, server_side=True)
        threading.Thread(target=server.serve_forever, args=[0.01]).start()
        stack.callback(server.shutdown)
        proxy = f"{'https' if own else 'http'}://127.0.0.1:{server.server_address[1]}"
        monkeypatch.setenv("http_proxy", proxy)
        monkeypatch.setenv("https_proxy", proxy)
        monkeypatch.setenv("no_proxy", "")

    with contextlib.ExitStack() as stack:
        yield start
