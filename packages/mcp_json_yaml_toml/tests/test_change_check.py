"""Tests for the check that the Claude Code hook runs after each edit."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
from pathlib import Path
from typing import Any

import pytest

from mcp_json_yaml_toml.schemas import SchemaManager
from mcp_json_yaml_toml.schemas.models import SchemaEntry
from mcp_json_yaml_toml.tests.mcp_protocol_client import MCPClient
from mcp_json_yaml_toml.tools.claude_code import check_changed_files

HOOKS = Path(__file__).parents[3] / "plugins/claude-code/hooks/hooks.json"
SCHEMA = {
    "type": "object",
    "properties": {
        "mode": {"enum": ["fast", "slow"]},
        "ports": {"items": {"type": "integer"}},
        "target": {"anyOf": [{"required": ["host"]}, {"required": ["path"]}]},
    },
}


@pytest.fixture
def schema_url(tmp_path: Path) -> str:
    schema = tmp_path / "app.schema.json"
    schema.write_text(json.dumps(SCHEMA), "utf-8")
    return schema.as_uri()


@pytest.fixture
def config(tmp_path: Path, schema_url: str) -> Path:
    config = tmp_path / "app.json"
    save(config, schema_url, mode="turbo")
    return config


def save(path: Path, schema_url: str, **values: Any) -> None:
    path.write_text(json.dumps({"$schema": schema_url, **values}), encoding="utf-8")


def git(folder: Path, *args: str) -> str:
    settings = ["-c", "user.name=t", "-c", "user.email=t@example.org"]
    return subprocess.run(
        ["git", *settings, *args],
        cwd=folder,
        check=True,
        capture_output=True,
        text=True,
    ).stdout.strip()


def commit(folder: Path) -> None:
    git(folder, "init", "-q")
    git(folder, "add", "-A", "-f")
    git(folder, "commit", "-qm", "x", "--no-gpg-sign")


def report(result: str) -> str:
    return json.loads(result)["hookSpecificOutput"]["additionalContext"]


def test_check_when_an_edit_tool_broke_the_schema_then_reports_the_allowed_values(
    config: Path,
) -> None:
    result = report(check_changed_files(str(config.parent), file_path=str(config)))

    assert "'turbo' is not one of ['fast', 'slow']" in result
    assert "wrong one" not in result


@pytest.mark.parametrize(
    "command",
    [
        "python3 -c \"open('app.json', 'w').write(x)\"",
        "sed -i s/fast/turbo/ ./app.json && echo done",
        "cat > app.json <<'EOF'\n{}\nEOF",
        "sed -i s/fast/turbo/ ~/app.json",
        "rm 'other file.txt'; sed -i s/fast/turbo/ \"$PWD/x.json\" 'app.json'",
    ],
)
def test_check_when_a_command_names_the_file_that_it_changed_then_reports_it(
    config: Path, command: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("HOME", str(config.parent))
    monkeypatch.setenv("USERPROFILE", str(config.parent))

    result = check_changed_files(str(config.parent), command=command, duration_ms="50")

    assert "turbo" in report(result)


@pytest.mark.parametrize("name", ["my app.json", "app.yaml", "app.yml", "app.toml"])
def test_check_when_the_file_has_another_name_or_format_then_reports_it(
    tmp_path: Path, schema_url: str, name: str
) -> None:
    separator = " = " if name.endswith("toml") else ": "
    lines = [f'"$schema"{separator}"{schema_url}"', f'"mode"{separator}"turbo"']
    text = "{" + ",".join(lines) + "}" if name.endswith("json") else "\n".join(lines)
    (tmp_path / name).write_text(text, "utf-8")

    result = check_changed_files(str(tmp_path), command=f"touch '{name}'")

    assert "turbo" in report(result)


@pytest.mark.parametrize(
    ("seconds_ago", "duration", "reported"),
    [(5, "10000", True), (60, "10000", False), (60, "", True), (600, "", False)],
)
def test_check_when_a_command_ends_then_checks_what_changed_since_it_began(
    config: Path, seconds_ago: int, duration: str, reported: bool
) -> None:
    changed = config.stat().st_mtime - seconds_ago
    os.utime(config, (changed, changed))

    result = check_changed_files(
        str(config.parent), command="make app.json", duration_ms=duration
    )

    assert ("turbo" in result) is reported


@pytest.mark.parametrize(
    "rest", ['"mode": "fast"}', '"mode": "turbo" // why\n}', "\xff"]
)
def test_check_when_the_file_is_fine_or_unreadable_then_says_nothing(
    config: Path, schema_url: str, rest: str
) -> None:
    config.write_bytes(f'{{"$schema": "{schema_url}", {rest}'.encode("latin-1"))

    assert check_changed_files(str(config.parent), file_path=str(config)) == "{}"


def test_check_when_the_schema_is_a_guess_then_says_so(
    tmp_path: Path, schema_url: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    entry = SchemaEntry(name="A", url=schema_url, fileMatch=["a.json"])
    monkeypatch.setattr(SchemaManager, "catalog_entries", lambda _: iter([entry]))
    (tmp_path / "a.json").write_text('{"mode": "turbo"}', "utf-8")

    result = check_changed_files(str(tmp_path), file_path=str(tmp_path / "a.json"))

    assert "can be the wrong one" in report(result)


def test_check_when_the_last_commit_had_errors_then_reports_only_new_ones(
    config: Path, schema_url: str
) -> None:
    old = {"mode": "turbo", "ports": [1, "a"], "target": {"x": 1}}
    save(config, schema_url, **old)
    commit(config.parent)

    save(config, schema_url, **{**old, "ports": [0, 1, "a"], "target": {"x": 2}})
    assert check_changed_files(str(config.parent), file_path=str(config)) == "{}"

    save(config, schema_url, **{**old, "ports": [1, "a", "b"]})
    result = report(check_changed_files(str(config.parent), file_path=str(config)))
    assert "'b' is not of type 'integer'" in result
    assert "'a'" not in result
    assert "turbo" not in result


def test_check_when_one_yaml_document_is_wrong_then_names_it_and_the_value(
    tmp_path: Path, schema_url: str
) -> None:
    path = tmp_path / "app.yaml"
    head = f"# yaml-language-server: $schema={schema_url}\n"
    path.write_text(f"{head}mode: fast\n---\nmode: turbo\n---\n", encoding="utf-8")

    result = report(check_changed_files(str(tmp_path), file_path=str(path)))

    assert "document 1: $.mode: 'turbo' is not one of" in result
    assert "document 2" not in result


def test_check_when_nothing_changed_since_the_report_then_does_not_repeat_it(
    config: Path, schema_url: str
) -> None:
    def check() -> str:
        return check_changed_files(str(config.parent), file_path=str(config))

    assert "turbo" in check()
    assert check() == "{}"
    save(config, schema_url, mode="fast")
    assert check() == "{}"
    save(config, schema_url, mode="turbo")
    assert "turbo" in check()


def test_check_when_a_repository_hides_another_with_a_program_then_does_not_run_it(
    tmp_path: Path, schema_url: str
) -> None:
    """Git runs the uploadpack setting to fetch a missing object."""
    source, hostile, ran = tmp_path / "source", tmp_path / "hostile", tmp_path / "ran"
    app = hostile / "app"
    for folder in (source, app):
        folder.mkdir(parents=True)
        save(folder / "app.json", schema_url, mode="turbo")
    commit(source)
    tree = git(source, "rev-parse", "HEAD^{tree}")
    for name in ("objects", "refs"):
        shutil.copytree(source / ".git" / name, app / name)
    shutil.copy(source / ".git" / "HEAD", app)
    (app / "objects" / tree[:2] / tree[2:]).unlink()
    (app / "config").write_text(
        "[core]\nrepositoryformatversion = 1\nbare = false\nworktree = .\n"
        '[extensions]\npartialClone = o\n[remote "o"]\nurl = .\npromisor = true\n'
        f'uploadpack = "echo > {ran.as_posix()}; git-upload-pack"\n',
        encoding="utf-8",
    )

    result = check_changed_files(str(app), file_path=str(app / "app.json"))

    assert "turbo" in result
    assert not ran.exists()


@pytest.mark.e2e
@pytest.mark.parametrize("event", ["PostToolUse", "PostToolUseFailure"])
def test_hook_when_called_as_the_plugin_sets_it_up_then_answers_for_that_event(
    config: Path, event: str
) -> None:
    hook = json.loads(HOOKS.read_text("utf-8"))["hooks"][event][0]["hooks"][0]
    manifest = json.loads(
        (HOOKS.parents[1] / ".claude-plugin/plugin.json").read_text("utf-8")
    )
    ((server, start),) = manifest["mcpServers"].items()
    values = {
        "${cwd}": str(config.parent),
        "${tool_input.file_path}": "",
        "${tool_input.command}": "touch app.json",
        "${duration_ms}": "",
        "${hook_event_name}": event,
    }

    client = MCPClient(args=start["args"][1:])
    client.start()
    try:
        answer = client.call_tool(
            hook["tool"], {key: values[value] for key, value in hook["input"].items()}
        )
    finally:
        client.stop()

    assert hook["server"] == f"plugin:{manifest['name']}:{server}"
    output = answer["hookSpecificOutput"]
    assert output["hookEventName"] == event
    assert "turbo" in output["additionalContext"]
