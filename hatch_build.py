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
from tempfile import TemporaryDirectory, TemporaryFile
from typing import Any

from hatchling.builders.hooks.plugin.interface import BuildHookInterface
from packaging.tags import platform_tags

PROJECT = "https://github.com/bitflight-devops/mcp-json-yaml-toml"
BINARIES = "mcp_json_yaml_toml/binaries"

# Nobody expects a build to ask for a login. This project has SHA-1 ids, and Git can start a new
# repository with SHA-256
SETTINGS = {"GIT_TERMINAL_PROMPT": "0", "GIT_DEFAULT_HASH": "sha1"}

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


def ask_git(repository: Path, *question: str, limit: int | None = None) -> bytes:
    """Ask Git about a repository. An OSError says why there is no answer."""
    # Without --git-dir, Git could answer for the repository that a commit hook runs in
    command = [shutil.which("git") or "git", f"--git-dir={repository}", *question]
    env = {"GIT_ASKPASS": ""} | os.environ | SETTINGS
    # After the limit, a process that Git started can go on. uv and pip wait until nothing holds
    # their pipe, and Python on Windows waits for its own, so that process gets files
    with TemporaryFile() as answer, TemporaryFile() as error:
        try:
            subprocess.run(
                command, env=env, stdout=answer, stderr=error, timeout=limit, check=True
            )
        except subprocess.SubprocessError as failure:
            error.seek(0)
            raise OSError(error.read().decode(errors="replace") or failure) from failure
        answer.seek(0)
        return answer.read()


def fetch_program(address: str, commit: str) -> list[Path]:
    """Get the program that a repository keeps for this commit and this system."""
    # Not in the repository of the source. It can be read-only, or a clone that leaves out files
    folder = TemporaryDirectory(ignore_cleanup_errors=True)
    atexit.register(folder.cleanup)
    kept = Path(folder.name)
    ask_git(kept, "init", "--quiet", "--bare")
    ask_git(kept, "remote", "add", "kept", address)
    # Git before 2.28 refuses the filter without this
    ask_git(kept, "config", "extensions.partialClone", "kept")
    # At 50 kbit/s, the names took 8 seconds, and the program 3 and a half minutes
    wanted = ("--filter=blob:none", "kept", f"refs/jyt-core/{commit}/*:refs/kept/*")
    ask_git(kept, "fetch", "--quiet", "--no-tags", *wanted, limit=30)
    for ref in ask_git(kept, "for-each-ref", "--format=%(refname)").decode().split():
        if set(platform_tags()) & set(ref.rpartition("/")[2].split(".")):
            name = ask_git(kept, "ls-tree", "--name-only", ref).decode().strip()
            # Git gets the file now
            content = ask_git(kept, "cat-file", "blob", f"{ref}:{name}", limit=600)
            program = kept / name
            program.write_bytes(content)
            program.chmod(0o755)
            return [program]
    return []


def find_kept(source: Path) -> list[Path]:
    """Get the program that the release of this commit keeps for this system.

    The build stops if nothing has it, and this project on GitHub did not answer. uv, prek, and
    pre-commit keep what they build, and a package without the program reads no file.
    """
    try:
        commit = ask_git(source, "rev-parse", "HEAD").decode().strip()
    except OSError:
        return []
    origin = ask_git(source, "ls-remote", "--get-url", "origin").decode().strip()
    # A company can have a copy of the repository, and block GitHub
    for address in (origin, PROJECT):
        try:
            if programs := fetch_program(address, commit):
                return programs
        except OSError as error:
            print(error, file=sys.stderr)
            if address == PROJECT:
                raise SystemExit(
                    f"The build could not get jyt-core for this commit from {PROJECT}. Without it, "
                    "the package reads no file. HATCH_BUILD_NO_HOOKS=true builds that package."
                ) from error
    return []


class CoreHook(BuildHookInterface):
    """Adds the program and names the systems that can run it."""

    def initialize(self, version: str, build_data: dict[str, Any]) -> None:
        """Change what the wheel holds, and its tag."""
        if version == "editable":
            return
        root = Path(self.root)
        built = (root / "packages" / BINARIES).glob("jyt-core*")
        programs = list(built) or find_kept(root / ".git")
        if not programs:
            return
        [program] = programs
        build_data["pure_python"] = False
        build_data["tag"] = f"py3-none-{find_platform(program)}"
        build_data["force_include"][str(program)] = f"{BINARIES}/{program.name}"
