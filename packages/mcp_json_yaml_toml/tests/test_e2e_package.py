"""Tests that build the package as prek and pre-commit do for a commit hook."""

from __future__ import annotations

import os
import shutil
import socket
import subprocess
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import TYPE_CHECKING
from zipfile import ZipFile

import pytest
from packaging.tags import platform_tags

if TYPE_CHECKING:
    from collections.abc import Callable

pytestmark = pytest.mark.e2e

CHECKOUT = Path(__file__).parents[3]
PROJECT = "https://github.com/bitflight-devops/mcp-json-yaml-toml"
IN_PACKAGE = "mcp_json_yaml_toml/binaries"

UV = shutil.which("uv") or "uv"

# Git usually names the version, and some folders have none
VERSION = {"SETUPTOOLS_SCM_PRETEND_VERSION": "7.9.0"}

# How a program starts, by the system in the name of its wheel
STARTS = {
    "manylinux_2_17_x86_64.musllinux_1_2_x86_64": (
        b"\x7fELF\x02\x01" + bytes(12) + b"\x3e\x00"
    ),
    "manylinux_2_17_aarch64.musllinux_1_2_aarch64": (
        b"\x7fELF\x02\x01" + bytes(12) + b"\xb7\x00"
    ),
    "macosx_15_0_x86_64": b"\xcf\xfa\xed\xfe\x07\x00\x00\x01",
    "macosx_15_0_arm64": b"\xcf\xfa\xed\xfe\x0c\x00\x00\x01",
    "win_amd64": b"MZ" + bytes(58) + b"\x40\x00\x00\x00PE\0\0\x64\x86",
}


class LoginNeeded(BaseHTTPRequestHandler):
    """Answers each request like a private repository."""

    def do_GET(self) -> None:
        self.send_response(401)
        self.send_header("WWW-Authenticate", 'Basic realm="Git"')
        self.end_headers()


def git(folder: Path, *arguments: str, given: bytes = b"") -> str:
    settings = ["-c", "user.name=t", "-c", "user.email=t@example.org"]
    command = ["git", *settings, *arguments]
    result = subprocess.run(
        command, cwd=folder, input=given, stdout=subprocess.PIPE, check=True
    )
    return result.stdout.decode().strip()


def in_package(system: str) -> str:
    """Name the program in the package, which has the name for its system."""
    return f"{IN_PACKAGE}/jyt-core{'.exe' if system.startswith('win') else ''}"


@pytest.fixture
def system() -> str:
    """Name this system as the wheel for it does."""
    for name in STARTS:
        if set(name.split(".")) & set(platform_tags()):
            return name
    pytest.skip("No release has a program for this system")


@pytest.fixture
def project(tmp_path: Path) -> Path:
    """Make the repository of this project, with the release 7.9.0 and a commit after it."""
    repository = tmp_path / "project"
    for name in (
        "hatch_build.py",
        "pyproject.toml",
        "README.md",
        "packages/mcp_json_yaml_toml/__init__.py",
    ):
        (repository / name).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(CHECKOUT / name, repository / name)
    git(repository, "init", "-q", "-b", "main")
    # GitHub lets a clone leave out files
    git(repository, "config", "uploadpack.allowFilter", "true")
    git(repository, "add", "-A")
    git(repository, "commit", "-qm", "x")
    git(repository, "tag", "-a", "v7.9.0", "-m", "v7.9.0")
    git(repository, "commit", "-qm", "y", "--allow-empty")
    return repository


def publish(project: Path, *systems: str) -> None:
    """Keep the program of the release for each system where the release does."""
    release = git(project, "rev-parse", "v7.9.0^{commit}")
    for system in systems:
        name = Path(in_package(system)).name
        blob = git(project, "hash-object", "-w", "--stdin", given=STARTS[system])
        tree = git(project, "mktree", given=f"100755 blob {blob}\t{name}\n".encode())
        kept = git(project, "commit-tree", tree, "-m", "x")
        git(project, "update-ref", f"refs/jyt-core/{release}/{system}", kept)


