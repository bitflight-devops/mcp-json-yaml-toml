"""Search for the programs that the server starts."""

from __future__ import annotations

import os
import shutil
from pathlib import Path

# These name the repository that Git uses, whatever the folder. Git sets them for its hooks
REPOSITORY_VARIABLES = ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE", "GIT_COMMON_DIR")


def find_program(name: str) -> str | None:
    """Find a program in the absolute folders of PATH.

    ``shutil.which`` looks in the current folder first on Windows. That can be a
    project with a program of the same name, which must not run.
    """
    endings = [""]
    if os.name == "nt":
        named = (os.environ.get("PATHEXT") or ".COM;.EXE;.BAT;.CMD").split(";")
        endings = [ending for ending in named if ending]
    for folder in map(Path, os.get_exec_path()):
        for ending in endings:
            if folder.is_absolute() and (
                found := shutil.which(str(folder / f"{name}{ending}"))
            ):
                return found
    return None
