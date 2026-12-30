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
    named = os.environ | GIT_ENV
    env = {
        name: value for name, value in named.items() if name not in REPOSITORY_VARIABLES
    }

    def run(*args: str) -> bytes:
        return subprocess.run(
            [git, *GIT_ARGS, *args],
            cwd=folder,
            env=env,
            capture_output=True,
            check=True,
            timeout=GIT_SECONDS,
        ).stdout

    # Without it, Git takes any folder for the top of the repository in GIT_DIR
    if "GIT_WORK_TREE" in named:
        try:
            run("rev-parse", "--git-dir")
        except subprocess.CalledProcessError:
            env = named
    return run(*args)
