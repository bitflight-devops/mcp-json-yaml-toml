#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.11"
# ///
"""Fail when a test of links or pipes runs only on Linux.

Only tests with the marker e2e run on macOS and Windows, where these work differently.
"""

from __future__ import annotations

import ast
import sys
from pathlib import Path

TESTS = Path("packages/mcp_json_yaml_toml/tests")
PLATFORM_CALLS = frozenset({"hardlink_to", "link", "mkfifo", "symlink", "symlink_to"})

Function = ast.FunctionDef | ast.AsyncFunctionDef


def has_marker(node: ast.Module | ast.ClassDef | Function) -> bool:
    """Tell whether a module, class or test has the marker e2e itself."""
    if isinstance(node, ast.Module):
        marks = [
            line.value
            for line in node.body
            if isinstance(line, ast.Assign)
            and any(ast.unparse(target) == "pytestmark" for target in line.targets)
        ]
    else:
        marks = node.decorator_list
    return any(
        isinstance(part, ast.Attribute) and part.attr == "e2e"
        for mark in marks
        for part in ast.walk(mark)
    )


def platform_call(function: Function, helpers: dict[str, Function]) -> str:
    """Find a platform call in a function, or in the helpers and fixtures it names."""
    seen: set[str] = set()
    waiting = [function]
    while waiting:
        for node in ast.walk(waiting.pop()):
            match node:
                case ast.Call(func=ast.Attribute(attr=name)) if name in PLATFORM_CALLS:
                    return name
                case ast.Name(id=name) | ast.arg(arg=name) if name not in seen:
                    seen.add(name)
                    if name in helpers:
                        waiting.append(helpers[name])
    return ""


def linux_only_tests(source: str) -> dict[str, tuple[int, str]]:
    """Map each test that lacks the marker to its line and its platform call."""
    module = ast.parse(source)
    if has_marker(module):
        return {}
    functions = [
        (node, scope)
        for scope in (module, *(n for n in module.body if isinstance(n, ast.ClassDef)))
        for node in scope.body
        if isinstance(node, Function)
    ]
    helpers = {node.name: node for node, _ in functions}
    return {
        node.name: (node.lineno, call)
        for node, scope in functions
        if node.name.startswith("test_")
        and not has_marker(node)
        and not (isinstance(scope, ast.ClassDef) and has_marker(scope))
        and (call := platform_call(node, helpers))
    }


def main() -> int:
    """Check every test file."""
    found = [
        f"{path}:{line}: {name} calls {call}(): add @pytest.mark.e2e, so that it also "
        "runs on macOS and Windows (AGENTS.md, Test Scope)"
        for path in sorted(TESTS.glob("test_*.py"))
        for name, (line, call) in linux_only_tests(path.read_text("utf-8")).items()
    ]
    print("\n".join(found))
    return bool(found)


if __name__ == "__main__":
    sys.exit(main())
