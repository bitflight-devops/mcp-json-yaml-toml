#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.11"
# ///
"""Fail when a change adds a Python name with a leading underscore.

Names that main already has are allowed until they are renamed. So are names that
also end with an underscore, such as __init__ and Enum's _missing_.
"""

from __future__ import annotations

import ast
import shutil
import subprocess
import sys
from collections import Counter
from pathlib import Path


def git(*args: str) -> str:
    """Run git and return its output."""
    return subprocess.run(
        [shutil.which("git") or "git", *args],
        capture_output=True,
        encoding="utf-8",
        check=True,
    ).stdout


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
    """Compare the working tree with the commit where it left main."""
    try:
        base = git("merge-base", "origin/main", "HEAD").strip()
    except subprocess.CalledProcessError:
        print(
            "Cannot compare with main. Run: git fetch origin main:refs/remotes/origin/main"
        )
        return 1
    before = {
        path: private_names(git("show", f"{base}:{path}"))
        for path in git("ls-tree", "-r", "--name-only", base).splitlines()
        if path.endswith(".py")
    }
    after = {
        path: private_names(Path(path).read_text(encoding="utf-8"))
        for path in git("ls-files", "*.py").splitlines()
        if Path(path).exists()
    }
    # A name may move to another file, but not spread to one more
    files_before = Counter(name for names in before.values() for name in names)
    files_after = Counter(name for names in after.values() for name in names)

    added = [
        f"{path}:{line}: {name}: name it {name.lstrip('_')} (AGENTS.md, Code and Writing Rules)"
        for path, names in after.items()
        for name, line in names.items()
        if name not in before.get(path, {}) and files_after[name] > files_before[name]
    ]
    print("\n".join(added))
    return bool(added)


if __name__ == "__main__":
    sys.exit(main())
