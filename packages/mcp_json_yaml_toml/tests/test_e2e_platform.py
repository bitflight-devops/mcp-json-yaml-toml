from __future__ import annotations

import hashlib
import json
import os
import platform
import re
import shutil
import subprocess
import threading
from concurrent.futures import ThreadPoolExecutor
from typing import TYPE_CHECKING, Any

import pytest

from mcp_json_yaml_toml.backends.binary_manager import get_yq_binary_path
from mcp_json_yaml_toml.backends.shared_download import fetch_and_install
from mcp_json_yaml_toml.tests.mcp_protocol_client import server_command

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path

    from mcp_json_yaml_toml.tests.mcp_protocol_client import MCPClient

pytestmark = pytest.mark.e2e

PORT_MUST_BE_TEXT = json.dumps({"properties": {"port": {"type": "string"}}})
HOME = "USERPROFILE" if os.name == "nt" else "HOME"


@pytest.fixture
def unusable(tmp_path: Path) -> Path:
    """Name a folder that no user can create, not even root: a file is in its way."""
    (tmp_path / "file").touch()
    return tmp_path / "file" / "folder"


def run_without_input(**env: str) -> subprocess.CompletedProcess[str]:
    """Run a server that ends at once, because no client is there."""
    variables = os.environ | {"UV_NO_CACHE": "1"} | env
    # A server that inherits this keeps no log
    variables.pop("PYTEST_CURRENT_TEST")
    return subprocess.run(
        server_command(),
        env=variables,
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        check=False,
    )


def failed_start(**env: str) -> str:
    """Start a server that should fail, and return the message without a traceback."""
    server = run_without_input(**env)
    assert server.returncode == 1
    assert "Traceback" not in server.stderr
    return server.stderr.splitlines()[-1]


def test_start_when_the_home_is_unusable_then_one_message_says_what_to_set(
    unusable: Path,
) -> None:
    message = failed_start(**{HOME: str(unusable), "MCP_JYT_LOG_FILE": ""})

    assert str(unusable) in message
    assert f"{HOME} set to a folder" in message
    assert "MCP_JYT_LOG_FILE set to a file" in message


@pytest.mark.parametrize("log_file", ["file/server.jsonl", "a-folder"])
def test_start_when_the_named_log_file_is_unusable_then_the_home_is_not_blamed(
    home: Path, tmp_path: Path, log_file: str
) -> None:
    (tmp_path / "file").touch()
    (tmp_path / "a-folder").mkdir()
    path = str(tmp_path / log_file)

    message = failed_start(**{HOME: str(home), "MCP_JYT_LOG_FILE": path})

    assert path in message
    assert "MCP_JYT_LOG_FILE set to a file" in message
    assert HOME not in message


def test_start_when_the_log_level_is_unknown_then_one_message_lists_the_levels(
    home: Path,
) -> None:
    message = failed_start(**{HOME: str(home), "MCP_JYT_LOG_LEVEL": "nonsense"})

    assert "MCP_JYT_LOG_LEVEL is 'nonsense'" in message
    assert "TRACE, DEBUG, INFO, SUCCESS, WARNING, ERROR, CRITICAL" in message


def test_start_when_the_log_file_starts_with_a_tilde_then_the_home_holds_it(
    home: Path,
) -> None:
    run_without_input(**{HOME: str(home), "MCP_JYT_LOG_FILE": "~/logs/server.jsonl"})

    assert (home / "logs" / "server.jsonl").is_file()


def test_start_when_the_home_after_a_tilde_is_unknown_then_one_message_names_the_setting(
    home: Path,
) -> None:
    path = "~no-such-user/server.jsonl"

    message = failed_start(**{HOME: str(home), "MCP_JYT_LOG_FILE": path})

    assert f"MCP_JYT_LOG_FILE is '{path}'" in message


def test_save_when_the_home_is_unusable_then_says_what_to_set_and_checks_go_on(
    unusable: Path, tmp_path: Path, start_server: Callable[..., MCPClient]
) -> None:
    schema = tmp_path / "port.schema.json"
    schema.write_text(PORT_MUST_BE_TEXT, encoding="utf-8")
    config = tmp_path / "app.json"
    config.write_text('{"port": 80}', encoding="utf-8")
    named = {"file_path": str(config), "schema_url": schema.as_uri()}
    server = start_server(**{HOME: str(unusable), "UV_NO_CACHE": "1"})

    with pytest.raises(RuntimeError) as error:
        server.call_tool("data_schema", {"action": "associate", **named})
    checked = server.call_tool("data_schema", {"action": "validate", **named})

    assert str(unusable) in str(error.value)
    assert f"{HOME} set to a folder" in str(error.value)
    assert checked["schema_check"] == "invalid"


