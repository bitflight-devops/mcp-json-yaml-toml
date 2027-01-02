"""Tests for a check against a schema that links to others, with a server of its own."""

from __future__ import annotations

import contextlib
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import TYPE_CHECKING, Any

import pytest

from mcp_json_yaml_toml.schemas import SchemaManager
from mcp_json_yaml_toml.server import data_schema
from mcp_json_yaml_toml.services import file_check

if TYPE_CHECKING:
    from collections.abc import Callable, Generator
    from pathlib import Path

    from pytest_mock import MockerFixture

pytestmark = pytest.mark.integration


class SchemaServer(ThreadingHTTPServer):
    """Serves schemas by path, and keeps the path of each request."""

    daemon_threads = True
    request_queue_size = 128

    def __init__(self) -> None:
        self.asked: list[str] = []
        self.schemas: dict[str, Any] = {}
        # How many requests have to be there before the first gets its answer
        self.together = threading.Barrier(1)
        super().__init__(("127.0.0.1", 0), SchemaAnswer)

    def address(self, path: str) -> str:
        return f"http://127.0.0.1:{self.server_port}{path}"


class SchemaAnswer(BaseHTTPRequestHandler):
    def do_GET(self) -> None:
        server = self.server
        assert isinstance(server, SchemaServer)
        server.asked.append(self.path)
        server.together.wait()
        schema = server.schemas.get(self.path)
        self.send_response(200 if schema is not None else 404)
        self.end_headers()
        self.wfile.write(json.dumps(schema).encode())

    def log_request(self, code: int | str = "-", size: int | str = "-") -> None:
        """Keep the requests out of the output of the tests."""


@contextlib.contextmanager
def start_web_host() -> Generator[SchemaServer]:
    with SchemaServer() as server:
        threading.Thread(target=server.serve_forever, daemon=True).start()
        try:
            yield server
        finally:
            server.shutdown()


@pytest.fixture
def server(monkeypatch: pytest.MonkeyPatch) -> Generator[SchemaServer]:
    monkeypatch.setenv("NO_PROXY", "127.0.0.1")
    monkeypatch.setenv("no_proxy", "127.0.0.1")
    with start_web_host() as server:
        yield server


@pytest.fixture
def validate(tmp_path: Path, mocker: MockerFixture) -> Callable[..., dict[str, Any]]:
    """Check data against a schema, with a cache that only this test has."""
    manager = SchemaManager(cache_dir=tmp_path / "cache")
    mocker.patch("mcp_json_yaml_toml.tools.schema.schema_manager", manager)

    def run(schema: Any, data: Any) -> dict[str, Any]:
        (tmp_path / "app.json").write_text(json.dumps(data), "utf-8")
        file = tmp_path / "app.schema.json"
        file.write_text(json.dumps(schema), "utf-8")
        result: dict[str, Any] = data_schema(
            "validate", str(tmp_path / "app.json"), schema_path=str(file)
        )
        return result

    return run


def test_validate_when_a_linked_schema_links_further_then_follows_all(
    server: SchemaServer, validate: Callable[..., dict[str, Any]]
) -> None:
    server.schemas = {
        # From its own address, not from that of the schema that links to it
        "/a/server.json": {"properties": {"port": {"$ref": "../b/port.json"}}},
        "/b/port.json": {"$ref": "#/$defs/p", "$defs": {"p": {"type": "integer"}}},
    }
    schema = {"properties": {"server": {"$ref": server.address("/a/server.json")}}}

    result = validate(schema, {"server": {"port": "80"}})

    assert result["schema_check"] == "invalid"
    assert '.server.port is "80"' in result["schema_message"]
    assert server.asked == ["/a/server.json", "/b/port.json"]


@pytest.mark.usefixtures("validate")
def test_validate_when_the_schema_was_downloaded_then_its_links_start_from_its_address(
    tmp_path: Path, server: SchemaServer
) -> None:
    server.schemas = {
        "/a/app.json": {"properties": {"port": {"$ref": "port.json"}}},
        "/a/port.json": {"type": "integer"},
    }
    file = tmp_path / "named.json"
    file.write_text(
        json.dumps({"$schema": server.address("/a/app.json"), "port": "80"}), "utf-8"
    )

    result = data_schema("validate", str(file))

    assert '.port is "80"' in result["schema_message"]


def test_validate_when_the_version_is_a_schema_on_the_web_then_follows_its_rules(
    server: SchemaServer, validate: Callable[..., dict[str, Any]]
) -> None:
    version = "https://json-schema.org/draft/2020-12"
    server.schemas = {
        "/own": {
            "$schema": f"{version}/schema",
            "$vocabulary": {f"{version}/vocab/validation": True},
        }
    }

    for path, state in ("/own", "invalid"), ("/gone", "not checked"):
        schema = {"$schema": server.address(path), "type": "string"}
        assert validate(schema, 1)["schema_check"] == state


