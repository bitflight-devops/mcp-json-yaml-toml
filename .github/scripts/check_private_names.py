#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.11"
# ///
"""Fail when a change adds a Python name with a leading underscore.

Names that main already has are allowed until they are renamed.
"""

from __future__ import annotations

import ast
import shutil
import subprocess
import sys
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
        if name.startswith("_") and name.strip("_") and not name.endswith("__"):
            names.setdefault(name, node.lineno)
    return names


def main() -> int:
    """Compare the working tree with the commit where it left main."""
    base = git("merge-base", "origin/main", "HEAD").strip()
    changed = git("diff", "--name-only", "--diff-filter=d", base, "--", "*.py")
    known: set[str] = set()
    for path in git("ls-tree", "-r", "--name-only", base).splitlines():
        if path.endswith(".py"):
            known.update(private_names(git("show", f"{base}:{path}")))

    added = [
        f"{path}:{line}: {name}: name it {name.lstrip('_')} (AGENTS.md, Code and Writing Rules)"
        for path in changed.splitlines()
        for name, line in private_names(Path(path).read_text(encoding="utf-8")).items()
        if name not in known
    ]
    print("\n".join(added))
    return bool(added)


if __name__ == "__main__":
    sys.exit(main())