def test_first_query_when_two_servers_have_no_yq_then_home_holds_one(
    home: Path, start_server: Callable[..., MCPClient]
) -> None:
    (home / "app.yaml").write_text("port: 80\n", encoding="utf-8")
    path_without_yq = os.pathsep.join(
        directory
        for directory in os.environ["PATH"].split(os.pathsep)
        if not shutil.which("yq", path=directory)
    )
    servers = [
        start_server(
            PATH=path_without_yq,
            YQ_BINARY_PATH="",
            YQ_VERSION="",
            # A checkout asks git for its version, but git may share a directory with yq
            SETUPTOOLS_SCM_PRETEND_VERSION="0",
        )
        for _ in range(2)
    ]

    def query(server: MCPClient) -> str:
        result = server.call_tool(
            "data_query", {"file_path": str(home / "app.yaml"), "expression": ".port"}
        )
        return result["result"].strip()

    with ThreadPoolExecutor() as pool:
        assert list(pool.map(query, servers)) == ["80", "80"]

    # Windows cannot delete the lock file while the other server has it open
    ignored = ".lock" if os.name == "nt" else None
    installed = [
        file.name
        for file in (home / ".local" / "bin").iterdir()
        if file.suffix != ignored
    ]
    extension = r"\.exe" if os.name == "nt" else ""
    assert len(installed) == 1
    assert re.fullmatch(
        rf"yq-{platform.system().lower()}-\w+-v[\d.]+{extension}", installed[0]
    )


def test_install_when_yq_is_running_then_leaves_one_working_copy(
    tmp_path: Path,
) -> None:
    """Windows refuses to replace a program while it runs."""
    content = get_yq_binary_path().read_bytes()
    yq = tmp_path / get_yq_binary_path().name
    yq.write_bytes(content)
    yq.chmod(0o755)
    part = tmp_path / "yq.part"
    part.write_bytes(content)

    with subprocess.Popen(
        [str(yq), ".port"], stdin=subprocess.PIPE, stdout=subprocess.PIPE
    ) as running:
        fetch_and_install(
            "https://unused.example/yq",
            part,
            yq,
            hashlib.sha256(content).hexdigest(),
            {},
        )
        output, _ = running.communicate(b"port: 80")

    assert output.strip() == b"80"
    assert yq.read_bytes() == content
    assert list(tmp_path.iterdir()) == [yq]


def test_validate_when_editor_extension_has_schema_then_applies_it(
    home: Path, start_server: Callable[..., MCPClient]
) -> None:
    extension = home / ".vscode" / "extensions" / "acme.widget-1.0.0"
    extension.mkdir(parents=True)
    (extension / "package.json").write_text(
        json.dumps({
            "contributes": {
                "jsonValidation": [
                    {"fileMatch": "widget.json", "url": "./widget.schema.json"}
                ]
            }
        }),
        encoding="utf-8",
    )
    (extension / "widget.schema.json").write_text(PORT_MUST_BE_TEXT, encoding="utf-8")
    widget = home / "widget.json"
    widget.write_text('{"port": 80}', encoding="utf-8")

    result = start_server().call_tool(
        "data_schema", {"action": "validate", "file_path": str(widget)}
    )

    assert result["schema_check"] == "invalid"
    assert "$.port" in result["schema_message"]


def test_validate_when_schema_is_in_second_cache_dir_then_applies_it(
    home: Path, start_server: Callable[..., MCPClient]
) -> None:
    cache_dirs = [home / "first", home / "second"]
    for directory in cache_dirs:
        directory.mkdir()
    (cache_dirs[1] / "widget.schema.json").write_text(
        PORT_MUST_BE_TEXT, encoding="utf-8"
    )
    widget = home / "widget.json"
    widget.write_text('{"$schema": "widget.schema.json", "port": 80}', encoding="utf-8")

    result = start_server(
        MCP_SCHEMA_CACHE_DIRS=os.pathsep.join(map(str, cache_dirs))
    ).call_tool("data_schema", {"action": "validate", "file_path": str(widget)})

    assert result["schema_check"] == "invalid"
    assert "$.port" in result["schema_message"]


