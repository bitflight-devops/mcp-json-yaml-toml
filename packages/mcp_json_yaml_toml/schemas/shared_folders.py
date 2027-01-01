"""Folders such as /tmp, where every user of the computer can add files."""

from __future__ import annotations

import os
import stat
from itertools import takewhile
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from pathlib import Path

__all__ = ["distrust", "distrust_found", "is_repository", "top_of"]


def owner_of(path: Path) -> int:
    """Get the number of the user who made a file, a folder, or a link."""
    return path.lstat().st_uid


def is_for_everyone(folder: Path) -> bool:
    """Tell whether all users can add files to a folder, but not change each other's."""
    for_everyone = (
        stat.S_ISVTX | stat.S_IWOTH
    )  # On Windows, no folder has the first one
    try:
        return folder.stat().st_mode & for_everyone == for_everyone
    except OSError:  # Then nothing can be read from there
        return False


def distrust(path: Path) -> str:
    """Say why a file or a folder must not decide about the files of this user.

    That is so if another user added it to a place such as /tmp. There, the sticky bit
    keeps what each user adds from the others. In a folder without it, whoever can add
    something can also replace the files of this user, so the owner proves nothing.

    The owner of the place does not count, because a sandbox can show one number for all
    other users.

    Returns:
        Empty text if it can be trusted.
    """
    place = path.parent
    if not is_for_everyone(place):
        return ""
    try:
        owner = owner_of(path)
    except OSError as e:  # Its owner can take it away and put it back at any time
        return f"its owner is not known ({e}), and everyone can add files to {place}"
    if owner in {0, os.getuid()}:
        return ""
    return f"it belongs to user {owner}, and everyone can add files to {place}"


def distrust_found(folder: Path, start: Path) -> str:
    """Say why a folder that a scan found must not decide about the files of this user.

    Args:
        folder: The folder.
        start: Where the scan started. Somebody named it, so its own owner is not checked.

    Returns:
        Empty text if it can be trusted.
    """
    if is_for_everyone(folder):
        return "everyone can add files to it"
    below_start = takewhile(lambda part: part != start, (folder, *folder.parents))
    return next(filter(None, map(distrust, below_start)), "")


def is_repository(folder: Path) -> bool:
    """Tell whether a folder is the top of a Git repository."""
    return not distrust(folder / ".git") and (folder / ".git").exists()


def top_of(folder: Path) -> Path | None:
    """Get the top folder of the Git repository that a folder is in, if any."""
    return next(filter(is_repository, (folder, *folder.parents)), None)
