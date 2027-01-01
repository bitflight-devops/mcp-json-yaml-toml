"""Folders such as /tmp, where every user of the computer can add files."""

from __future__ import annotations

import os
import stat
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from pathlib import Path

__all__ = ["distrust", "is_repository"]


def owner_of(path: Path) -> int:
    """Get the number of the user who made a file, a folder, or a link."""
    return path.lstat().st_uid


def distrust(path: Path) -> str:
    """Say why a file or a folder must not decide about the files of this user.

    That is so if another user added it to a place such as /tmp. There, the sticky bit
    keeps what each user adds from all others but the owner of the place. In a folder
    without it, whoever can add something can also replace the files of this user, so the
    owner proves nothing.

    Returns:
        Empty text if it can be trusted. On Windows, no folder has the sticky bit.
    """
    place = path.parent
    for_everyone = stat.S_ISVTX | stat.S_IWOTH
    try:
        if place.stat().st_mode & for_everyone != for_everyone:
            return ""
        owner = owner_of(path)
        if owner in {0, os.getuid(), owner_of(place)}:
            return ""
    except OSError:  # Its owner can take it away at any time
        return f"its owner is not known, and everyone can add files to {place}"
    return f"it belongs to user {owner}, and everyone can add files to {place}"


def is_repository(folder: Path) -> bool:
    """Tell whether a folder is the top of a Git repository."""
    return not distrust(folder / ".git") and (folder / ".git").exists()