@pytest.mark.parametrize(
    "city", ["Zürich ✓", pytest.param("ü" * 100_000, id="longer-than-a-command-line")]
)
def test_query_when_expression_is_hard_to_pass_to_yq_then_finds_the_value(
    mcp_client_module: MCPClient, tmp_path: Path, city: str
) -> None:
    config = tmp_path / "app.json"
    config.write_text(
        json.dumps({"a": city, "b": "x"}, ensure_ascii=False), encoding="utf-8"
    )

    result = mcp_client_module.call_tool(
        "data_query",
        {
            "file_path": str(config),
            "expression": f'to_entries | map(select(.value == "{city}") | .key)',
        },
    )

    assert result["result"] == ["a"]


def test_query_when_path_starts_with_tilde_then_reads_from_home(
    home: Path, start_server: Callable[..., MCPClient]
) -> None:
    (home / "app.yaml").write_text("port: 80\n", encoding="utf-8")

    result = start_server().call_tool(
        "data_query", {"file_path": "~/app.yaml", "expression": ".port"}
    )

    assert result["result"].strip() == "80"


@pytest.mark.parametrize(
    "uri", ["file:////server.invalid/share/catalog.json", "file:////[server/a.json"]
)
def test_validate_when_a_catalog_url_names_an_unknown_server_then_still_answers(
    home: Path, start_server: Callable[..., MCPClient], uri: str
) -> None:
    config = home / "app.yaml"
    config.write_text("port: 80\n", encoding="utf-8")
    server = start_server()

    added = server.call_tool(
        "data_schema", {"action": "add_catalog", "name": "mine", "uri": uri}
    )
    result = server.call_tool(
        "data_schema", {"action": "validate", "file_path": str(config)}
    )

    assert "could not be loaded" in added["message"]
    assert result["parses"] is True
    assert result["schema_check"] == "not checked"


def test_validate_when_a_file_names_its_schema_then_only_a_whole_one_is_used(
    home: Path, start_server: Callable[..., MCPClient]
) -> None:
    schema = home / "schemas" / "my c#.json"
    schema.parent.mkdir()
    schema.write_text(PORT_MUST_BE_TEXT, encoding="utf-8")
    config = home / "app.json"
    server = start_server()

    def errors(reference: str) -> str:
        config.write_text(json.dumps({"$schema": reference, "port": 80}), "utf-8")
        result = server.call_tool(
            "data_schema", {"action": "validate", "file_path": str(config)}
        )
        return result["schema_message"]

    for whole in ("./schemas/my%20c%23.json", schema.as_uri(), f"file://{schema}"):
        assert "80 is not of type 'string'" in errors(whole)
    for whole in ("./schemas/my%20c%23.json", schema.as_uri()):
        assert "names a part of a schema" in errors(f"{whole}#/$defs/port")


def test_validate_when_a_project_has_a_catalog_then_its_copy_uses_it_and_others_do_not(
    home: Path, start_server: Callable[..., MCPClient]
) -> None:
    entry = {
        "name": "app",
        "url": "../schemas/app.json",
        "fileMatch": ["config/*.yaml"],
    }
    files = {
        ".schemas/catalog.json": json.dumps({"schemas": [entry]}),
        "schemas/app.json": PORT_MUST_BE_TEXT,
        "config/app.yaml": "port: 80\n",
    }
    for name, content in files.items():
        file = home / "first" / name
        file.parent.mkdir(parents=True)
        file.write_text(content, encoding="utf-8")
    shutil.move(home / "first", home / "clone")
    other = home / "other" / "config" / "app.yaml"
    other.parent.mkdir(parents=True)
    other.write_text("port: 80\n", encoding="utf-8")
    server = start_server()

    def check(path: Path) -> str:
        arguments = {"action": "validate", "file_path": str(path)}
        return server.call_tool("data_schema", arguments)["schema_check"]

    assert check(home / "clone" / "config" / "app.yaml") == "invalid"
    assert check(other) == "not checked"


def test_validate_when_an_added_catalog_names_a_full_path_then_only_it_matches(
    home: Path, start_server: Callable[..., MCPClient]
) -> None:
    """A path on Windows starts with a drive, and its folders end in a backslash."""
    schema = home / "port.schema.json"
    schema.write_text(PORT_MUST_BE_TEXT, encoding="utf-8")
    config = home / "deploy" / "app.json"
    copy = home / "copy" / "deploy" / "app.json"
    for file in (config, copy):
        file.parent.mkdir(parents=True)
        file.write_text('{"port": 80}', encoding="utf-8")
    entry = {
        "name": "app",
        "url": schema.as_uri(),
        "fileMatch": [str(home / "deploy" / "*.json")],
    }
    catalog = home / "catalog.json"
    catalog.write_text(json.dumps({"schemas": [entry]}), encoding="utf-8")
    server = start_server()
    server.call_tool(
        "data_schema", {"action": "add_catalog", "name": "app", "uri": str(catalog)}
    )

    def check(path: Path) -> str:
        arguments = {"action": "validate", "file_path": str(path)}
        return server.call_tool("data_schema", arguments)["schema_check"]

    assert check(config) == "invalid"
    assert check(copy) == "not checked"


