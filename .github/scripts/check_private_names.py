#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.11"
# ///
"""Fail when a Python file defines a name with a leading underscore.

Names that also end with an underscore are allowed, because Python and its libraries
choose them, such as __init__ and Enum's _missing_.
"""

from __future__ import annotations

import ast
import shutil
import subprocess
import sys
from pathlib import Path


def private_names(source: str) -> dict[str, int]:
    """Map each private name that the source defines to its first line."""
    names: dict[str, int] = {}
    for node in ast.walk(ast.parse(source)):
        match node:
            case ast.FunctionDef() | ast.AsyncFunctionDef() | ast.ClassDef():
                name = node.name
            case ast.Name(id=name, ctx=ast.Store()):
                pass
            case ast.Attribute(attr=name, ctx=ast.Store()):
                pass
            case _:
                continue
        if name.startswith("_") and not name.endswith("_"):
            names.setdefault(name, node.lineno)
    return names


def main() -> int:
    """Check every Python file that Git tracks."""
    tracked = subprocess.run(
        [shutil.which("git") or "git", "ls-files", "*.py"],
        capture_output=True,
        encoding="utf-8",
        check=True,
    ).stdout.splitlines()
    found = [
        f"{path}:{line}: {name}: name it {name.lstrip('_')} (AGENTS.md, Code and Writing Rules)"
        for path in tracked
        if Path(path).exists()
        for name, line in private_names(Path(path).read_text(encoding="utf-8")).items()
    ]
    print("\n".join(found))
    return bool(found)


if __name__ == "__main__":
    sys.exit(main())
