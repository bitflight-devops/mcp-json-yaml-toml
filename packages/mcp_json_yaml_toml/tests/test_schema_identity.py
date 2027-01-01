from __future__ import annotations

import json
import os
from pathlib import Path
from typing import TYPE_CHECKING, Any
from urllib.parse import unquote

import httpx
import pytest

from mcp_json_yaml_toml.backends.binary_manager import get_yq_binary_path
from mcp_json_yaml_toml.runtime import schema_manager
from mcp_json_yaml_toml.schemas import SchemaManager, loading
from mcp_json_yaml_toml.schemas.manager import cache_name, download_path
from mcp_json_yaml_toml.schemas.models import UnusableSchemaError
from mcp_json_yaml_toml.server import data_schema
from mcp_json_yaml_toml.services.get_operations import get_schema

if TYPE_CHECKING:
    from pytest_mock import MockerFixture

    from mcp_json_yaml_toml.models.responses import SchemaResponse

URL = "https://acme.example/config.schema.json"
DOWNLOADED = {"title": "downloaded", "type": "object"}
LOCAL = {"title": "local"}
EXTENSION = ".vscode/extensions/acme.tool-1.0.0"


@pytest.fixture
def home(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, mocker: MockerFixture
) -> Path:
    monkeypatch.setenv("YQ_BINARY_PATH", str(get_yq_binary_path()))
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    monkeypatch.delenv("MCP_SCHEMA_CACHE_DIRS", raising=False)
    mocker.patch(
        "httpx.HTTPTransport.handle_request",
        side_effect=lambda _: httpx.Response(200, json=DOWNLOADED),
    )
    return tmp_path


def save(path: Path, content: Any) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    text = content if isinstance(content, str) else json.dumps(content)
    path.write_text(text, encoding="utf-8")
    return path


def reply_for(home: Path, url: str) -> SchemaResponse:
    config = save(home / "project" / "settings.json", {"$schema": url})
    return get_schema(config, SchemaManager())


def schema_for(home: Path, url: str) -> Any:
    return reply_for(home, url).schema_


def test_schema_when_extension_has_file_of_same_name_then_is_not_replaced(
    home: Path,
) -> None:
    save(home / EXTENSION / "package.json", {"name": "tool", "publisher": "acme"})

    assert schema_for(home, "https://www.schemastore.org/package.json") == DOWNLOADED


def test_schema_when_scan_finds_file_of_same_name_then_is_not_replaced(
    home: Path,
) -> None:
    save(home / "other" / "app.schema.json", {})
    save(home / "other" / "package.json", {"name": "other"})
    SchemaManager().scan_for_schema_dirs([home / "other"])

    assert schema_for(home, "https://www.schemastore.org/package.json") == DOWNLOADED