def test_hook_when_the_schema_of_a_folder_was_moved_then_says_so_until_it_is_back(
    home: Path, start_server: Callable[..., MCPClient]
) -> None:
    entry = {
        "name": "Recipe",
        "url": "../schemas/recipe.json",
        "fileMatch": ["recipes/*.yaml"],
    }
    schema = home / "schemas" / "recipe.json"
    recipe = home / "recipes" / "soup.yaml"
    project_catalog = home / ".schemas" / "catalog.json"
    for file in (schema, recipe, project_catalog):
        file.parent.mkdir()
    project_catalog.write_text(json.dumps({"schemas": [entry]}), encoding="utf-8")
    recipe.write_text("port: 80\n", encoding="utf-8")
    server = start_server("--hook")

    def check() -> str:
        arguments = {"cwd": str(home), "file_path": str(recipe)}
        answer = server.call_tool("check_changed_files", arguments)
        return answer["hookSpecificOutput"]["additionalContext"]

    missing = check()
    assert f"{recipe} was not checked" in missing
    assert "../schemas/recipe.json" in missing

    schema.write_text(PORT_MUST_BE_TEXT, encoding="utf-8")
    assert "80 is not of type 'string'" in check()


def test_hook_when_an_edit_breaks_a_committed_file_then_says_so_but_spares_templates(
    home: Path, start_server: Callable[..., MCPClient]
) -> None:
    folder = home / "templates" / "shop"
    config = folder / "app.yaml"
    template = folder / "chart" / "templates" / "web.yaml"
    template.parent.mkdir(parents=True)
    for file in (config, template):
        file.write_bytes(b"web:\r\n  port: 80\r\n")
    for args in (
        ["init", "-q"],
        ["add", "-A"],
        ["-c", "user.name=t", "-c", "user.email=t@example.org", "commit", "-qm", "x"],
    ):
        subprocess.run(
            ["git", *args],
            cwd=folder,
            env={**os.environ, "GIT_COMMITTER_DATE": "2026-01-01T00:00:00Z"},
            check=True,
        )
    server = start_server("--hook")

    def check(file: Path, content: bytes) -> str:
        file.write_bytes(content)
        arguments = {"cwd": str(folder), "file_path": str(file)}
        answer = server.call_tool("check_changed_files", arguments)
        return answer.get("hookSpecificOutput", {}).get("additionalContext", "")

    broken = check(config, b"web:\r\n  port: 80\r\n   host: a\r\n")
    assert broken.startswith(f"{config} cannot be parsed as YAML: ")
    assert "L3.C" in broken
    assert "is empty," in check(config, b"")
    marked = b"web:\r\n{{ if .Values.x }}\r\n  port: 80\r\n{{ end }}\r\n"
    assert not check(template, marked)
    assert "cannot be parsed as YAML: " in check(config, marked)


def test_hook_when_an_edit_goes_through_a_link_then_goes_by_the_file_behind_it(
    home: Path, start_server: Callable[..., MCPClient]
) -> None:
    folder = home / "shop"
    config = folder / "app.json"
    config.parent.mkdir()
    config.write_text('{"port": 80}\n', encoding="utf-8")
    for args in (
        ["init", "-q"],
        ["add", "-A"],
        ["-c", "user.name=t", "-c", "user.email=t@example.org", "commit", "-qm", "x"],
    ):
        subprocess.run(
            ["git", *args],
            cwd=folder,
            env={**os.environ, "GIT_COMMITTER_DATE": "2026-01-01T00:00:00Z"},
            check=True,
        )
    link = home / "link.json"
    link.symlink_to(config)
    server = start_server("--hook")

    def check(file: Path, content: str) -> str:
        file.write_text(content, encoding="utf-8")
        arguments = {"cwd": str(home), "file_path": str(file)}
        answer = server.call_tool("check_changed_files", arguments)
        return answer.get("hookSpecificOutput", {}).get("additionalContext", "")

    commented = '{\n  // why\n  "port": 80\n}\n'
    assert "add `/app.json linguist-language=" in check(link, commented)
    assert not check(config, commented)
    assert "is empty, and the last commit had content" in check(link, "")

    recipe = folder / "my recipes" / "meta.json"
    recipe.parent.mkdir()
    link = home / "meta.json"
    link.symlink_to(recipe)
    [line] = re.findall(r"The line `(.+)` in `\.gitattributes`", check(link, "{"))
    (folder / ".gitattributes").write_text(f"{line}\n", encoding="utf-8")
    assert not check(link, "[")
    assert not check(recipe, "{")


