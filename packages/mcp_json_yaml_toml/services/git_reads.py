"""Read what Git knows about a file that a check is about."""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
from pathlib import Path

__all__ = [
    "EDIT_CHECK_ATTRIBUTE",
    "REPOSITORY_VARIABLES",
    "attribute_line",
    "read_attribute",
    "run_git",
]

EDIT_CHECK_ATTRIBUTE = "check-data"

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
    # Windows looks in the current folder first, where a project can have a "git" of its own
    if git is None or not Path(git).is_absolute():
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


def attribute_line(path: Path, attribute: str) -> str | None:
    """Name the line that gives one file an attribute, and where to add it."""
    try:
        printed = run_git(path.parent, "rev-parse", "--show-toplevel")
        top = Path(printed.decode().strip())
        relative = path.relative_to(top).as_posix()
    except (OSError, ValueError, subprocess.SubprocessError):
        return None
    pattern = re.sub(r"([\\*?\[])", r"\\\1", relative)
    if "/" not in pattern or pattern.startswith(("#", "!", '"')):
        # A pattern without a slash names the files of that name in every folder, and
        # Git takes each of these marks at the start for something else than a name
        pattern = f"/{pattern}"
    if re.search(r"\s", pattern):
        pattern = json.dumps(pattern, ensure_ascii=False)
    attributes = top / ".gitattributes"
    # In full, because a submodule or a worktree has a file of its own
    place = f"`{attributes}`"
    try:
        # A link to a device or a pipe would never end
        content = attributes.read_bytes() if attributes.is_file() else b""
    except OSError:
        content = b""
    if content and not content.endswith(b"\n"):
        # Joined to the last line, the attribute goes to all files that this one names
        place += " (start with a line break, because that file does not end with one)"
    return f"`{pattern} {attribute}` to {place}"
