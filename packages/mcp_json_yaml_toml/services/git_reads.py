"""Read what Git knows about a file that a check is about."""

from __future__ import annotations

import os
import shutil
import subprocess
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from pathlib import Path

__all__ = ["REPOSITORY_VARIABLES", "run_git"]

GIT_SECONDS = 5

# The settings of a repository can name programs: one that watches its files, and one
# that fetches missing objects. A folder in it can pass for another repository with such
# settings. These keep Git from running them.
GIT_ARGS = ("-c", "safe.bareRepository=explicit", "-c", "core.fsmonitor=false")
GIT_ENV = {"GIT_NO_LAZY_FETCH": "1", "GIT_ALLOW_PROTOCOL": "none"}

# These name the repository to use, whatever the folder. Git sets them for its hooks
REPOSITORY_VARIABLES = ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE", "GIT_COMMON_DIR")


def run_git(folder: Path, *args: str) -> bytes:
    """Run a Git command that only reads, and return what it prints.

    The repository around the folder comes before one that the environment names.

    Raises:
        OSError: If there is no Git.
        subprocess.SubprocessError: If Git fails or takes too long.
    """
    git = shutil.which("git")
    if git is None:
        raise FileNotFoundError("git")
    command = [git, *GIT_ARGS, *args]
    named = os.environ | GIT_ENV
    around = {
        name: value for name, value in named.items() if name not in REPOSITORY_VARIABLES
    }
    try:
        return read_output(command, folder, around)
    except subprocess.CalledProcessError:
        if around == named:
            raise
        return read_output(command, folder, named)


def read_output(command: list[str], folder: Path, env: dict[str, str]) -> bytes:
    """Run a command in a folder and return what it prints."""
    return subprocess.run(
        command,
        cwd=folder,
        env=env,
        capture_output=True,
        check=True,
        timeout=GIT_SECONDS,
    ).stdout