def test_schema_when_several_folders_have_a_copy_then_the_last_changed_one_wins(
    home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The first copies are the largest, so a search that takes the fastest one fails."""
    # The user named the first two. The others are in the order of their last change,
    # but the last two have the same time.
    folders = [
        home / "added",
        home / "environment",
        home / ".cursor" / "extensions" / "acme.tool-1.10.0",
        home / "scanned" / "v10" / "schemas",
        home / ".vscode" / "extensions" / "acme.tool-1.9.0",
        home / "scanned" / "v9" / "schemas",
        home / ".vscode" / "extensions" / "acme.tool-1.8.10",
        home / ".vscode" / "extensions" / "acme.tool-1.8.9",
    ]
    times = [0, 0, 6, 5, 4, 3, 2, 2]
    for size, (folder, changed) in enumerate(zip(folders, times, strict=True)):
        words = ["x" * 9] * 50_000 * (len(folders) - size)
        copy = save(
            folder / "copy.json", {"$id": URL, "title": str(folder), "enum": words}
        )
        os.utime(copy, (changed, changed))
        # Another file in the folder does not make the copy newer
        os.utime(folder, (100 - changed, 100 - changed))
    manager = SchemaManager()
    manager.add_custom_dir(folders[0])
    monkeypatch.setenv("MCP_SCHEMA_CACHE_DIRS", str(folders[1]))
    manager.scan_for_schema_dirs([home / "scanned"])

    winners = []
    for folder in folders:
        winners.append(reply_for(home, URL).title)
        (folder / "copy.json").unlink()

    assert winners == [str(folder) for folder in folders]


@pytest.fixture
def config(home: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setattr(schema_manager, "cache_dir", SchemaManager().cache_dir)
    (home / "added").mkdir()
    SchemaManager().add_custom_dir(home / "added")
    return save(home / "project" / "settings.json", {"$schema": URL})


def test_validate_when_a_copy_is_added_after_a_download_then_uses_the_copy(
    home: Path, config: Path
) -> None:
    before = data_schema("validate", str(config))
    save(home / "added" / "copy.json", {"$id": URL, "type": "array"})
    after = data_schema("validate", str(config))

    assert (before["schema_check"], after["schema_check"]) == ("valid", "invalid")


def test_validate_when_a_copy_is_edited_then_uses_the_new_text(
    home: Path, config: Path
) -> None:
    copy = save(home / "added" / "copy.json", {"$id": URL, "type": "array"})
    before = data_schema("validate", str(config))
    save(copy, {"$id": URL, "type": "object"})
    after = data_schema("validate", str(config))

    assert (before["schema_check"], after["schema_check"]) == ("invalid", "valid")


def test_validate_when_a_file_gets_another_id_then_it_is_a_copy_from_then_on(
    home: Path, config: Path
) -> None:
    other = {"$id": "https://acme.example/other.json", "type": "array"}
    copy = save(home / "added" / "copy.json", other)
    before = data_schema("validate", str(config))
    save(copy, {"$id": URL, "type": "array"})
    after = data_schema("validate", str(config))

    assert (before["schema_check"], after["schema_check"]) == ("valid", "invalid")


def test_validate_when_a_copy_is_deleted_then_uses_the_download(
    home: Path, config: Path
) -> None:
    copy = save(home / "added" / "copy.json", {"$id": URL, "type": "array"})
    before = data_schema("validate", str(config))
    copy.unlink()
    after = data_schema("validate", str(config))

    assert (before["schema_check"], after["schema_check"]) == ("invalid", "valid")


def test_validate_when_the_extension_with_a_copy_is_gone_then_uses_the_download(
    home: Path, config: Path
) -> None:
    copy = save(home / EXTENSION / "bundled.json", {"$id": URL, "type": "array"})
    before = data_schema("validate", str(config))
    copy.unlink()
    after = data_schema("validate", str(config))

    assert (before["schema_check"], after["schema_check"]) == ("invalid", "valid")


def test_validate_when_another_server_has_a_copy_then_it_does_not_count(
    home: Path, config: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    copy = save(home / "other" / "copy.json", {"$id": URL, "type": "array"})
    monkeypatch.setenv("MCP_SCHEMA_CACHE_DIRS", str(copy.parent))
    other_server = data_schema("validate", str(config))
    monkeypatch.delenv("MCP_SCHEMA_CACHE_DIRS")
    this_server = data_schema("validate", str(config))

    assert other_server["schema_file"] == str(copy)
    assert (other_server["schema_check"], this_server["schema_check"]) == (
        "invalid",
        "valid",
    )


def test_schema_when_a_scan_found_the_cache_of_the_server_then_old_copies_expire(
    home: Path,
) -> None:
    manager = SchemaManager()
    old = save(download_path(manager.cache_dir, URL), {**LOCAL, "$id": URL})
    os.utime(old, (0, 0))
    manager.scan_for_schema_dirs([home])

    assert schema_for(home, URL) == DOWNLOADED


@pytest.mark.parametrize("added_with", ["add_dir", "environment"])
@pytest.mark.parametrize(
    "schema",
    [
        LOCAL,
        {**LOCAL, "$id": "config.schema.json"},
        {**LOCAL, "$id": "urn:acme:config"},
    ],
    ids=["no-id", "relative-id", "urn-id"],
)
def test_schema_when_only_its_name_is_given_then_finds_it_in_an_added_folder(
    home: Path, monkeypatch: pytest.MonkeyPatch, added_with: str, schema: Any
) -> None:
    folder = save(home / "schemas" / "config.schema.json", schema).parent
    if added_with == "add_dir":
        SchemaManager().add_custom_dir(folder)
    else:
        monkeypatch.setenv("MCP_SCHEMA_CACHE_DIRS", str(folder))

    assert schema_for(home, "config.schema.json") == schema


@pytest.mark.parametrize(
    ("path", "used"),
    [
        ("config.schema.json", True),
        ("config.schema.json#", True),
        ("config.schema", True),
        ("./config.schema.json", False),
        ("../missing/config.schema.json", False),
        ("C:\\schemas/config.schema.json", False),
    ],
)
def test_schema_when_a_missing_file_is_named_then_only_a_bare_name_finds_another(
    home: Path, monkeypatch: pytest.MonkeyPatch, path: str, used: bool
) -> None:
    schema = {**LOCAL, "$id": URL}
    folder = save(home / "schemas" / "config.schema.json", schema).parent
    monkeypatch.setenv("MCP_SCHEMA_CACHE_DIRS", str(folder))

    assert schema_for(home, path) == (schema if used else None)


def test_schema_when_an_older_version_saved_a_copy_for_a_missing_path_then_not_used(
    home: Path,
) -> None:
    path = "../missing/config.schema.json"
    save(SchemaManager().cache_dir / cache_name(path), LOCAL)

    assert schema_for(home, path) is None


@pytest.mark.parametrize(
    ("name", "text"),
    [
        ("a.json", '{{"$schema": "{}"}}'),
        ("a.yaml", "# yaml-language-server: $schema={}\na: 1\n"),
        ("a.toml", "#:schema {}\na = 1\n"),
    ],
)
@pytest.mark.parametrize(
    "path", ["./my%20tool.json", "my%20tool.json#", "../my%20app/my%20tool.json"]
)
def test_schema_when_file_names_a_path_then_starts_in_the_folder_of_the_file(
    home: Path, monkeypatch: pytest.MonkeyPatch, name: str, text: str, path: str
) -> None:
    """A schema of another project that has the same name is not used."""
    other = save(home / "schemas" / "my tool.json", {"title": "Other"})
    monkeypatch.setenv("MCP_SCHEMA_CACHE_DIRS", str(other.parent))
    save(home / "my app" / "my tool.json", LOCAL)
    config = save(home / "my app" / name, text.format(path))

    assert get_schema(config, SchemaManager()).schema_ == LOCAL


def link(path: Path, target: Path) -> None:
    try:
        path.symlink_to(target)
    except OSError:
        pytest.skip("This account cannot create links")


@pytest.mark.e2e
def test_schema_when_path_leaves_a_linked_folder_then_stays_in_the_project(
    home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    other = save(home / "package" / "tool.json", {"title": "Other"})
    monkeypatch.setenv("MCP_SCHEMA_CACHE_DIRS", str(other.parent))
    (home / "package" / "schemas").mkdir()
    save(home / "project" / "tool.json", LOCAL)
    link(home / "project" / "link", home / "package" / "schemas")

    assert schema_for(home, "link/../tool.json") == LOCAL


@pytest.mark.e2e
def test_schema_when_the_file_is_a_link_then_starts_in_the_folder_of_the_real_file(
    home: Path,
) -> None:
    save(home / "dotfiles" / "tool.json", LOCAL)
    save(home / "tool.json", {"title": "Other"})
    real = save(home / "dotfiles" / "a.json", {"$schema": "./tool.json"})
    link(home / "a.json", real)

    assert get_schema(home / "a.json", SchemaManager()).schema_ == LOCAL


@pytest.mark.parametrize("reference", ["./my tool.json", "./my%20tool.json"])
def test_schema_when_a_file_has_the_escaped_name_then_uses_the_one_that_is_named(
    home: Path, reference: str
) -> None:
    save(home / "project" / "my%20tool.json", {"title": "Other"})
    save(home / "project" / "my tool.json", LOCAL)

    assert schema_for(home, reference) == LOCAL


@pytest.mark.parametrize("reference", ["./a%b.json#", "a" * 5000, "\0", "#", "."])
def test_schema_when_reference_is_odd_then_does_not_crash(
    home: Path, reference: str
) -> None:
    save(home / "project" / "a%b.json", LOCAL)

    assert schema_for(home, reference) == (LOCAL if "%" in reference else None)


def test_schema_when_a_path_is_associated_then_uses_the_file(home: Path) -> None:
    schema = save(home / "schemas" / "tool.json", LOCAL)
    config = save(home / "project" / "a.json", {})
    manager = SchemaManager()
    manager.add_file_association(config, str(schema))

    assert get_schema(config, manager).schema_ == LOCAL


@pytest.mark.parametrize("place", ["./tool.json", "file", "https://a.example/t.json"])
def test_schema_when_only_a_part_is_named_then_the_whole_is_not_used(
    home: Path, place: str
) -> None:
    schema = save(home / "tool.json", LOCAL)
    url = schema.as_uri() if place == "file" else place
    config = save(home / "a.json", {"$schema": f"{url}#/$defs/port"})
    manager = SchemaManager()
    [found] = manager.find_schemas(config).schemas

    with pytest.raises(UnusableSchemaError, match="names a part of a schema"):
        manager.get_schema_path(found)
    assert get_schema(config, manager).schema_ is None


def test_schema_when_a_part_is_named_of_one_in_an_added_folder_then_it_is_not_used(
    home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    shared = save(home / "shared" / "tool.json", LOCAL)
    monkeypatch.setenv("MCP_SCHEMA_CACHE_DIRS", str(shared.parent))

    assert schema_for(home, "tool.json") == LOCAL
    assert schema_for(home, "tool.json#/$defs/port") is None


@pytest.mark.parametrize("end", ["", "#"])
def test_schema_when_a_file_url_has_a_plain_hash_in_the_name_then_uses_the_file(
    home: Path, end: str
) -> None:
    schema = save(home / "c#.json", LOCAL)
    config = save(home / "a.json", {"$schema": f"file://{schema}{end}"})
    manager = SchemaManager()
    [found] = manager.find_schemas(config).schemas

    assert manager.get_schema_path(found) == schema


WSL_PATH = r"\\wsl$\Ubuntu\my shop\.schemas\catalog.json"


@pytest.mark.e2e
def test_path_when_a_file_url_has_the_host_of_a_windows_share_then_the_host_stays(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    if os.name != "nt":
        # As Windows does it
        monkeypatch.setattr(
            loading, "url2pathname", lambda url: unquote(url).replace("/", "\\")
        )

    path = loading.local_path("file://wsl%24/Ubuntu/my%20shop/.schemas/catalog.json")

    assert str(path) == WSL_PATH


def test_schema_when_there_is_no_file_at_the_path_then_says_so(home: Path) -> None:
    config = save(home / "a.json", {"$schema": "./tool.json"})

    manager = SchemaManager()
    [schema] = manager.find_schemas(config).schemas

    with pytest.raises(UnusableSchemaError, match="there is no such file"):
        manager.get_schema_path(schema)


@pytest.mark.parametrize(
    ("url", "name", "content"),
    [
        (
            URL,
            "config.schema.json",
            {"$id": "https://other.example/config.schema.json"},
        ),
        (URL, "config.schema.json", {"id": "https://other.example/config.schema.json"}),
        (URL, "other-name", {"$id": "https://other.example/config.schema.json"}),
        (
            "https://acme.example/config",
            "other-name",
            {"$id": "https://acme.example/config.json"},
        ),
        (URL, "config.schema.json", ["not a schema"]),
        (URL, "config.schema.json", "{ not JSON"),
        # Such as a data file, or the schema of another product
        (URL, "config.schema.json", LOCAL),
        (URL, "config.schema.json", {**LOCAL, "$id": "urn:acme:config"}),
    ],
    ids=[
        "other-id",
        "other-draft-4-id",
        "other-id-elsewhere",
        "id-with-suffix",
        "list",
        "broken",
        "no-id",
        "urn-id",
    ],
)
def test_schema_when_user_folder_has_another_schema_then_is_not_replaced(
    home: Path, monkeypatch: pytest.MonkeyPatch, url: str, name: str, content: Any
) -> None:
    folder = save(home / "schemas" / name, content).parent
    monkeypatch.setenv("MCP_SCHEMA_CACHE_DIRS", str(folder))

    assert schema_for(home, url) == DOWNLOADED


@pytest.mark.parametrize(
    ("url", "schema"),
    [
        (URL, {"$id": URL}),
        (URL, {"id": URL}),
        (URL, {"id": f"{URL}#"}),
        (f"{URL}#", {"$id": URL}),
        (URL, {"$id": URL.replace("https:", "http:")}),
        ("urn:acme:config", {"$id": "urn:acme:config"}),
        (
            "https://www.schemastore.org/github-workflow.json",
            {"$id": "https://json.schemastore.org/github-workflow.json"},
        ),
        (
            "https://www.schemastore.org/codecov.json",
            {"$id": "https://json.schemastore.org/codecov"},
        ),
    ],
    ids=[
        "id",
        "draft-4-id",
        "empty-fragment-in-id",
        "empty-fragment-in-url",
        "http",
        "urn",
        "store-host",
        "store-host-without-suffix",
    ],
)
def test_schema_when_extension_has_it_by_id_then_uses_it(
    home: Path, url: str, schema: Any
) -> None:
    save(home / EXTENSION / "bundled.json", schema)

    assert schema_for(home, url) == schema


def test_schema_when_scan_finds_it_by_id_then_uses_it(home: Path) -> None:
    schema = {"$id": URL}
    save(home / "other" / "any-name.schema.json", schema)
    SchemaManager().scan_for_schema_dirs([home / "other"])

    assert schema_for(home, URL) == schema


@pytest.mark.parametrize(
    "name",
    [
        "7a2b103283d86c710bcff32302bc1364",
        "4d9d7d88ec372ca34375ff61d138464685c00c5d83a1aa28ce0b546df93c276f.schema.json",
    ],
    ids=["vscode-yaml", "vscode"],
)
def test_schema_when_editor_cached_it_then_finds_it_by_url_hash(
    home: Path, name: str
) -> None:
    """Editors name a cached schema after its URL, so it needs no matching $id."""
    schema = {"$id": "https://moved.example/v2.json"}
    cache = save(home / "cache" / name, schema).parent
    SchemaManager().add_custom_dir(cache)

    assert schema_for(home, URL) == schema


def test_schema_when_user_folder_and_extension_differ_then_url_beats_name(
    home: Path,
) -> None:
    exact = {"$id": URL}
    SchemaManager().add_custom_dir(
        save(home / "schemas" / "config.schema.json", LOCAL).parent
    )
    save(home / EXTENSION / "bundled.json", exact)

    assert schema_for(home, URL) == exact


@pytest.mark.parametrize("denied", ["list", "stat"])
def test_schema_when_user_folder_is_unreadable_then_downloads_it(
    home: Path, monkeypatch: pytest.MonkeyPatch, denied: str
) -> None:
    """The folder holds the schema, so a fake that is not called fails the test."""
    folder = save(home / "schemas" / "other.json", {"$id": URL}).parent
    monkeypatch.setenv("MCP_SCHEMA_CACHE_DIRS", str(folder))
    # Path.is_file() calls os.stat on every Python, but not always Path.stat
    owner, name = (Path, "iterdir") if denied == "list" else (os, "stat")
    allowed = getattr(owner, name)

    def refuse_in_folder(path: str | Path, **options: Any) -> Any:
        entry = Path(path, "any") if denied == "list" else Path(path)
        if folder in entry.parents:
            raise PermissionError
        return allowed(path, **options)

    monkeypatch.setattr(owner, name, refuse_in_folder)

    assert schema_for(home, URL) == DOWNLOADED


def test_schema_when_one_file_is_unreadable_then_uses_the_others(
    home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    schema = {"$id": URL}
    folder = save(home / "schemas" / "readable.json", schema).parent
    locked = save(folder / "locked.json", {})
    monkeypatch.setenv("MCP_SCHEMA_CACHE_DIRS", str(folder))
    allowed = os.stat

    def refuse_locked(path: Any, **options: Any) -> os.stat_result:
        if path in (locked, str(locked)):
            raise PermissionError
        return allowed(path, **options)

    monkeypatch.setattr(os, "stat", refuse_locked)

    assert schema_for(home, URL) == schema


def test_schema_when_versions_share_an_id_then_uses_the_one_named_like_the_url(
    home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    current = {"$id": URL, "title": "current"}
    folder = save(home / "schemas" / "config.schema.json", current).parent
    save(folder / "config.old.schema.json", {"$id": URL, "title": "old"})
    monkeypatch.setenv("MCP_SCHEMA_CACHE_DIRS", str(folder))
    listed = Path.iterdir
    # Folders list their files in any order, so put the old version first
    monkeypatch.setattr(
        Path, "iterdir", lambda path: iter(sorted(listed(path), key=lambda p: p.name))
    )

    assert schema_for(home, URL) == current


def test_schema_when_relative_id_equals_a_path_then_it_is_no_match(home: Path) -> None:
    save(home / EXTENSION / "bundled.json", {"$id": "config.schema.json"})

    assert schema_for(home, "config.schema.json") is None


def test_schema_when_local_copy_accepts_everything_then_uses_it(
    home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    folder = save(home / "schemas" / "config.schema.json", {}).parent
    monkeypatch.setenv("MCP_SCHEMA_CACHE_DIRS", str(folder))

    assert schema_for(home, "config.schema.json") == {}


@pytest.mark.parametrize(
    ("name", "found"), [("tool.jsonc", LOCAL), ("schema.json", None)]
)
def test_schema_when_a_bare_name_is_given_then_only_schema_json_finds_none(
    home: Path, monkeypatch: pytest.MonkeyPatch, name: str, found: Any
) -> None:
    folder = save(home / "schemas" / name, LOCAL).parent
    monkeypatch.setenv("MCP_SCHEMA_CACHE_DIRS", str(folder))

    assert schema_for(home, name) == found


def test_schema_when_reference_holds_a_nul_character_then_finds_none(
    home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("MCP_SCHEMA_CACHE_DIRS", str(home))

    assert schema_for(home, "a\0.json") is None


COMMENTED = '{\n  // The kind of data\n  "$id": "%s",\n  "title": "commented",\n}'


def test_schema_when_a_file_in_an_added_folder_has_comments_then_is_used(
    home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    folder = save(home / "schemas" / "tool.schema.json", COMMENTED % URL).parent
    monkeypatch.setenv("MCP_SCHEMA_CACHE_DIRS", str(folder))

    assert schema_for(home, URL) == {"$id": URL, "title": "commented"}


def test_schema_when_the_download_has_comments_then_is_used(
    home: Path, mocker: MockerFixture
) -> None:
    mocker.patch(
        "httpx.HTTPTransport.handle_request",
        side_effect=lambda _: httpx.Response(200, text=COMMENTED % URL),
    )

    assert schema_for(home, URL) == {"$id": URL, "title": "commented"}
