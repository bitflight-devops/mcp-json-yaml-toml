"""Tests that the lookup in Python answers a path exactly as yq does.

Every file here is free of integers above 2^53, so yq's answer is the right one and the
two outputs have to be the same text, byte for byte.
"""

from __future__ import annotations

import pytest

from mcp_json_yaml_toml.backends.base import FormatType
from mcp_json_yaml_toml.backends.yq_process import run_yq_once
from mcp_json_yaml_toml.json_lookup import look_up_path

BASE = (
    '{"a": {"b": [1, 2, 3]}, "s": "text", "n": null, "e": {}, "l": [],'
    ' "u": "caf\\u00e9", "0": "zero", "a-b": 4, "f": [1.10, 1e3, -0, 3.0, 0.1]}'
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
    ".a.b[]",
    '.a["b"]',
    '.["a"]["b"][1]',
    ".[]",
    ".[0]",
    ".[-1]",
    ".[1]",
    ".s",
    ".s.x",
    ".s[]",
    ".s[0]",
    ".n",
    ".n.x",
    ".n[]",
    ".n[0]",
    ".e",
    ".e[]",
    ".l",
    ".l[]",
    ".l[0]",
    ".u",
    ".f",
    ".f[]",
    '.["0"]',
    ".a-b",
    '.["a-b"]',
    ".missing",
    ".missing.x",
    ".missing[0]",
    ".missing[]",
    "[.a.b[]]",
    "[[.a]]",
    "[[.missing]]",
]


@pytest.mark.parametrize("content", [BASE, ARRAY, STREAM, "null", "5", '"text"', ""])
@pytest.mark.parametrize("output_format", [FormatType.JSON, FormatType.JSONL])
@pytest.mark.parametrize("expression", PATHS)
def test_look_up_when_path_is_plain_then_output_is_the_one_yq_writes(
    content: str, expression: str, output_format: FormatType
) -> None:
    try:
        theirs = run_yq_once(
            expression,
            input_data=content,
            input_file=None,
            input_format=FormatType.JSON,
            output_format=output_format,
        ).stdout
    except Exception:
        # yq reports an error, which the lookup leaves to it
        assert look_up_path(expression, content, output_format) is None
        return

    assert look_up_path(expression, content, output_format) == theirs


@pytest.mark.parametrize(
    "expression",
    [
        "..",
        ".a | .b",
        "keys",
        ".a.b | max",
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
    assert look_up_path(expression, BASE, FormatType.JSON) is None


@pytest.mark.parametrize(
    "content",
    [
        '{"a": }',
        '{"a": NaN}',
        '{"a": 1E400}',
        '{"a": 1, "a": 2}',
        '{"a": "\\ud800"}',
        "[" * 2000 + "]" * 2000,
    ],
)
def test_look_up_when_yq_reads_the_file_its_own_way_then_yq_answers_it(
    content: str,
) -> None:
    assert look_up_path(".a", content, FormatType.JSON) is None


@pytest.mark.parametrize(
    "output_format", [FormatType.YAML, FormatType.TOML, FormatType.XML]
)
def test_look_up_when_output_is_not_json_then_yq_writes_it(
    output_format: FormatType,
) -> None:
    assert look_up_path(".a", BASE, output_format) is None
