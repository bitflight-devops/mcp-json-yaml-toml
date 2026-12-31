"""Read what Git knows about a file that a check is about."""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from pathlib import Path

__all__ = [
    "CHECK_ATTRIBUTE",
    "REPOSITORY_VARIABLES",
    "attribute_pattern",
    "read_attribute",
    "run_git",
]

# With a minus before it in .gitattributes, the check after an edit skips the file
CHECK_ATTRIBUTE = "check-data"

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


def read_attribute(path: Path, name: str) -> str | None:
    """Get what Git says about an attribute of a file, or None without a repository."""
    try:
        printed = run_git(path.parent, "check-attr", "-z", name, "--", path.name)
    except (OSError, subprocess.SubprocessError):
        return None
    return printed.decode(errors="replace").split("\0")[2]


def attribute_pattern(path: Path) -> str | None:
    """Write the ``.gitattributes`` pattern that names one file."""
    try:
        printed = run_git(path.parent, "rev-parse", "--show-toplevel")
        top = printed.decode().strip()
        relative = path.relative_to(top).as_posix()
    except (OSError, ValueError, subprocess.SubprocessError):
        return None
    pattern = re.sub(r"([\\*?\[])", r"\\\1", relative)
    if "/" not in pattern or pattern.startswith(("#", "!", '"')):
        # A pattern without a slash names the files of that name in every folder, and
        # Git takes each of these marks at the start for something else than a name
        pattern = f"/{pattern}"
    return (
        json.dumps(pattern, ensure_ascii=False)
        if re.search(r"\s", pattern)
        else pattern
    )
