"""Tests that a change to a YAML file leaves the layout of all other lines alone."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

import pytest

from mcp_json_yaml_toml.server import data

if TYPE_CHECKING:
    from pathlib import Path

WORKFLOW = """\
# top

name:   x   # why
on:
  push:
    branches: [ main ]

jobs:
  # first
  build:
    steps:
    - uses: a@v1   # pin
      with:
        k: "v"

    - run: |
        echo a

        echo b
  test: {a: 1,  b: 2}
text: >-
  aaa
  bbb

last:  'it''s'
"""


def change(tmp_path: Path, text: str, **arguments: Any) -> str:
    """Change a YAML file and get its new text."""
    path = tmp_path / "a.yaml"
    path.write_bytes(text.encode())
    data(str(path), **arguments)
    return path.read_bytes().decode()


@pytest.mark.parametrize(
    ("arguments", "old", "new"),
    [
        (
            {
                "operation": "set",
                "key_path": "jobs.build.steps[0].with.k",
                "value": "7",
            },
            '        k: "v"\n',
            "        k: 7\n",
        ),
        (
            {
                "operation": "set",
                "key_path": "jobs.build.steps[0].with.z.q",
                "value": "1",
            },
            '        k: "v"\n',
            '        k: "v"\n        z:\n          q: 1\n',
        ),
        (
            {"operation": "delete", "key_path": "jobs.build.steps[0]"},
            '    - uses: a@v1   # pin\n      with:\n        k: "v"\n',
            "",
        ),
        (
            {"operation": "set", "key_path": "jobs.test.a", "value": "5"},
            "{a: 1,  b: 2}",
            "{a: 5, b: 2}",
        ),
        (
            {
                "operation": "edit",
                "expression": '.jobs.build.steps += {"run": "x", "env": {"A": 1}}',
            },
            "        echo b\n",
            "        echo b\n    - run: x\n      env:\n        A: 1\n",
        ),
        (
            {
                "operation": "edit",
                "expression": '.jobs.build.steps = [{"run": "x"}] + .jobs.build.steps',
            },
            "    steps:\n",
            "    steps:\n    - run: x\n",
        ),
        (
            {
                "operation": "edit",
                "expression": '.jobs.build.steps[1].run |= sub("echo b"; "echo c")',
            },
            "echo b",
            "echo c",
        ),
        (
            {"operation": "edit", "expression": '.on.push.x = 1 | .last = "z"'},
            "    branches: [ main ]\n",
            "    branches: [ main ]\n    x: 1\n",
        ),
    ],
    ids=["set", "new", "delete", "flow", "append", "insert", "block-text", "two"],
)
def test_change_when_layout_differs_from_yq_then_only_changed_lines_differ(
    tmp_path: Path, arguments: dict[str, Any], old: str, new: str
) -> None:
    expected = WORKFLOW.replace(old, new)
    if ".last" in str(arguments):
        expected = expected.replace("last:  'it''s'", "last: 'z'")

    assert change(tmp_path, WORKFLOW, **arguments) == expected


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("a:  1\r\n\r\nb: 2\r\n", "a:  1\r\n\r\nb: 5\r\n"),
        ("a:  1\n\nb: 2", "a:  1\n\nb: 5"),
        ("---\n\na:  1\n\nb: 2\n...\n", "---\n\na:  1\n\nb: 5\n...\n"),
        ("# x\n\n# y\n", "# x\n\n# y\nb: 5\n"),
        ("a:  &x {k: 1}\n\nb: *x\n", "a:  &x {k: 1}\n\nb: 5\n"),
    ],
    ids=["crlf", "no-last-newline", "markers", "only-comments", "anchor"],
)
def test_set_when_file_has_a_special_form_then_keeps_it(
    tmp_path: Path, text: str, expected: str
) -> None:
    result = change(tmp_path, text, operation="set", key_path="b", value="5")

    assert result == expected


def test_set_when_one_document_changes_then_leaves_the_others(tmp_path: Path) -> None:
    text = "a: 1   # x\n\n---\n\na: 2   # y\n"

    result = change(
        tmp_path, text, operation="set", key_path="a", value="5", document_index=1
    )

    assert result == "a: 1   # x\n\n---\n\na: 5 # y\n"
