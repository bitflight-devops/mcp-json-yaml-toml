"""Tests for the check that the Claude Code hook runs after each edit."""

from __future__ import annotations

import json
import os
import shlex
import shutil
import subprocess
import time
from pathlib import Path
from typing import Any

import pytest

from mcp_json_yaml_toml import runtime
from mcp_json_yaml_toml.schemas import SchemaManager
from mcp_json_yaml_toml.schemas.models import SchemaEntry
from mcp_json_yaml_toml.tests.mcp_protocol_client import MCPClient, server_command
from mcp_json_yaml_toml.tools.hook import check_changed_files

PLUGIN = Path(__file__).parents[3] / "plugins/json-yaml-toml"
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


def now() -> str:
    return f"@{int(time.time())} +0000"


def git(folder: Path, *args: str, date: str = "2026-01-01T00:00:00Z") -> str:
    settings = ["-c", "user.name=t", "-c", "user.email=t@example.org"]
    return subprocess.run(
        ["git", *settings, *args],
        cwd=folder,
        env={**os.environ, "GIT_COMMITTER_DATE": date},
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


def test_check_when_a_command_also_commits_the_change_then_reports_it(
    tmp_path: Path, schema_url: str
) -> None:
    config = tmp_path / "sub" / "app.json"
    config.parent.mkdir()
    save(config, schema_url, mode="fast", ports=["a"])
    commit(tmp_path)
    save(config, schema_url, mode="turbo", ports=["a"])
    git(tmp_path, "commit", "-qam", "y", "--no-gpg-sign", date=now())

    result = check_changed_files(
        str(config.parent), command="sed -i s/a/b/ app.json; git commit -am y"
    )

    assert "turbo" in report(result)
    assert "'a'" not in result


@pytest.mark.parametrize("old_schema", [None, "https://a.example/old.json"])
def test_check_when_the_file_names_another_schema_then_reports_all_errors(
    config: Path, schema_url: str, old_schema: str | None
) -> None:
    old = {"mode": "turbo"} | ({"$schema": old_schema} if old_schema else {})
    config.write_text(json.dumps(old), "utf-8")
    commit(config.parent)
    save(config, schema_url, mode="turbo")

    result = check_changed_files(str(config.parent), file_path=str(config))

    assert "turbo" in report(result)


def test_check_when_the_first_commit_holds_the_change_then_reports_it(
    config: Path,
) -> None:
    commit(config.parent)
    git(
        config.parent, "commit", "-q", "--amend", "-m", "y", "--no-gpg-sign", date=now()
    )

    result = check_changed_files(str(config.parent), command="git add app.json")

    assert "turbo" in report(result)


def test_check_when_the_file_stops_naming_its_schema_then_reports_all_errors(
    config: Path, schema_url: str
) -> None:
    commit(config.parent)
    config.write_text(json.dumps({"mode": "turbo"}), "utf-8")
    runtime.schema_manager.add_file_association(config, schema_url)

    result = check_changed_files(str(config.parent), file_path=str(config))

    assert "turbo" in report(result)


def test_check_when_an_error_is_replaced_or_repeated_then_reports_it(
    config: Path, schema_url: str
) -> None:
    save(config, schema_url, mode="turbo", ports=["a"])
    commit(config.parent)
    save(config, schema_url, mode="hyper", ports=["a", "a"])

    result = report(check_changed_files(str(config.parent), file_path=str(config)))

    assert "'hyper'" in result
    assert result.count("'a' is not of type") == 1


def test_check_when_reports_are_too_long_then_names_the_rest_and_reports_them_later(
    tmp_path: Path, schema_url: str
) -> None:
    paths = [tmp_path / f"{name}.json" for name in "abcde"]
    for path in paths:
        save(path, schema_url, mode="x" * 5000)
    command = "touch a.json b.json c.json d.json e.json"

    result = report(check_changed_files(str(tmp_path), command=command))

    assert len(result) < 10_000
    assert "more files break their schema:" in result
    assert "b.json breaks its schema" in result
    assert "e.json" in result.splitlines()[-1]
    later = check_changed_files(str(tmp_path), file_path=str(paths[-1]))
    assert "e.json breaks its schema" in report(later)


def test_check_when_one_document_cannot_be_checked_then_reports_the_others(
    tmp_path: Path,
) -> None:
    schema = tmp_path / "s.json"
    missing = (tmp_path / "missing.json").as_uri()
    schema.write_text(
        json.dumps({"properties": {"n": {"type": "integer"}, "x": {"$ref": missing}}}),
        "utf-8",
    )
    path = tmp_path / "a.yaml"
    head = f"# yaml-language-server: $schema={schema.as_uri()}\n"
    path.write_text(f"{head}x: 1\n---\nn: a\n", "utf-8")

    result = check_changed_files(str(tmp_path), file_path=str(path))

    assert "document 1: $.n: 'a' is not of type 'integer'" in report(result)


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


@pytest.mark.parametrize(
    "line", ["*** Update File: my app.json", "@@:open my app.json"]
)
def test_check_when_a_patch_names_the_file_then_reports_it(
    tmp_path: Path, schema_url: str, line: str
) -> None:
    save(tmp_path / "my app.json", schema_url, mode="turbo")

    result = check_changed_files(str(tmp_path), command=f"start\n{line}\n-a\n+b")

    assert "turbo" in report(result)


@pytest.mark.e2e
@pytest.mark.parametrize(
    ("agent", "hooks", "event", "server_prefix"),
    [
        ("claude", "hooks.json", "PostToolUse", "plugin:json-yaml-toml:"),
        ("claude", "hooks.json", "PostToolUseFailure", "plugin:json-yaml-toml:"),
        ("codex", "codex.json", "PostToolUse", ""),
    ],
)
def test_hook_when_called_as_the_plugin_sets_it_up_then_answers_for_that_event(
    config: Path, agent: str, hooks: str, event: str, server_prefix: str
) -> None:
    hook = json.loads((PLUGIN / "hooks" / hooks).read_text("utf-8"))["hooks"][event][0]
    call = hook["hooks"][0]
    manifest = json.loads((PLUGIN / f".{agent}-plugin/plugin.json").read_text("utf-8"))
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
            call["tool"], {key: values[value] for key, value in call["input"].items()}
        )
    finally:
        client.stop()

    assert call["server"] == server_prefix + server
    output = answer["hookSpecificOutput"]
    assert output["hookEventName"] == event
    assert "turbo" in output["additionalContext"]


