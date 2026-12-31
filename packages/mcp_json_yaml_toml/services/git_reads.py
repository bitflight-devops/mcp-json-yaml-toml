"""Read what Git knows about a file that a check is about."""

from __future__ import annotations

import os
import shutil
import subprocess
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from pathlib import Path

__all__ = ["GIT_SECONDS", "REPOSITORY_VARIABLES", "filters_off", "run_git"]

GIT_SECONDS = 5

# The settings of a repository can name programs: one that watches its files, and one
# that fetches missing objects. A folder in it can pass for another repository with such
# settings. These keep Git from running them, and from the hook that runs when it saves
# the index.
GIT_ARGS = (
    "--no-optional-locks",
    *("-c", "safe.bareRepository=explicit", "-c", "core.fsmonitor=false"),
)
GIT_ENV = {"GIT_NO_LAZY_FETCH": "1", "GIT_ALLOW_PROTOCOL": "none"}

# These name the repository to use, whatever the folder. Git sets them for its hooks
REPOSITORY_VARIABLES = ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE", "GIT_COMMON_DIR")


def run_git(folder: Path, *args: str, seconds: float = GIT_SECONDS) -> bytes:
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
            timeout=seconds,
        ).stdout

    # Without it, Git takes any folder for the top of the repository in GIT_DIR
    if "GIT_WORK_TREE" in named:
        try:
            run("rev-parse", "--git-dir")
        except subprocess.CalledProcessError:
            env = named
    return run(*args)


def filters_off(folder: Path, seconds: float) -> list[str]:
    """Get the arguments that a command needs before it compares files with a commit.

    Without them, Git passes the files through the filters of the repository, which
    are programs that its settings name.

    Raises:
        OSError: If there is no Git, or if a filter cannot be turned off.
        subprocess.SubprocessError: If Git fails or takes too long.
    """
    search = ("config", "-z", "--name-only", "--get-regexp", r"^filter\.")
    try:
        names = os.fsdecode(run_git(folder, *search, seconds=seconds)).split("\0")
    except subprocess.CalledProcessError as e:
        if e.returncode == 1:  # No filters
            return []
        raise
    # Git would read the rest of such a name as the value
    if any("=" in name for name in names):
        raise PermissionError("The name of a filter has an equals sign")
    return [arg for name in names if name for arg in ("-c", f"{name}=")]
