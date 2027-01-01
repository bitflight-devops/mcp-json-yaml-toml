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
    keeps what each user adds from the others. In a folder without it, whoever can add
    something can also replace the files of this user, so the owner proves nothing.

    The owner of the place does not count, because a sandbox can show one number for all
    other users.

    Returns:
        Empty text if it can be trusted. On Windows, no folder has the sticky bit.
    """
    place = path.parent
    for_everyone = stat.S_ISVTX | stat.S_IWOTH
    try:
        rights = place.stat().st_mode
    except OSError:  # Then nothing can be read from there
        return ""
    if rights & for_everyone != for_everyone:
        return ""
    try:
        owner = owner_of(path)
    except OSError as e:  # Its owner can take it away and put it back at any time
        return f"its owner is not known ({e}), and everyone can add files to {place}"
    if owner in {0, os.getuid()}:
        return ""
    return f"it belongs to user {owner}, and everyone can add files to {place}"


def is_repository(folder: Path) -> bool:
    """Tell whether a folder is the top of a Git repository."""
    return not distrust(folder / ".git") and (folder / ".git").exists()
