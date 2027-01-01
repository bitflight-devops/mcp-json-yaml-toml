"""Tests for the file with the saved schema settings, which running servers share."""

from __future__ import annotations

import errno
import json
from pathlib import Path

import portalocker
import pytest

from mcp_json_yaml_toml.runtime import schema_manager
from mcp_json_yaml_toml.schemas import SchemaManager, config_file
from mcp_json_yaml_toml.schemas.models import UnusableSchemaError
from mcp_json_yaml_toml.server import data_schema
from mcp_json_yaml_toml.tests.search import find_schemas
from mcp_json_yaml_toml.tools.hook import check_changed_files

pytestmark = pytest.mark.integration

PORT_MUST_BE_TEXT = json.dumps({"properties": {"port": {"type": "string"}}})


@pytest.fixture
def config(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Give the shared schema manager a file of its own."""
    path = tmp_path / "cache" / "schema_config.json"
    path.parent.mkdir()
    monkeypatch.setattr(schema_manager, "config_path", path)
    monkeypatch.setattr(schema_manager, "catalog_problems", {})
    return path


@pytest.fixture
def app(tmp_path: Path) -> Path:
    """Write a file that breaks the schema next to it."""
    (tmp_path / "app.schema.json").write_text(PORT_MUST_BE_TEXT, "utf-8")
    path = tmp_path / "app.json"
    path.write_text('{"port": 80}', "utf-8")
    return path


@pytest.mark.parametrize(
    "content",
    [
        pytest.param(b"", id="empty"),
        pytest.param(b'{"file_associations": {"/a.json": {"sch', id="half-written"),
        pytest.param(b'{"custom_cache_dirs": ["\xff"]}', id="not-utf8"),
        pytest.param(b'{"custom_catalogs": {"acme": 7}}', id="wrong-type"),
    ],
)
def test_saved_settings_when_their_file_is_broken_then_none_is_lost_or_guessed(
    config: Path, app: Path, content: bytes
) -> None:
    config.write_bytes(content)
    schema_url = (app.parent / "app.schema.json").as_uri()

    checked = data_schema("validate", file_path=str(app))
    hook = check_changed_files(str(app.parent), file_path=str(app))
    named = data_schema("validate", file_path=str(app), schema_url=schema_url)
    with pytest.raises(UnusableSchemaError, match=r"schema_config\.json"):
        data_schema("associate", file_path=str(app), schema_url=schema_url)

    assert checked["schema_check"] == "not checked"
    assert config.as_uri() in checked["schema_message"]
    assert config.as_uri() in hook
    assert named["schema_check"] == "invalid"
    assert config.read_bytes() == content


def test_find_when_saved_settings_are_broken_then_searches_the_rest_and_says_so(
    config: Path,
) -> None:
    config.write_bytes(b'{"file_associations": {')

    found = data_schema("find", schema_name="docker compose")

    assert found["success"]
    assert f"{config.as_uri()}: " in found["not_searched"]


def test_schema_search_when_the_cache_folder_is_relative_then_still_works(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)

    assert SchemaManager(Path("cache")).load_custom_catalogs() == {}


def test_validate_when_settings_are_saved_for_the_first_time_then_file_is_not_broken(
    config: Path, app: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    read = type(config).read_bytes

    def save_after_read(path: Path) -> bytes:
        try:
            return read(path)
        finally:
            if path == config:
                path.write_text("{}", encoding="utf-8")

    monkeypatch.setattr(type(config), "read_bytes", save_after_read)

    checked = data_schema("validate", file_path=str(app))

    assert config.as_uri() not in checked["schema_message"]


def test_save_when_the_disk_fails_for_a_moment_then_the_saved_settings_stay(
    config: Path, app: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    content = b'{"custom_cache_dirs": ["/schemas"]}'
    config.write_bytes(content)

    def fail(*_: object, **__: object) -> None:
        raise OSError(errno.EIO, "Input/output error")

    with monkeypatch.context() as disk:
        disk.setattr(type(config), "read_bytes", fail)
        disk.setattr(type(config), "is_file", fail)
        with pytest.raises(UnusableSchemaError):
            SchemaManager().add_file_association(app, "https://a.example/s.json")

    assert config.read_bytes() == content


def test_save_when_the_file_is_a_mount_then_still_saves(
    config: Path, app: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def refuse(*_: object) -> None:
        raise OSError(errno.EBUSY, "Device or resource busy")

    monkeypatch.setattr(type(config), "replace", refuse)

    data_schema("associate", file_path=str(app), schema_url="https://a.example/s.json")

    assert "https://a.example/s.json" in config.read_text(encoding="utf-8")
    assert not list(config.parent.glob("*.part"))


def test_save_when_the_folder_has_no_locks_then_still_saves(
    config: Path, app: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def refuse(*_: object) -> None:
        raise portalocker.LockException("No locks available")

    monkeypatch.setattr(portalocker.portalocker, "LOCKER", refuse)

    data_schema("associate", file_path=str(app), schema_url="app.schema.json")

    assert data_schema("validate", file_path=str(app))["schema_check"] == "invalid"


def test_save_when_another_server_never_ends_its_save_then_says_nothing_was_saved(
    config: Path, app: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(config_file, "LOCK_SECONDS", 0.1)

    with (
        portalocker.Lock(config.with_name("schema_config.json.lock")),
        pytest.raises(TimeoutError, match="Nothing was saved"),
    ):
        data_schema("associate", file_path=str(app), schema_url="app.schema.json")

    assert find_schemas(SchemaManager(config.parent), app).schemas == []


def test_save_when_the_disk_is_full_then_the_saved_settings_stay(
    config: Path, app: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    data_schema("associate", file_path=str(app), schema_url="app.schema.json")

    def write_half(path: Path, content: bytes) -> int:
        with path.open("wb") as file:
            file.write(content[: len(content) // 2])
        raise OSError(28, "No space left on device")

    with monkeypatch.context() as patch:
        patch.setattr(Path, "write_bytes", write_half)
        with pytest.raises(OSError, match=r"not saved.*schema_config\.json .*No space"):
            data_schema("disassociate", file_path=str(app))

    assert data_schema("validate", file_path=str(app))["schema_check"] == "invalid"
    assert not list(config.parent.glob("*.part"))