RUN_EXTENSION = """
import { pathToFileURL } from "node:url";
const [file, cwd, command] = process.argv.slice(2);
const handlers = {};
(await import(pathToFileURL(file))).default({ on: (name, run) => (handlers[name] = run) });
await handlers.session_start();
const event = { toolCallId: "1", toolName: "bash", input: { command }, content: ["old"] };
handlers.tool_call(event);
console.log(JSON.stringify((await handlers.tool_result(event, { cwd })) ?? null));
await handlers.session_shutdown();
"""


@pytest.mark.e2e
@pytest.mark.skipif(
    os.name == "nt" or shutil.which("node") is None, reason="needs node and a shell"
)
@pytest.mark.parametrize("uvx", ["server", "dies", "missing"])
def test_extension_when_a_command_changed_a_file_then_adds_the_report_if_it_can(
    config: Path, tmp_path: Path, uvx: str
) -> None:
    """Pi and OMP load this file. An agent must go on when the server does not start."""
    root = PLUGIN.parents[1]
    package = json.loads((root / "package.json").read_text("utf-8"))
    script = tmp_path / "run.mjs"
    script.write_text(RUN_EXTENSION, "utf-8")
    programs = tmp_path / "bin"
    programs.mkdir()
    server = " ".join(shlex.quote(part) for part in server_command())
    bodies = {"server": f'shift; exec {server} "$@"', "dies": "echo text; exit 3"}
    if uvx in bodies:
        (programs / "uvx").write_text(f"#!/bin/sh\n{bodies[uvx]}\n", "utf-8")
        (programs / "uvx").chmod(0o755)

    done = subprocess.run(
        [
            str(shutil.which("node")),
            str(script),
            str(root / package["pi"]["extensions"][0]),
            str(config.parent),
            "touch app.json",
        ],
        env={**os.environ, "PATH": f"{programs}:/usr/bin:/bin"},
        capture_output=True,
        text=True,
        check=True,
        timeout=60,
    )

    result = json.loads(done.stdout)
    if uvx == "server":
        assert result["content"][0] == "old"
        assert "turbo" in result["content"][1]["text"]
    else:
        assert result is None
