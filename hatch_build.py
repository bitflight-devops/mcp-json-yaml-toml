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

# Nobody expects a build to ask for a login or a passphrase. The ids of this project are SHA-1
SETTINGS = {
    "GCM_INTERACTIVE": "never",
    "GIT_DEFAULT_HASH": "sha1",
    "GIT_TERMINAL_PROMPT": "0",
    "SSH_ASKPASS_REQUIRE": "never",
}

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
    # After the limit, a process that Git started can go on. uv and pip wait until nothing holds
    # their pipe, and Python on Windows waits for its own, so that process gets files
    with TemporaryFile() as answer, TemporaryFile() as error:
        try:
            subprocess.run(
                # Without --git-dir, Git could answer for the repository that a commit hook runs in
                [shutil.which("git") or "git", f"--git-dir={repository}", *question],
                env={"GIT_ASKPASS": ""} | os.environ | SETTINGS,
                stdout=answer,
                stderr=error,
                # SSH asks its questions on the terminal of its session
                start_new_session=True,
                timeout=limit,
                check=True,
            )
        except subprocess.SubprocessError as failure:
            error.seek(0)
            raise OSError(error.read().decode(errors="replace") or failure) from failure
        answer.seek(0)
        return answer.read()


def fetch_program(address: str, commit: str) -> Path | None:
    """Get the program that a repository keeps for this commit and this system."""
    # Not in the repository of the source. It can be read-only, or a clone that leaves out files
    folder = TemporaryDirectory(ignore_cleanup_errors=True)
    atexit.register(folder.cleanup)
    kept = Path(folder.name)
    ask_git(kept, "init", "--quiet")
    ask_git(kept, "remote", "add", "kept", address)
    # Git before 2.28 refuses the filter without this
    ask_git(kept, "config", "extensions.partialClone", "kept")
    # Only the names. `cat-file` gets the one file. At 50 kbit/s, they took 8 and 210 seconds
    wanted = ("--filter=blob:none", "kept", f"refs/jyt-core/{commit}/*:refs/kept/*")
    ask_git(kept, "fetch", "--quiet", "--no-tags", *wanted, limit=30)
    for ref in ask_git(kept, "for-each-ref", "--format=%(refname)").decode().split():
        if set(platform_tags()) & set(ref.rpartition("/")[2].split(".")):
            name = ask_git(kept, "ls-tree", "--name-only", ref).decode().strip()
            content = ask_git(kept, "cat-file", "blob", f"{ref}:{name}", limit=600)
            program = kept / name
            program.write_bytes(content)
            program.chmod(0o755)
            return program
    return None


def find_kept(source: Path) -> Path | None:
    """Get the program that the release of this commit keeps for this system."""
    try:
        commit = ask_git(source, "rev-parse", "HEAD").decode().strip()
    except OSError:
        return None
    origin = ask_git(source, "ls-remote", "--get-url", "origin").decode().strip()
    # A company can have a copy of the repository, and block GitHub
    for address in (origin, PROJECT):
        try:
            if program := fetch_program(address, commit):
                return program
        except OSError as error:
            print(error, file=sys.stderr)
            # uv and the runners keep what they build, so they must not get a package without it
            if address == PROJECT:
                raise SystemExit(
                    f"The build could not get jyt-core for this commit from {PROJECT}. Without it, "
                    "the package reads no file. HATCH_BUILD_NO_HOOKS=true builds that package, which "
                    "stays until `uv cache clean`, `prek clean`, or `pre-commit clean`."
                ) from error
    return None


class CoreHook(BuildHookInterface):
    """Adds the program and names the systems that can run it."""

    def initialize(self, version: str, build_data: dict[str, Any]) -> None:
        """Change what the wheel holds, and its tag."""
        if version == "editable":
            return
        root = Path(self.root)
        built = (root / "packages" / BINARIES).glob("jyt-core*")
        if program := next(built, None) or find_kept(root / ".git"):
            build_data["pure_python"] = False
            build_data["tag"] = f"py3-none-{find_platform(program)}"
            build_data["force_include"][str(program)] = f"{BINARIES}/{program.name}"
