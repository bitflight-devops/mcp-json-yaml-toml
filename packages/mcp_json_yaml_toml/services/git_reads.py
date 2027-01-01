"""Read what Git knows about a file that a check is about."""

from __future__ import annotations

import json
import os
import re
import subprocess
from pathlib import Path

from mcp_json_yaml_toml.programs import REPOSITORY_VARIABLES, find_program

__all__ = [
    "EDIT_CHECK_ATTRIBUTE",
    "attribute_line",
    "committed_content",
    "read_attribute",
    "run_git",
    "way_to_ignore",
]

EDIT_CHECK_ATTRIBUTE = "check-data"

GIT_SECONDS = 5

# How the mode of a file starts that is no link, in what git ls-tree prints
REGULAR_FILE = b"100"

# The settings of a repository can name programs: one that watches its files, and one
# that fetches missing objects. A folder in it can pass for another repository with such
# settings. These keep Git from running them.
GIT_ARGS = ("-c", "safe.bareRepository=explicit", "-c", "core.fsmonitor=false")
GIT_ENV = {"GIT_NO_LAZY_FETCH": "1", "GIT_ALLOW_PROTOCOL": "none"}


def run_git(folder: Path, *args: str) -> bytes:
    """Run a Git command that only reads, and return what it prints.

    The repository around the folder comes before one that the environment names.

    Raises:
        OSError: If there is no Git.
        subprocess.SubprocessError: If Git fails or takes too long.
    """
    git = find_program("git")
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


def way_to_ignore(path: Path) -> str:
    """Name the line in ``.gitattributes`` that turns the check off for a file."""
    path = path.resolve()
    # A line at the top can lose against one that is there, such as in a subfolder
    if read_attribute(path, EDIT_CHECK_ATTRIBUTE) != "unspecified":
        return ""
    line = attribute_line(path, f"-{EDIT_CHECK_ATTRIBUTE}")
    return f" Adding {line} turns this check off for the file." if line else ""


def read_git(folder: Path, *args: str) -> bytes | None:
    """Run a Git command that only reads, and return what it prints, or None."""
    try:
        return run_git(folder, *args)
    except (OSError, subprocess.SubprocessError):
        return None


def committed_content(path: Path, before: float) -> bytes | None:
    """Read the version of a file in the last commit from before a time.

    Another hook can commit the edit before this check reads it, so the last commit can
    be too new.

    Returns:
        None if there is no such version, or if Git cannot read it.
    """
    folder = path.parent
    printed = read_git(folder, "rev-list", "-1", f"--min-age={int(before)}", "HEAD")
    commit = printed.decode().strip() if printed else ""
    if path.is_symlink():
        entry = read_git(folder, "ls-tree", commit, "--", path.name) if commit else None
        if not entry or not entry.startswith(REGULAR_FILE):
            # Of a link, a commit has only the path that it leads to
            return committed_content(path.resolve(), before)
    # Without a commit, Git would read the file that is staged
    if not commit:
        return None
    return read_git(folder, "cat-file", "blob", f"{commit}:./{path.name}")
