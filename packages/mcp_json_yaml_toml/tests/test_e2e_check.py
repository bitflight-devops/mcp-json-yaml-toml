"""Tests that run the command ``check`` as a person and as a commit hook do."""

from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path

import pytest

from mcp_json_yaml_toml.backends.binary_manager import get_yq_binary_path
from mcp_json_yaml_toml.tests.mcp_protocol_client import server_command
from mcp_json_yaml_toml.yaml_utils import load_yaml_documents

pytestmark = pytest.mark.e2e

HOOKS = Path(__file__).parents[3] / ".pre-commit-hooks.yaml"


def run(folder: Path, *command: str, **env: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        command,
        cwd=folder,
        env=os.environ | {"YQ_BINARY_PATH": str(get_yq_binary_path())} | env,
        stdin=subprocess.DEVNULL,
        capture_output=True,
        encoding="utf-8",
        check=False,
    )


@pytest.mark.parametrize("argument", ["--hoo", "chekc"])
def test_command_when_an_argument_is_unknown_then_starts_no_server(
    tmp_path: Path, argument: str
) -> None:
    result = run(tmp_path, *server_command(), argument)

    assert result.returncode == 2
    assert "usage: mcp-json-yaml-toml " in result.stderr
    assert argument in result.stderr


def test_check_when_the_output_cannot_show_a_name_then_still_reports_the_file(
    tmp_path: Path,
) -> None:
    (tmp_path / "größe.json").write_text("{", encoding="utf-8")

    command = [*server_command(), "check", "größe.json"]
    result = run(tmp_path, *command, PYTHONIOENCODING="ascii")

    assert result.returncode == 1
    assert "\\xf6\\xdfe.json: cannot be parsed" in result.stdout


def test_commit_hook_when_files_break_a_schema_then_only_a_chosen_one_stops_the_commit(
    home: Path, tmp_path: Path
) -> None:
    # A build of the package from Git would download all its dependencies
    [[hook]] = load_yaml_documents(HOOKS.read_text(encoding="utf-8"))
    [program, *arguments] = hook["entry"].split()
    assert program == "mcp-json-yaml-toml"
    [server, *start] = server_command()
    # prek reads a backslash in the entry as the start of an escape
    hook |= {"language": "system", "entry": Path(server).as_posix()}
    hook["args"] = [*start, *arguments]
    project = tmp_path / "project"
    schemas = home / ".cache/mcp-json-yaml-toml/schemas"
    for folder in (project / ".schemas", schemas):
        folder.mkdir(parents=True)
    schema = project / ".schemas/port.json"
    schema.write_text('{"properties": {"port": {"type": "string"}}}', encoding="utf-8")
    for folder, pattern in (
        (project / ".schemas", "-chosen.*"),
        (schemas, "guessed.*"),
    ):
        entry = {"name": "port", "url": schema.as_uri(), "fileMatch": [pattern]}
        (folder / "catalog.json").write_text(
            json.dumps({"schemas": [entry]}), encoding="utf-8"
        )
    config = {"repos": [{"repo": "local", "hooks": [hook]}]}
    (project / ".pre-commit-config.yaml").write_text(json.dumps(config), "utf-8")
    (project / "notes.txt").touch()
    run(project, "git", "init", "-q")

    def run_hook(name: str) -> subprocess.CompletedProcess[str]:
        (project / name).write_text("port: 80\n", encoding="utf-8")
        run(project, "git", "add", "-A")
        folders = {"HOME": str(home), "USERPROFILE": str(home)}
        return run(project, "prek", "run", **folders)

    guessed = run_hook("guessed.YML")
    assert guessed.returncode == 0, guessed.stderr
    assert "guessed.YML: breaks its guessed schema (" in guessed.stdout

    chosen = run_hook("-chosen.yaml")
    assert chosen.returncode == 1
    assert "-chosen.yaml: breaks its schema (" in chosen.stdout
