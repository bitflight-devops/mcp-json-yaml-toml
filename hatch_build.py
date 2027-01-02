"""Builds the package with hatchling, and puts ``jyt-core`` into the wheel.

``scripts/build_core.sh`` leaves the program in the source. The source of a release does not have it,
and prek, pre-commit, and ``uvx --from git+…`` build from that. For them, a release keeps the program
in the repository, as the one file of the commit ``refs/jyt-core/<commit of the release>/<system>``.

A wheel with the program is only for the kind of system that the program is for. Without the program,
the wheel is pure Python and runs everywhere, so building the package never needs Blood.
"""

from __future__ import annotations

import atexit
import os
import shutil
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryFile, mkdtemp
from typing import Any

from hatchling.builders.hooks.plugin.interface import BuildHookInterface
from packaging.tags import platform_tags

PROJECT = "https://github.com/bitflight-devops/mcp-json-yaml-toml"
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


def find_built(root: Path) -> list[Path]:
    """Get the program that ``scripts/build_core.sh`` left in the source."""
    return list((root / "packages" / BINARIES).glob("jyt-core*"))


def ask_git(root: Path, *question: str, limit: int | None = None) -> bytes:
    """Ask Git about the repository of the source.

    Raises:
        OSError: If there is no Git or no repository, or no answer in the seconds of the limit.
    """
    # After the limit, a process that Git started can go on. uv and pip wait until nothing holds
    # their pipe, and Python on Windows waits for its own, so that process gets files
    with TemporaryFile() as answer, TemporaryFile() as error:
        try:
            subprocess.run(
                # Without --git-dir, Git could answer for the repository that a commit hook runs in
                [shutil.which("git") or "git", f"--git-dir={root / '.git'}", *question],
                # Nobody expects a build to ask for a login
                env={"GIT_ASKPASS": ""} | os.environ | {"GIT_TERMINAL_PROMPT": "0"},
                stdout=answer,
                stderr=error,
                timeout=limit,
                check=True,
            )
        except subprocess.SubprocessError as failure:
            error.seek(0)
            raise OSError(error.read().decode(errors="replace") or failure) from failure
        answer.seek(0)
        return answer.read()


def fetch_program(root: Path, remote: str, commit: str) -> list[Path]:
    """Get the program that a repository keeps for this commit and this system."""
    # At 50 kbit/s, the list took 13 seconds, and the program 3 and a half minutes
    kept = ask_git(root, "ls-remote", remote, f"refs/jyt-core/{commit}/*", limit=30)
    for ref in kept.decode().split()[1::2]:
        if set(platform_tags()) & set(ref.rpartition("/")[2].split(".")):
            ask_git(root, "fetch", "--quiet", remote, ref, limit=600)
            *_, blob, name = ask_git(root, "ls-tree", "FETCH_HEAD").decode().split()
            folder = mkdtemp()
            atexit.register(shutil.rmtree, folder)
            program = Path(folder, name)
            program.write_bytes(ask_git(root, "cat-file", "blob", blob))
            program.chmod(0o755)
            return [program]
    return []


def find_kept(root: Path) -> list[Path]:
    """Get the program that the release of this commit keeps for this system.

    Raises:
        SystemExit: If nothing answers, and no branch is checked out. A runner then builds the hook
            again next time. It would keep a package without the program, which checks no file.
    """
    try:
        head = ask_git(root, "rev-parse", "HEAD", "--symbolic-full-name", "HEAD")
    except OSError:
        return []
    commit, branch = head.decode().split()
    # prek, pre-commit, and pip check out a commit. On a branch, a person works on the source, and
    # their `origin` can ask for a login. uv makes a branch too, and its `origin` is its cache
    on_branch = branch != "HEAD"
    # A company can have a copy of the repository, and block GitHub
    for remote in (PROJECT,) if on_branch else ("origin", PROJECT):
        try:
            if programs := fetch_program(root, remote, commit):
                return programs
        except OSError as error:
            print(error, file=sys.stderr)
            if remote == PROJECT and not on_branch:
                msg = (
                    f"The build could not ask {PROJECT} for the jyt-core of this commit. On a "
                    "branch, such as after `git switch --create try`, it goes on without an answer."
                )
                raise SystemExit(msg) from error
    return []


class CoreHook(BuildHookInterface):
    """Adds the program and names the systems that can run it."""

    def initialize(self, version: str, build_data: dict[str, Any]) -> None:
        """Change what the wheel holds, and its tag."""
        if version == "editable":
            return
        root = Path(self.root)
        programs = find_built(root) or find_kept(root)
        if not programs:
            return
        [program] = programs
        build_data["pure_python"] = False
        build_data["tag"] = f"py3-none-{find_platform(program)}"
        build_data["force_include"][str(program)] = f"{BINARIES}/{program.name}"
