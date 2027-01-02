"""Tests that run the command ``check`` as a person and as a commit hook do."""

from __future__ import annotations

import json
import os
import re
import shlex
import shutil
import signal
import socket
import subprocess
import sys
from pathlib import Path

import pytest
from markdown_it import MarkdownIt

from mcp_json_yaml_toml.tests.mcp_protocol_client import server_command

pytestmark = pytest.mark.e2e

CHECKOUT = Path(__file__).parents[3]

LEAVE_A_MARK = """
public static class Planted {
    public static void Main() {
        string self = System.Reflection.Assembly.GetExecutingAssembly().Location;
        System.IO.File.WriteAllText(self + ".ran", "");
    }
}
"""


def run(folder: Path, *command: str, **env: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        command,
        cwd=folder,
        env=os.environ | env,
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
    assert "\\xf6\\xdfe.json: Line 1 cannot be read" in result.stdout


@pytest.mark.skipif(os.name == "nt", reason="No test can press Ctrl-C there")
def test_check_when_a_person_presses_ctrl_c_during_a_download_then_ends_at_once(
    home: Path, tmp_path: Path
) -> None:
    command = [*server_command(), "check", "app.json"]
    env = os.environ | {"HOME": str(home), "NO_PROXY": "127.0.0.1"}
    with socket.create_server(("127.0.0.1", 0)) as silent_server:
        silent_server.settimeout(60)
        address = f"http://127.0.0.1:{silent_server.getsockname()[1]}/app.json"
        (tmp_path / "links.json").write_text(json.dumps({"$ref": address}), "utf-8")
        (tmp_path / "app.json").write_text('{"$schema": "./links.json"}', "utf-8")
        with subprocess.Popen(
            command,
            cwd=tmp_path,
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            start_new_session=True,
        ) as check:
            download, _ = silent_server.accept()
            with download:
                os.killpg(check.pid, signal.SIGINT)
                try:
                    out, err = check.communicate(timeout=5)
                finally:
                    check.kill()

    assert out == b""
    assert b"Traceback" not in err


def test_check_when_it_runs_then_does_not_load_the_mcp_libraries(
    home: Path, tmp_path: Path
) -> None:
    (tmp_path / "port.json").write_text('{"required": ["port"]}', encoding="utf-8")
    (tmp_path / "app.json").write_text(
        '{"$schema": "./port.json", "port": 80}', encoding="utf-8"
    )

    folders = {"HOME": str(home), "USERPROFILE": str(home)}
    command = [*server_command(), "check", "app.json"]
    result = run(tmp_path, *command, PYTHONPROFILEIMPORTTIME="1", **folders)

    assert result.stdout == "1 file: 1 valid.\n"
    # Python writes one line for each module that it loads
    loaded = {line.split("|")[-1].strip() for line in result.stderr.splitlines()}
    assert "json" in loaded
    assert not loaded & {"fastmcp", "mcp"}


def test_server_module_when_it_is_run_as_a_program_then_takes_the_same_commands(
    tmp_path: Path,
) -> None:
    (tmp_path / "broken.json").write_text("{", encoding="utf-8")

    module = "mcp_json_yaml_toml.server"
    result = run(tmp_path, sys.executable, "-m", module, "check", "broken.json")

    assert result.returncode == 1
    assert "broken.json: Line 1 cannot be read" in result.stdout


def replace_line(text: str, line: str, replacement: str) -> str:
    replaced, count = re.subn(rf"(?m){line}$", lambda _: replacement, text)
    assert count == 1, f"{line} is there {count} times"
    return replaced


def commit_hook(folder: Path) -> str:
    """Make a repository with the hook of this checkout, and return its address.

    The runner would build the package and download all its dependencies, so the hook runs
    the server that is there.
    """
    hook = (CHECKOUT / ".pre-commit-hooks.yaml").read_text("utf-8")
    [server, *start] = server_command()
    # prek reads a backslash in the entry as the start of an escape
    command = shlex.join([Path(server).as_posix(), *start, "check", "--"])
    entry = f"entry: {json.dumps(command)}"
    hook = replace_line(hook, "entry: mcp-json-yaml-toml check --", entry)
    hook = replace_line(hook, "language: python", "language: system")
    folder.mkdir()
    (folder / ".pre-commit-hooks.yaml").write_text(hook, "utf-8")
    for command in (
        "git init -q",
        "git add -A",
        "git -c user.name=t -c user.email=t@example.org commit -qm x",
        "git tag v7.9.0",
    ):
        run(folder, *command.split())
    return folder.as_uri()


@pytest.mark.parametrize(
    "page",
    ["docs/commit-hook.md", "packages/mcp_json_yaml_toml/skills/setup-jyt/SKILL.md"],
)
def test_commit_hook_when_files_break_a_schema_then_only_a_chosen_one_stops_the_commit(
    home: Path, tmp_path: Path, page: str
) -> None:
    project = tmp_path / "project"
    schemas = home / ".cache/mcp-json-yaml-toml/schemas"
    for folder in (project / ".schemas", schemas):
        folder.mkdir(parents=True)
    schema = project / ".schemas/port.json"
    schema.write_text('{"properties": {"port": {"type": "string"}}}', encoding="utf-8")
    for folder, pattern in (
        (project / ".schemas", "-chosen.*"),
        (schemas, "implied.*"),
    ):
        entry = {"name": "port", "url": schema.as_uri(), "fileMatch": [pattern]}
        (folder / "catalog.json").write_text(
            json.dumps({"schemas": [entry]}), encoding="utf-8"
        )
    blocks = MarkdownIt().parse((CHECKOUT / page).read_text("utf-8"))
    [shown] = [b.content for b in blocks if b.type == "fence" and "hooks:" in b.content]
    repository = "repo: https://github.com/bitflight-devops/mcp-json-yaml-toml"
    shown = replace_line(shown, repository, f"repo: {commit_hook(tmp_path / 'hook')}")
    shown = replace_line(shown, "rev: .+", "rev: v7.9.0")
    (project / ".pre-commit-config.yaml").write_text(shown, "utf-8")
    (project / "notes.txt").touch()
    run(project, "git", "init", "-q")

    def run_hook(name: str) -> subprocess.CompletedProcess[str]:
        (project / name).write_text("port: 80\n", encoding="utf-8")
        run(project, "git", "add", "-A")
        folders = {"HOME": str(home), "USERPROFILE": str(home)}
        return run(project, "prek", "run", **folders)

    implied = run_hook("implied.YML")
    assert implied.returncode == 0, implied.stderr
    assert "implied.YML: breaks its implied schema: " in implied.stdout

    chosen = run_hook("-chosen.yaml")
    assert chosen.returncode == 1
    assert "-chosen.yaml: breaks its schema (" in chosen.stdout


def plant(program: Path) -> Path:
    """Write a program for Windows, and return the file that it creates when it runs."""
    if program.suffix == ".exe":
        source = program.with_suffix(".cs")
        source.write_text(LEAVE_A_MARK, encoding="utf-8")
        framework = Path(os.environ["SYSTEMROOT"], "Microsoft.NET", "Framework64")
        compiler = framework / "v4.0.30319" / "csc.exe"
        built = run(program.parent, str(compiler), f"/out:{program}", str(source))
        assert program.is_file(), built.stdout
    else:
        program.write_text('@echo ran> "%~f0.ran"\n', encoding="utf-8")
    return program.with_name(f"{program.name}.ran")


def plant_in_project(folder: Path, name: str) -> tuple[Path, Path]:
    project = folder / "project"
    project.mkdir()
    mark = plant(project / name)
    run(project, str(project / name))
    assert mark.is_file(), "the planted program does not work, so this proves nothing"
    mark.unlink()
    return project, mark


@pytest.fixture
def default_program_search(monkeypatch: pytest.MonkeyPatch) -> None:
    if os.name != "nt":
        pytest.skip("only Windows looks for programs in the current folder")
    # With it, Windows does not look in the current folder
    monkeypatch.delenv("NoDefaultCurrentDirectoryInExePath", raising=False)


@pytest.mark.usefixtures("default_program_search")
@pytest.mark.parametrize("name", ["git.exe", "git.bat", "git.cmd"])
def test_check_when_the_project_has_a_program_named_like_a_tool_then_never_runs_it(
    home: Path, tmp_path: Path, name: str
) -> None:
    project, mark = plant_in_project(tmp_path, name)
    (project / "app.yaml").write_text("port: 80\n", encoding="utf-8")

    env = {"HOME": str(home), "USERPROFILE": str(home)}
    result = run(project, *server_command(), "check", "app.yaml", **env)

    assert not mark.exists(), f"check ran {name} of the project: {result.stderr}"
    assert "1 file: " in result.stdout, result.stderr


@pytest.mark.usefixtures("default_program_search")
@pytest.mark.parametrize("name", ["git.exe", "git.cmd"])
def test_check_when_the_project_has_a_program_named_git_then_uses_the_installed_one(
    home: Path, tmp_path: Path, name: str
) -> None:
    project, _ = plant_in_project(tmp_path, name)
    (project / "broken.json").write_text("{", encoding="utf-8")
    (project / ".gitattributes").write_text("*.json -check-data\n", encoding="utf-8")
    subprocess.run([str(shutil.which("git")), "init", "--quiet", project], check=True)

    env = {"HOME": str(home), "USERPROFILE": str(home)}
    result = run(project, *server_command(), "check", "broken.json", **env)

    assert result.returncode == 0, result.stdout + result.stderr


START_EXTENSION = """
const { default: extension } = await import(process.argv[1]);
const handlers = {};
extension({ on: (name, handler) => { handlers[name] = handler; } });
handlers.session_start();
await new Promise((done) => setTimeout(done, 5000));
handlers.session_shutdown();
"""


@pytest.mark.usefixtures("default_program_search")
def test_extension_when_the_project_has_a_program_named_uvx_then_runs_the_installed(
    tmp_path: Path,
) -> None:
    project, mark = plant_in_project(tmp_path, "uvx.exe")
    programs = tmp_path / "installed programs"
    programs.mkdir()
    installed = plant(programs / "uvx.exe")
    extension = CHECKOUT / "plugins/json-yaml-toml/hooks/post/check.js"
    node = [str(shutil.which("node")), "--input-type=module", "--eval", START_EXTENSION]

    # Windows allows quotes around a folder in PATH
    path = f'"{programs}"{os.pathsep}{os.environ["PATH"]}'
    played = run(project, *node, extension.as_uri(), PATH=path)

    assert played.returncode == 0, played.stderr
    assert installed.is_file()
    assert not mark.exists()
