"""Tests that build the package as prek and pre-commit do for a commit hook."""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path
from zipfile import ZipFile

import pytest

pytestmark = pytest.mark.e2e

CHECKOUT = Path(__file__).parents[3]
IN_WHEEL = "mcp_json_yaml_toml/binaries/jyt-core"

# How a program for Linux on x86_64 starts. Each system can build a wheel for it
LINUX_PROGRAM = b"\x7fELF\x02\x01" + bytes(12) + b"\x3e\x00"
PUBLISHED = LINUX_PROGRAM + b"published"
OWN = LINUX_PROGRAM + b"own"


def git(folder: Path, *arguments: str) -> None:
    settings = ["-c", "user.name=t", "-c", "user.email=t@example.org"]
    subprocess.run(["git", *settings, *arguments], cwd=folder, check=True)


@pytest.fixture
def origin(tmp_path: Path) -> Path:
    """Make a repository of this package with the release 7.9.0, and a commit after it."""
    repository = tmp_path / "origin"
    for name in (
        "hatch_build.py",
        "pyproject.toml",
        "README.md",
        "packages/mcp_json_yaml_toml/__init__.py",
    ):
        (repository / name).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(CHECKOUT / name, repository / name)
    git(repository, "init", "-q", "-b", "main")
    git(repository, "add", "-A")
    git(repository, "commit", "-qm", "x")
    git(repository, "tag", "-a", "v7.9.0", "-m", "v7.9.0")
    git(repository, "commit", "-qm", "y", "--allow-empty")
    return repository


@pytest.fixture
def index(tmp_path: Path) -> Path:
    """Make a folder for the packages that are published."""
    folder = tmp_path / "index"
    folder.mkdir()
    return folder


def publish(index: Path, program: bytes | None) -> None:
    """Publish the release 7.9.0, for a system that it has the program for or for another."""
    about = "mcp_json_yaml_toml-7.9.0.dist-info"
    files = {
        f"{about}/METADATA": b"Metadata-Version: 2.1\nName: mcp-json-yaml-toml\nVersion: 7.9.0\n",
        f"{about}/WHEEL": b"Wheel-Version: 1.0\nRoot-Is-Purelib: true\nTag: py3-none-any\n",
    }
    if program:
        files[IN_WHEEL] = program
    files[f"{about}/RECORD"] = "".join(f"{name},,\n" for name in files).encode()
    with ZipFile(index / "mcp_json_yaml_toml-7.9.0-py3-none-any.whl", "w") as wheel:
        for name, content in files.items():
            wheel.writestr(name, content)


def clone(origin: Path, revision: str) -> Path:
    """Get a revision as both runners do. The clone has no tag and no branch."""
    folder = origin.with_name("clone")
    folder.mkdir()
    git(folder, "init", "-q")
    git(folder, "remote", "add", "origin", origin.as_uri())
    git(folder, "fetch", "-q", "--depth=1", "origin", revision)
    git(folder, "checkout", "-q", "FETCH_HEAD")
    return folder


def uv(
    index: Path, *command: str | Path, **env: str
) -> subprocess.CompletedProcess[str]:
    """Run uv with the index and what it has from the last build of this checkout."""
    settings = ("--offline", "--python", sys.executable, "--find-links", index)
    return subprocess.run(
        ["uv", *command, *settings],
        env=os.environ | env,
        capture_output=True,
        encoding="utf-8",
        check=False,
    )


def built_program(index: Path, source: Path, *options: str, **env: str) -> bytes | None:
    """Build the package, and get the program if its wheel has one."""
    folder = index.with_name("built")
    command = ("build", "--wheel", source, "--out-dir", folder)
    result = uv(index, *command, *options, **env)
    assert result.returncode == 0, result.stderr
    [wheel] = folder.glob("*.whl")
    with ZipFile(wheel) as files:
        program = files.read(IN_WHEEL) if IN_WHEEL in files.namelist() else None
    system = "manylinux_2_17_x86_64.musllinux_1_2_x86_64" if program else "any"
    assert wheel.name.endswith(f"-py3-none-{system}.whl")
    return program


def test_package_when_a_commit_builds_its_hook_from_a_release_then_has_the_program(
    origin: Path, index: Path
) -> None:
    publish(index, PUBLISHED)
    source = clone(origin, "v7.9.0")

    # Git sets this for a hook if the commit is made in a linked worktree
    program = built_program(index, source, GIT_DIR=str(origin / ".git"))

    assert program == PUBLISHED


def test_package_when_the_source_has_a_program_then_asks_for_no_other(
    origin: Path, index: Path
) -> None:
    source = clone(origin, "v7.9.0")
    own = source / "packages" / IN_WHEEL
    own.parent.mkdir()
    own.write_bytes(OWN)
    origin.rename(origin.with_name("moved"))

    assert built_program(index, source) == OWN


def test_package_when_the_commit_is_no_release_then_has_no_program(
    origin: Path, index: Path
) -> None:
    publish(index, PUBLISHED)

    assert built_program(index, clone(origin, "main")) is None


def test_package_when_the_release_has_no_program_for_the_system_then_has_none(
    origin: Path, index: Path
) -> None:
    publish(index, None)

    assert built_program(index, clone(origin, "v7.9.0")) is None


def test_package_when_only_a_folder_around_it_has_git_then_has_no_program(
    origin: Path, index: Path
) -> None:
    publish(index, PUBLISHED)
    project = clone(origin, "v7.9.0")
    source = project / "copy"
    shutil.copytree(project, source, ignore=shutil.ignore_patterns(".git", "copy"))

    version = {"SETUPTOOLS_SCM_PRETEND_VERSION": "7.9.0"}
    assert built_program(index, source, **version) is None


def test_package_when_another_release_is_installed_then_does_not_take_its_program(
    origin: Path, index: Path, tmp_path: Path
) -> None:
    publish(index, PUBLISHED)
    source = clone(origin, "main")
    installed = tmp_path / "installed"
    packages = ("hatchling", "hatch-vcs", "mcp-json-yaml-toml==7.9.0")
    uv(index, "pip", "install", "--target", installed, *packages)
    assert (installed / IN_WHEEL).read_bytes() == PUBLISHED

    program = built_program(
        index, source, "--no-build-isolation", PYTHONPATH=str(installed)
    )

    assert program is None


def test_package_when_it_cannot_get_the_program_of_a_release_then_the_build_says_why(
    origin: Path, index: Path
) -> None:
    source = clone(origin, "v7.9.0")

    unpublished = uv(index, "build", "--wheel", source)
    origin.rename(origin.with_name("moved"))
    unreachable = uv(index, "build", "--wheel", source)

    assert unpublished.returncode != 0
    assert "mcp-json-yaml-toml==7.9.0" in unpublished.stderr
    assert unreachable.returncode != 0
    assert origin.as_posix() in unreachable.stderr


def test_package_when_a_release_is_installed_as_editable_then_asks_for_no_program(
    origin: Path, index: Path, tmp_path: Path
) -> None:
    source = clone(origin, "v7.9.0")
    origin.rename(origin.with_name("moved"))

    target = ("--no-deps", "--target", tmp_path / "installed")
    result = uv(index, "pip", "install", *target, "--editable", source)

    assert result.returncode == 0, result.stderr