def test_hook_when_a_fix_fails_then_reminds_but_not_when_the_file_is_only_read(
    home: Path, start_server: Callable[..., MCPClient]
) -> None:
    (home / "schema.json").write_text(PORT_MUST_BE_TEXT, encoding="utf-8")
    config = home / "app.yaml"
    head = "# yaml-language-server: $schema=schema.json\nport: 80\n"
    server = start_server("--hook")

    def check(command: str) -> str:
        arguments = {"cwd": str(home), "command": command}
        answer = server.call_tool("check_changed_files", arguments)
        return answer.get("hookSpecificOutput", {}).get("additionalContext", "")

    config.write_text(head, encoding="utf-8")
    assert check("cp old.yaml app.yaml").startswith(f"{config} breaks its schema (")
    assert not check("cat app.yaml")
    config.write_text(f"{head}ports: '80'\n", encoding="utf-8")
    left = "$.port: 80 is not of type 'string'."
    assert check("cp new.yaml app.yaml").endswith(f" still breaks its schema: {left}")


def test_saves_when_two_servers_run_then_each_keeps_what_the_other_saved(
    home: Path, start_server: Callable[..., MCPClient]
) -> None:
    schema = home / "port.schema.json"
    schema.write_text(PORT_MUST_BE_TEXT, encoding="utf-8")
    files = [home / f"{number}.json" for number in range(16)]
    for file in files:
        file.write_text('{"port": 80}', encoding="utf-8")
    first, second = start_server(), start_server()

    def call(server: MCPClient, action: str, file: Path) -> dict[str, Any]:
        named = {"schema_url": schema.as_uri()} if action == "associate" else {}
        arguments = {"action": action, "file_path": str(file), **named}
        return server.call_tool("data_schema", arguments)

    for server in (first, second):
        assert call(server, "validate", files[0])["schema_check"] == "not checked"
    call(second, "associate", files[0])

    def save_half(server: MCPClient, half: list[Path]) -> None:
        for file in half:
            call(server, "associate", file)

    with ThreadPoolExecutor() as pool:
        # A removal by one server while the other one saves
        saving = pool.submit(save_half, second, files[1:8])
        assert call(first, "disassociate", files[0])["removed"]
        save_half(first, files[8:])
        saving.result()

    for server in (first, second):
        results = [call(server, "validate", file)["schema_check"] for file in files]
        assert results == ["not checked"] + ["invalid"] * 15


def test_save_when_another_program_reads_the_settings_then_waits_for_it(
    home: Path, start_server: Callable[..., MCPClient]
) -> None:
    """Windows refuses to replace a file while a program has it open."""
    schema = home / "port.schema.json"
    schema.write_text(PORT_MUST_BE_TEXT, encoding="utf-8")
    file = home / "app.json"
    file.write_text('{"port": 80}', encoding="utf-8")
    server = start_server()
    folder = {"action": "add_dir", "path": str(home)}
    server.call_tool("data_schema", folder)
    saved = home / ".cache" / "mcp-json-yaml-toml" / "schemas" / "schema_config.json"

    with saved.open("rb") as reader:
        closing = threading.Timer(1, reader.close)
        closing.start()
        server.call_tool(
            "data_schema",
            {
                "action": "associate",
                "file_path": str(file),
                "schema_url": schema.as_uri(),
            },
        )
        closing.join()

    result = server.call_tool(
        "data_schema", {"action": "validate", "file_path": str(file)}
    )
    assert result["schema_check"] == "invalid"


def test_save_when_the_settings_are_a_link_then_the_file_behind_it_gets_them(
    home: Path, start_server: Callable[..., MCPClient]
) -> None:
    """A home that is kept in a repository links to its files."""
    shared = home / "shared.json"
    shared.write_text("{}", encoding="utf-8")
    shared.chmod(0o600)
    permissions = shared.stat().st_mode
    saved = home / ".cache" / "mcp-json-yaml-toml" / "schemas" / "schema_config.json"
    saved.parent.mkdir(parents=True, exist_ok=True)
    saved.symlink_to(shared)

    start_server().call_tool("data_schema", {"action": "add_dir", "path": str(home)})

    assert saved.is_symlink()
    assert json.loads(shared.read_text("utf-8")) != {}
    assert shared.stat().st_mode == permissions