def clone(repository: Path, revision: str) -> Path:
    """Get a revision as both runners do. The clone has no tag and no branch."""
    folder = repository.with_name("clone")
    folder.mkdir()
    git(folder, "init", "-q")
    git(folder, "remote", "add", "origin", repository.as_uri())
    git(folder, "fetch", "-q", "--depth=1", "origin", revision)
    git(folder, "checkout", "-q", "FETCH_HEAD")
    return folder


def clone_as_pip(project: Path) -> Path:
    """Get the release as pip does if it is the newest commit of the branch."""
    folder = project.with_name("clone")
    git(project, "clone", "-q", "--filter=blob:none", project.as_uri(), str(folder))
    git(folder, "switch", "-q", "-C", "main", "v7.9.0")
    return folder


def add_worktree(project: Path) -> Path:
    """Get the release in a linked worktree of a clone."""
    main, folder = project.with_name("main"), project.with_name("worktree")
    git(project, "clone", "-q", project.as_uri(), str(main))
    git(main, "worktree", "add", "-q", "--detach", str(folder), "v7.9.0")
    return folder


def add_submodule(project: Path) -> Path:
    """Get the release as a submodule of another repository."""
    outside = project.with_name("outside")
    git(project, "init", "-q", str(outside))
    local = ("-c", "protocol.file.allow=always")
    git(outside, *local, "submodule", "-q", "add", project.as_uri(), "tools")
    git(outside / "tools", "checkout", "-q", "v7.9.0")
    return outside / "tools"


def run(
    project: Path, *command: str | Path, **env: str
) -> subprocess.CompletedProcess[str]:
    """Run a command for which the repository is the one of this project on GitHub."""
    stand_in = {
        "GIT_CONFIG_COUNT": "1",
        "GIT_CONFIG_KEY_0": f"url.{project.as_uri()}.insteadOf",
        "GIT_CONFIG_VALUE_0": PROJECT,
    }
    return subprocess.run(
        command,
        env=os.environ | stand_in | env,
        capture_output=True,
        encoding="utf-8",
        check=False,
    )


def build(project: Path, source: Path, **env: str) -> subprocess.CompletedProcess[str]:
    """Build the package with what uv has from the last build of this checkout.

    A hook has to build without the package of its release. The index of a person can lack it,
    and a setting such as ``exclude-newer`` hides it while it is new.
    """
    settings = ("--offline", "--python", sys.executable, "--out-dir", source / "built")
    return run(project, UV, "build", "--wheel", source, *settings, **env)


def built_program(project: Path, source: Path, **env: str) -> bytes | None:
    """Build the package, and get the program if its wheel has one."""
    result = build(project, source, **env)
    assert result.returncode == 0, result.stderr
    return read_program(source)


def read_program(source: Path) -> bytes | None:
    """Get the program if the wheel that was built from this source has one."""
    [wheel] = (source / "built").glob("*.whl")
    with ZipFile(wheel) as files:
        names = [name for name in files.namelist() if name.startswith(IN_PACKAGE)]
        if not names:
            assert wheel.name.endswith("-py3-none-any.whl")
            return None
        [name] = names
        program = files.read(name)
    [system] = [system for system, start in STARTS.items() if program.startswith(start)]
    assert name == in_package(system)
    assert wheel.name.endswith(f"-py3-none-{system}.whl")
    return program


def test_package_when_a_commit_builds_its_hook_from_a_release_then_has_the_program(
    project: Path, system: str
) -> None:
    publish(project, *STARTS)
    source = clone(project, "v7.9.0")

    # Git sets these for a hook if the commit is made with --git-dir and --work-tree
    commit = {"GIT_DIR": str(project / ".git"), "GIT_WORK_TREE": "."}
    program = built_program(project, source, **commit)

    assert program == STARTS[system]