def test_validate_when_a_link_is_gone_then_says_why_and_still_finds_other_faults(
    server: SchemaServer, validate: Callable[..., dict[str, Any]]
) -> None:
    server.schemas = {"/port.json": {"type": "integer"}}
    schema = {
        "properties": {
            "port": {"$ref": server.address("/port.json")},
            "host": {"$ref": server.address("/gone.json")},
        }
    }

    right = validate(schema, {"port": 80, "host": "a"})
    wrong = validate(schema, {"port": "80", "host": "a"})

    assert right["schema_check"] == "not checked"
    assert wrong["schema_check"] == "invalid"
    assert '.port is "80"' in wrong["schema_message"]
    for result in right, wrong:
        assert ".host was not fully checked" in result["schema_message"]
        assert "the server answered HTTP 404" in result["schema_message"]


def test_validate_when_a_link_leads_to_a_file_then_says_which_links_it_follows(
    tmp_path: Path, validate: Callable[..., dict[str, Any]]
) -> None:
    linked = tmp_path / "port.json"
    linked.write_text('{"type": "integer"}', "utf-8")

    for link in linked.as_uri(), "port.json":
        result = validate({"properties": {"port": {"$ref": link}}}, {"port": "80"})

        assert result["schema_check"] == "not checked"
        assert "only a link that starts with http" in result["schema_message"]


def test_validate_when_a_schema_links_to_hundreds_then_one_call_gets_them_all(
    server: SchemaServer,
    validate: Callable[..., dict[str, Any]],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(file_check, "CALL_SECONDS", file_check.ANSWER_SECONDS + 15)
    links = [f"/{number}.json" for number in range(600)]
    server.schemas = {link: {"type": "integer"} for link in links}
    schema = {"prefixItems": [{"$ref": server.address(link)} for link in links]}

    assert validate(schema, [1] * len(links))["schema_check"] == "valid"


def test_validate_when_links_take_too_long_then_answers_and_the_next_call_goes_on(
    server: SchemaServer,
    validate: Callable[..., dict[str, Any]],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(file_check, "CALL_SECONDS", file_check.ANSWER_SECONDS + 2)
    links = [f"/{number}.json" for number in range(3000)]
    server.schemas = {link: {"type": "integer"} for link in links}
    schema = {"prefixItems": [{"$ref": server.address(link)} for link in links]}

    first = validate(schema, ["a"] * len(links))
    asked = set(server.asked)
    second = validate(schema, ["a"] * len(links))

    assert asked
    assert set(server.asked) > asked
    # Those that still ran when the first call ended may have been too late for the second
    assert len(server.asked) - len(set(server.asked)) <= file_check.MAX_DOWNLOADS
    for result in first, second:
        # What was there in time still counts
        assert result["schema_check"] == "invalid"
        assert "the time for a check was over" in result["schema_message"]


def test_validate_when_each_linked_schema_links_to_more_then_the_downloads_end(
    server: SchemaServer,
    validate: Callable[..., dict[str, Any]],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(file_check, "MAX_LINKED", 10)
    server.schemas = {
        f"/{number}.json": {
            "properties": {
                "a": {"$ref": f"/{2 * number}.json"},
                "b": {"$ref": f"/{2 * number + 1}.json"},
            }
        }
        for number in range(1, 200)
    }
    schema = {"$ref": server.address("/1.json")}

    for _ in "first", "again":
        result = validate(schema, {"a": {"a": {"a": {"a": {"a": 1}}}}})

        assert result["schema_check"] == "not checked"
        assert "a check uses at most 10 linked schemas" in result["schema_message"]
        # The saved ones count too, or each check would go on where the last one ended
        assert len(server.asked) == 10


def test_validate_when_the_cache_cannot_be_written_then_uses_every_linked_schema(
    tmp_path: Path, server: SchemaServer, validate: Callable[..., dict[str, Any]]
) -> None:
    (tmp_path / "cache").write_text("a file, not a folder", "utf-8")
    links = [f"/{number}.json" for number in range(file_check.MAX_DOWNLOADS)]
    server.together = threading.Barrier(len(links), timeout=10)
    server.schemas = {link: {"type": "integer"} for link in links}
    schema = {"prefixItems": [{"$ref": server.address(link)} for link in links]}

    assert validate(schema, [1] * len(links))["schema_check"] == "valid"


def test_validate_when_the_program_is_too_slow_then_says_that_nothing_was_checked(
    validate: Callable[..., dict[str, Any]], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(file_check, "CALL_SECONDS", 0)

    result = validate({"type": "integer"}, 1)

    assert "parses" not in result
    assert result["schema_check"] == "not checked"
    assert "because that takes more than 0 seconds" in result["schema_message"]
