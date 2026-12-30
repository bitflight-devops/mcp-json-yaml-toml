"""Read what Git knows about a file that a check is about."""

from __future__ import annotations

import os
import shutil
import subprocess
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from pathlib import Path

__all__ = ["run_git"]

GIT_SECONDS = 5

# A repository can hold a folder that Git takes for another repository, whose settings
# name a program to fetch missing objects with. These keep Git from running it.
GIT_ARGS = ("-c", "safe.bareRepository=explicit")
GIT_ENV = {"GIT_NO_LAZY_FETCH": "1", "GIT_ALLOW_PROTOCOL": "none"}


def run_git(folder: Path, *args: str) -> bytes:
    """Run a Git command that only reads, and return what it prints.

    Raises:
        OSError: If there is no Git.
        subprocess.SubprocessError: If Git fails or takes too long.
    """
    git = shutil.which("git")
    if git is None:
        raise FileNotFoundError("git")
    return subprocess.run(
        [git, *GIT_ARGS, *args],
        cwd=folder,
        env={**os.environ, **GIT_ENV},
        capture_output=True,
        check=True,
        timeout=GIT_SECONDS,
    ).stdout