@pytest.mark.parametrize("get_source", [clone_as_pip, add_worktree, add_submodule])
def test_package_when_the_source_is_in_another_kind_of_repository_then_leaves_it_as_it_is(
    project: Path, system: str, get_source: Callable[[Path], Path]
) -> None:
    publish(project, *STARTS)
    source = get_source(project)

    def files_of_git() -> set[Path]:
        return {file for file in project.parent.rglob("*") if ".git" in file.parts}

    before = files_of_git()
    program = built_program(project, source)

    assert program == STARTS[system]
    # So the build needs no right to write there
    assert files_of_git() == before


def test_package_when_new_repositories_get_longer_ids_then_has_the_program(
    project: Path, system: str
) -> None:
    publish(project, *STARTS)
    source = clone(project, "v7.9.0")

    program = built_program(project, source, GIT_DEFAULT_HASH="sha256")

    assert program == STARTS[system]


@pytest.mark.parametrize("tag", [tag for name in STARTS for tag in name.split(".")])
def test_package_when_python_runs_on_a_system_then_has_the_program_for_it(
    project: Path, tag: str
) -> None:
    publish(project, *STARTS)
    source = clone(project, "v7.9.0")
    # Such as a Python on Alpine, which knows only the second of two systems in a name
    code = (
        "import hatchling.build, packaging.tags\n"
        f"packaging.tags.platform_tags = lambda: iter(['other', '{tag}'])\n"
        "hatchling.build.build_wheel('built')"
    )
    tools = ("--with", "hatchling", "--with", "hatch-vcs")
    alone = ("--offline", "--no-project", "--python", sys.executable)
    result = run(
        project,
        "uv",
        "run",
        "--directory",
        source,
        *alone,
        *tools,
        "python",
        "-c",
        code,
    )

    assert result.returncode == 0, result.stderr
    program = read_program(source)
    [system] = [name for name in STARTS if tag in name.split(".")]
    assert program == STARTS[system]


def test_package_when_pip_installs_it_from_a_release_then_the_program_can_run(
    project: Path, system: str, tmp_path: Path
) -> None:
    publish(project, *STARTS)
    source = clone(project, "v7.9.0")
    environment = tmp_path / "environment"
    run(project, sys.executable, "-m", "venv", environment)
    python = environment / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
    tools = ("hatchling", "hatch-vcs")
    run(project, "uv", "pip", "install", "--offline", "--python", python, *tools)

    alone = ("--no-index", "--no-deps", "--no-build-isolation")
    result = run(project, python, "-m", "pip", "install", *alone, source)

    assert result.returncode == 0, result.stderr
    [program] = environment.rglob(in_package(system))
    assert program.read_bytes() == STARTS[system]
    assert os.access(program, os.X_OK)


def test_package_when_only_uv_gets_an_answer_then_the_next_install_has_the_program(
    project: Path, system: str, tmp_path: Path
) -> None:
    publish(project, *STARTS)
    there, nowhere = tmp_path / "there", tmp_path / "nowhere"

    settings = ("--offline", "--no-deps", "--python", sys.executable, "--target", there)
    command = (UV, "pip", "install", *settings, f"git+{project.as_uri()}@v7.9.0")
    first = run(nowhere, *command)
    # uv keeps each package that it builds, and would take it again here
    second = run(project, *command)

    assert first.returncode != 0
    assert f"'{nowhere.as_posix()}' does not appear to be a git" in first.stderr
    assert second.returncode == 0, second.stderr
    assert (there / in_package(system)).read_bytes() == STARTS[system]


def test_package_when_the_source_has_a_program_then_asks_for_no_other(
    project: Path, system: str
) -> None:
    source = clone(project, "v7.9.0")
    own = source / "packages" / in_package(system)
    own.parent.mkdir()
    own.write_bytes(STARTS[system] + b"own")
    project.rename(project.with_name("moved"))

    assert built_program(project, source) == STARTS[system] + b"own"


def test_package_when_the_commit_is_no_release_then_has_no_program(
    project: Path,
) -> None:
    publish(project, *STARTS)

    assert built_program(project, clone(project, "main")) is None


