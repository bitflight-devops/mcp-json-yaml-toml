"""Builds the package with hatchling, and puts ``jyt-core`` into the wheel.

``scripts/build_core.sh`` leaves the program in the source. If it is not there and the source is the
commit of a release, the build takes the program from the package that was published as this release.
prek and pre-commit build a commit hook from such a commit.

A wheel with the program is only for the kind of system that the program is for. Without the program,
the wheel is pure Python and runs everywhere, so building the package never needs Blood.
"""

from __future__ import annotations

import shutil
import subprocess
from importlib.metadata import distributions
from pathlib import Path
from typing import Any

import hatchling.build
from hatchling.build import *  # ruff: ignore[star-import] - Its __all__ names what a build backend needs
from hatchling.builders.hooks.plugin.interface import BuildHookInterface

PACKAGE = "mcp-json-yaml-toml"
BINARIES = "mcp_json_yaml_toml/binaries"

# How a program starts, by the system that runs it. Blood builds for macOS 15 and newer
STARTS = {
    b"\x7fELF\x02\x01": {
        b"\x3e\x00": "manylinux_2_17_x86_64.musllinux_1_2_x86_64",
        b"\xb7\x00": "manylinux_2_17_aarch64.musllinux_1_2_aarch64",
    },
    b"\xcf\xfa\xed\xfe": {
        b"\x07\x00\x00\x01": "macosx_15_0_x86_64",
        b"\x0c\x00\x00\x01": "macosx_15_0_arm64",
    },
}


def find_platform(program: Path) -> str:
    """Read from a program which systems run it, because a Mac also builds for the other kind."""
    start = program.read_bytes()[:4096]
    if start[:2] == b"MZ":
        header = int.from_bytes(start[0x3C:0x40], "little")
        if start[header : header + 6] == b"PE\0\0\x64\x86":
            return "win_amd64"
    elif start[:6] in STARTS:
        return STARTS[start[:6]][start[18:20]]
    elif start[:4] in STARTS:
        return STARTS[start[:4]][start[4:8]]
    msg = f"No wheel tag is known for the system of {program}"
    raise ValueError(msg)


def find_release(root: Path) -> str | None:
    """Get the release that the source is the commit of.

    The clone of a runner has no tags, so the repository that it comes from is asked for them.

    Raises:
        CalledProcessError: If that repository does not answer. The runner then builds the hook again
            next time. It would keep a package without the program, which checks no file.
    """
    git, repository = shutil.which("git"), root / ".git"
    if not git or not repository.exists():
        return None

    def ask(*question: str, check: bool = False) -> str:
        # Without --git-dir, Git could answer for the repository that a commit hook runs in
        answer = subprocess.run(
            [git, f"--git-dir={repository}", *question],
            stdout=subprocess.PIPE,
            text=True,
            check=check,
        )
        return answer.stdout

    if "origin" not in ask("remote").split():
        return None
    head = ask("rev-parse", "HEAD").strip()
    tags = ask("ls-remote", "origin", "refs/tags/v[0-9]*", check=True)
    for line in tags.splitlines():
        commit, _, name = line.partition("\trefs/tags/v")
        if commit == head:
            return name.removesuffix("^{}")
    return None


def find_built(root: Path) -> list[Path]:
    """Get the program that ``scripts/build_core.sh`` left in the source."""
    return list((root / "packages" / BINARIES).glob("jyt-core*"))


def find_published(root: Path) -> list[Path]:
    """Get the program from the published package. That of some systems has none."""
    return [
        Path(str(file.locate()))
        for package in distributions(name=PACKAGE)
        # A build without isolation finds whatever release is installed
        if package.version == find_release(root)
        for file in package.files or []
        if file.match(f"{BINARIES}/jyt-core*")
    ]


def get_requires_for_build_wheel(
    config_settings: dict[str, Any] | None = None,
) -> list[str]:
    """Ask for the published package too, if the program has to come from there.

    The hook could do that in ``dependencies``, but hatchling also calls it for an editable install.
    """
    needed = hatchling.build.get_requires_for_build_wheel(config_settings)
    root = Path.cwd()
    release = None if find_built(root) else find_release(root)
    return [*needed, f"{PACKAGE}=={release}"] if release else needed


class CoreHook(BuildHookInterface):
    """Adds the program and names the systems that can run it."""

    def initialize(self, version: str, build_data: dict[str, Any]) -> None:
        """Change what the wheel holds, and its tag."""
        if version == "editable":
            return
        root = Path(self.root)
        programs = find_built(root) or find_published(root)
        if not programs:
            return
        [program] = programs
        build_data["pure_python"] = False
        build_data["tag"] = f"py3-none-{find_platform(program)}"
        build_data["force_include"][str(program)] = f"{BINARIES}/{program.name}"
