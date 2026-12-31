"""Tests that the lookup in Python answers a path exactly as yq does.

Every file here is free of integers above 2^53, so yq's answer is the right one and the
two outputs have to be the same text, byte for byte.
"""

from __future__ import annotations

import os
import sys
import threading
from typing import TYPE_CHECKING

import pytest

from mcp_json_yaml_toml.backends.base import FormatType, YQExecutionError
from mcp_json_yaml_toml.backends.yq import execute_yq
from mcp_json_yaml_toml.backends.yq_process import run_yq_once
from mcp_json_yaml_toml.json_lookup import look_up_path

if TYPE_CHECKING:
    from pathlib import Path

BASE = (
    '{"a": {"b": [1, 2, 3]}, "s": "text", "n": null, "e": {}, "l": [],'
    ' "u": "caf\\u00e9", "line": "\u2028\u2029\x7f<&>", "0": "zero", "a-b": 4, "f": [1.10, 1e3, -0, 3.0, 0.1]}'
)
ARRAY = "[1, 2, 3]"
STREAM = '{"a": 1}\n{"a": 2}\n'

PATHS = [
    ".",
    ".a",
    ".a.b",
    ".a.b[0]",
    ".a.b[2]",
    ".a.b[-1]",
    ".a.b[-3]",
    ".a.b[7]",
    '.a["b"]',
    '.["a"]["b"][1]',
    ".[0]",
    ".[-1]",
    ".[1]",
    ".s",
    ".s.x",
    ".s[0]",
    ".n",
    ".n.x",
    ".n[0]",
    ".e",
    ".l",
    ".l[0]",
    ".u",
    ".line",
    ".f",
    '.["0"]',
    ".a-b",
    '.["a-b"]',
    ".missing",
    ".missing.x",
    ".missing[0]",
    "[[.a]]",
    "[[.missing]]",
]


@pytest.mark.parametrize("content", [BASE, ARRAY, STREAM, "null", "5", '"text"', ""])
@pytest.mark.parametrize("expression", PATHS)
def test_look_up_when_path_is_plain_then_output_is_the_one_yq_writes(
    content: str, expression: str
) -> None:
    try:
        theirs = run_yq_once(
            expression,
            input_data=content,
            input_file=None,
            input_format=FormatType.JSON,
        ).stdout
    except Exception:
        # yq reports an error, which the lookup leaves to it
        assert look_up_path(expression, content) is None
        return

    assert look_up_path(expression, content) == theirs


@pytest.mark.parametrize(
    "expression",
    [
        "..",
        ".a | .b",
        "keys",
        ".a.b | max",
        ".a.b[]",
        "[.a.b[]][0]",
        ".a.b[1:2]",
        ".[0]) | (.",
        '.items[] | select(.n == "a")',
        "[[.a]",
        ".a as $x | $x",
        '."a"',
    ],
)
def test_look_up_when_expression_is_no_plain_path_then_yq_answers_it(
    expression: str,
) -> None:
    assert look_up_path(expression, BASE) is None


@pytest.mark.parametrize(
    "content",
    [
        '{"a": }',
        '{"a": NaN}',
        '{"a": 1E400}',
        '{"a": 1, "a": 2}',
        '{"a": "\\ud800"}',
        "[" * 2000 + "]" * 2000,
        '{"a": 1}\u00a0',
        '\f{"a": 1}',
        '{"a": 1}\u2028{"a": 2}',
    ],
)
def test_look_up_when_yq_reads_the_file_its_own_way_then_yq_answers_it(
    content: str,
) -> None:
    assert look_up_path(".a", content) is None


@pytest.mark.parametrize(
    ("content", "expression", "expected"),
    [
        ('{"abc": 1, "ab": 2, "a*": 3}', '.["a*"]', [1, 2, 3]),
        ('{"abc": 1, "ab": 2, "a*": 3}', '.["a?"]', [2, 3]),
        ('{"café": 1}', r'.["caf\u00e9"]', None),
        ('{"a/b": 1}', r'.["a\/b"]', None),
        (r'{"a\\\\b": 1, "a\\b": 2}', r'.["a\\\\b"]', 2),
        ('{"0": 1, "-0": 2}', ".[-0]", 2),
        ('{"1": 1, "01": 2}', ".[01]", 2),
    ],
)
def test_execute_yq_when_yq_reads_a_key_its_own_way_then_result_is_the_one_of_yq(
    tmp_path: Path, content: str, expression: str, expected: list[int] | int | None
) -> None:
    path = tmp_path / "a.json"
    path.write_text(content, encoding="utf-8")

    found = execute_yq(expression, input_file=path, input_format=FormatType.JSON)

    assert found.data == expected


@pytest.mark.parametrize(
    "expression", ['.[" 1"]', '.["\u0661"]', f".[{2**63}]", f'.["{2**63}"]']
)
def test_execute_yq_when_yq_refuses_an_index_then_query_fails(
    tmp_path: Path, expression: str
) -> None:
    path = tmp_path / "a.json"
    path.write_text(ARRAY, encoding="utf-8")

    with pytest.raises(YQExecutionError):
        execute_yq(expression, input_file=path, input_format=FormatType.JSON)


@pytest.mark.skipif(sys.platform == "win32", reason="Windows has no named pipes")
@pytest.mark.e2e
def test_execute_yq_when_file_is_a_pipe_then_only_yq_reads_it(tmp_path: Path) -> None:
    path = tmp_path / "a.json"
    os.mkfifo(path)
    writer = threading.Thread(target=path.write_text, args=('{"a": 1}',), daemon=True)
    writer.start()

    found = execute_yq(".a", input_file=path, input_format=FormatType.JSON)

    assert found.data == 1