def test_package_when_the_release_has_no_program_for_the_system_then_has_none(
    project: Path, system: str
) -> None:
    publish(project, *(STARTS.keys() - {system}))

    assert built_program(project, clone(project, "v7.9.0")) is None


def test_package_when_a_fork_has_the_commit_of_a_release_then_has_its_program(
    project: Path, system: str, tmp_path: Path
) -> None:
    publish(project, *STARTS)
    fork = tmp_path / "fork"
    git(tmp_path, "clone", "-q", project.as_uri(), str(fork))

    assert built_program(project, clone(fork, "v7.9.0")) == STARTS[system]


def test_package_when_only_a_full_copy_answers_then_has_its_program(
    project: Path, system: str, tmp_path: Path
) -> None:
    publish(project, *STARTS)
    copy = tmp_path / "copy"
    git(tmp_path, "clone", "-q", "--mirror", project.as_uri(), str(copy))
    project.rename(project.with_name("moved"))

    assert built_program(project, clone(copy, "v7.9.0")) == STARTS[system]


def test_package_when_a_copy_no_longer_answers_then_has_the_program_of_the_project(
    project: Path, system: str, tmp_path: Path
) -> None:
    publish(project, *STARTS)
    copy = tmp_path / "copy"
    git(tmp_path, "clone", "-q", "--mirror", project.as_uri(), str(copy))
    source = clone(copy, "v7.9.0")
    copy.rename(tmp_path / "moved")

    assert built_program(project, source) == STARTS[system]


