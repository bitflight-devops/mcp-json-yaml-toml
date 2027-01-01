"""Folders in which other users of the computer can add files, such as /tmp."""

from __future__ import annotations

import os
import stat
from itertools import takewhile
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from pathlib import Path

__all__ = ["distrust", "distrust_above", "distrust_found", "is_repository", "top_of"]


def owner_of(path: Path) -> int:
    """Get the number of the user who made a file, a folder, or a link."""
    return path.lstat().st_uid


def other_owner(path: Path) -> str:
    """Say who owns a file or a folder, if it is neither this user nor an administrator."""
    try:
        owner = owner_of(path)
    except OSError as e:  # Its owner can take it away and put it back at any time
        return f"its owner is not known ({e})"
    # On Windows, each file has the owner 0
    return f"it belongs to user {owner}" if owner and owner != os.getuid() else ""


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
    other = other_owner(path) if is_for_everyone(place) else ""
    return f"{other}, and everyone can add files to {place}" if other else ""


def distrust_above(path: Path) -> str:
    """Say why a folder above a repository must not decide about the files in it.

    There, the owner counts whatever the rights of the place are. Somebody who works in a
    folder of another user expects nothing from it, and a schema address in it would make
    this computer ask a server that the other user chose.

    Returns:
        Empty text if it can be trusted.
    """
    other = other_owner(path)
    return f"{other}, and it is above the repository" if other else ""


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