def test_package_when_a_copy_needs_a_login_then_asks_nobody_for_it(
    project: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    window = tmp_path / "window.sh"
    window.write_text(f"#!/bin/sh\ntouch '{tmp_path.as_posix()}/asked'\n")
    window.chmod(0o755)
    monkeypatch.delenv("GIT_ASKPASS", raising=False)
    monkeypatch.delenv("GIT_TERMINAL_PROMPT", raising=False)
    source = clone(project, "v7.9.0")
    with ThreadingHTTPServer(("127.0.0.1", 0), LoginNeeded) as server:
        threading.Thread(target=server.serve_forever, daemon=True).start()
        copy = f"http://127.0.0.1:{server.server_port}/copy"
        git(source, "remote", "set-url", "origin", copy)

        # Git for Windows comes with a helper that opens a window unless the variable says never
        helper = f"""!test "$GCM_INTERACTIVE" = never || '{window.as_posix()}' #"""
        settings = {"GIT_CONFIG_COUNT": "2", "GIT_CONFIG_KEY_1": "credential.helper"}
        settings |= {"GIT_CONFIG_VALUE_1": helper, "GCM_INTERACTIVE": "auto"}
        settings |= {"SSH_ASKPASS": str(window), "no_proxy": "127.0.0.1", "LC_ALL": "C"}
        result = build(project, source, **settings)
        server.shutdown()

    assert result.returncode == 0, result.stderr
    assert "terminal prompts disabled" in result.stderr
    assert not (tmp_path / "asked").exists()


@pytest.mark.skipif(os.name == "nt", reason="Python has no terminal there")
def test_package_when_the_key_for_a_copy_has_a_passphrase_then_asks_nobody_for_it(
    project: Path, system: str, tmp_path: Path
) -> None:
    publish(project, *STARTS)
    source = clone(project, "v7.9.0")
    git(source, "remote", "set-url", "origin", "ssh://git@127.0.0.1/copy")
    # OpenSSH asks on the terminal of its session, or in a window unless the variable says never
    asks = tmp_path / "ssh"
    asks.write_text(
        "#!/bin/sh\n"
        f"""[ "$SSH_ASKPASS_REQUIRE" = never ] || echo window >>'{tmp_path}/asked'\n"""
        f"""(: </dev/tty) 2>/dev/null && echo terminal >>'{tmp_path}/asked'\n"""
        f"""echo tried >'{tmp_path}/tried'; exit 255\n"""
    )
    asks.chmod(0o755)

    command = (UV, "build", "--wheel", "--offline", "--python", sys.executable)
    code = "import pty, sys; sys.exit(pty.spawn(sys.argv[1:]) != 0)"
    there = ("--out-dir", source / "built", source)
    settings = {"GIT_SSH": str(asks), "SSH_ASKPASS_REQUIRE": "force"}
    result = run(project, sys.executable, "-c", code, *command, *there, **settings)

    assert result.returncode == 0, result.stdout
    assert read_program(source) == STARTS[system]
    assert (tmp_path / "tried").exists()
    assert not (tmp_path / "asked").exists()


def test_package_when_a_copy_never_answers_then_has_the_program_of_the_project(
    project: Path, system: str
) -> None:
    publish(project, *STARTS)
    source = clone(project, "v7.9.0")
    # The computer takes the connection, and nobody answers until the socket closes
    with socket.create_server(("127.0.0.1", 0)) as silent:
        end = threading.Timer(120, silent.close)
        end.start()
        copy = f"http://127.0.0.1:{silent.getsockname()[1]}/copy"
        git(source, "remote", "set-url", "origin", copy)

        program = built_program(project, source, no_proxy="127.0.0.1")
        waited_for_an_answer = not end.is_alive()
        end.cancel()

    assert program == STARTS[system]
    assert not waited_for_an_answer


def test_package_when_a_fork_has_a_release_of_the_same_number_then_has_no_program(
    project: Path, tmp_path: Path
) -> None:
    publish(project, *STARTS)
    fork = tmp_path / "fork"
    git(tmp_path, "clone", "-q", project.as_uri(), str(fork))
    git(fork, "commit", "-qm", "z", "--allow-empty")
    git(fork, "tag", "-f", "v7.9.0")

    assert built_program(project, clone(fork, "v7.9.0")) is None


def test_package_when_only_a_folder_around_it_has_git_then_has_no_program(
    project: Path,
) -> None:
    publish(project, *STARTS)
    around = clone(project, "v7.9.0")
    source = around / "copy"
    shutil.copytree(around, source, ignore=shutil.ignore_patterns(".git", "copy"))

    assert built_program(project, source, **VERSION) is None


def test_package_when_the_computer_has_no_git_then_has_no_program(
    project: Path, tmp_path: Path
) -> None:
    publish(project, *STARTS)
    source = clone(project, "v7.9.0")
    (tmp_path / "empty").mkdir()

    path = {"PATH": str(tmp_path / "empty")}
    assert built_program(project, source, **VERSION, **path) is None


def test_package_when_its_repository_is_somewhere_else_then_has_no_program(
    project: Path,
) -> None:
    publish(project, *STARTS)
    source = clone(project, "v7.9.0")
    # A container gets a linked worktree or a submodule like this
    (source / ".git").rename(project.with_name("moved"))
    (source / ".git").write_text("gitdir: /not/in/this/container\n")

    assert built_program(project, source, **VERSION) is None


@pytest.mark.parametrize("revision", ["v7.9.0", "main"])
def test_package_when_nothing_answers_then_the_build_stops_and_names_the_way_out(
    project: Path, revision: str
) -> None:
    source = clone(project, revision)
    git(source, "switch", "-q", "-c", "work")
    project.rename(project.with_name("moved"))

    result = build(project, source)

    assert result.returncode != 0
    assert f"'{project.as_posix()}' does not appear to be a git" in result.stderr
    assert "HATCH_BUILD_NO_HOOKS=true" in result.stderr
    # uv and the runners keep that package, also when the program can be had again
    assert "uv cache clean" in result.stderr
    assert built_program(project, source, HATCH_BUILD_NO_HOOKS="true") is None


def test_package_when_a_release_is_installed_as_editable_then_asks_for_no_program(
    project: Path, tmp_path: Path
) -> None:
    source = clone(project, "v7.9.0")
    project.rename(project.with_name("moved"))

    target = ("--offline", "--python", sys.executable, "--target", tmp_path / "there")
    command = ("uv", "pip", "install", "--no-deps", *target, "--editable", source)
    result = run(project, *command)

    assert result.returncode == 0, result.stderr
