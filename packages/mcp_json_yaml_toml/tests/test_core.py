"""Tests for jyt-core, the program in Blood that does the work of some Python functions.

scripts/build_core.sh builds it. Without it, the tests that need it are skipped.
"""

from __future__ import annotations

import json
import random
import sys
from pathlib import Path
from typing import Any

import pytest

from mcp_json_yaml_toml.backends import core
from mcp_json_yaml_toml.services.outline import outline, outline_in_python

needs_core = pytest.mark.skipif(
    not core.CORE_PATH.is_file(), reason="scripts/build_core.sh did not build jyt-core"
)

ODD_KEYS = [
    *("", " ", "a b", "a.b", "a-b", "-", "_", "1", "$ref", "[]", "] ", 'a"b', "a\\b"),
    *("\n", "\x01\x1f", "\x7f", "\u2028", "é", "naïve", "日本語"),
    # The outline cuts a name after 60 characters
    *("x" * 60, "x" * 61, "é" * 61, "😀" * 61, "\\" * 61, "\n" * 61),
]
ODD_VALUES = [
    *(None, True, False, 0, -0.0, 1, 1.0, 1e16, 1e-7, 2**64, "", '"', "{", "]", ":"),
    # It lists no value of more than 24 characters
    *("x" * 24, "x" * 25, "é" * 24, "é" * 25, "😀" * 24, "\n" * 24, "\n" * 25),
    # And no number of more than 100
    *(10**99, 10**100, -(10**99)),
]


class Generator:
    """Makes data of every shape that the outline treats in its own way."""

    def __init__(self, seed: int) -> None:
        self.random = random.Random(seed)
        # Collections in collections would grow without an end
        self.left = 3000

    def key(self, i: int) -> str:
        common = ["id", "name", f"k{i}", f"key_{self.random.randrange(400)}"]
        return self.random.choice(ODD_KEYS if self.random.random() < 0.15 else common)

    def value(self, depth: int) -> Any:
        self.left -= 1
        shape = self.random.random()
        if depth <= 0 or shape < 0.3 or self.left < 0:
            return self.random.choice([*ODD_VALUES, self.random.randrange(10**6)])
        if shape < 0.5:
            length = self.random.choice([0, 1, 2, 12])
            return [self.value(depth - 1) for _ in range(length)]
        keys = [self.key(i) for i in range(self.random.randrange(1, 6))]
        if shape < 0.6:
            return [self.record(keys, depth) for _ in range(20)]
        if shape < 0.75:
            entries = self.random.choice([8, 9, 40, 300, 301])
            return {f"{i} pkg": self.record(keys, depth) for i in range(entries)}
        length = self.random.choice([0, 1, 8, 9, 60])
        return {self.key(i): self.value(depth - 1) for i in range(length)}

    def record(self, keys: list[str], depth: int) -> Any:
        if self.random.random() < 0.1:
            return self.value(0)
        return {k: self.value(depth - 2) for k in keys if self.random.random() < 0.9}


@needs_core
@pytest.mark.e2e
@pytest.mark.parametrize("seed", range(0, 400, 50))
def test_both_languages_give_the_same_outline(seed: int) -> None:
    left_out = 0
    for i in range(seed, seed + 50):
        data = Generator(i)
        documents = [data.value(i % 8) for _ in range(data.random.choice([1, 1, 3]))]
        key_path = tuple(data.random.sample([*ODD_KEYS, 0, -1], i % 3))

        answer = core.run_core("outline", [documents, key_path])

        text, deeper = outline_in_python(documents, key_path)
        assert answer == {"text": text, "deeper": deeper}, f"Generator({i})"
        left_out += deeper is not None
    assert left_out > 5


@needs_core
@pytest.mark.parametrize("plain", [1, 2, 3])
def test_both_languages_allow_the_same_number_of_odd_entries(plain: int) -> None:
    entries = {f"{i} pkg": 1 if i < plain else {"version": i} for i in range(10)}

    answer = core.run_core("outline", [[entries], []])

    text, deeper = outline_in_python([entries])
    assert answer == {"text": text, "deeper": deeper}


@needs_core
@pytest.mark.e2e
def test_the_outline_comes_from_the_program(monkeypatch: pytest.MonkeyPatch) -> None:
    expected = outline_in_python([{"a": [1, 2]}], ("b",))
    monkeypatch.delattr("mcp_json_yaml_toml.services.outline.outline_in_python")

    assert outline([{"a": [1, 2]}], ("b",)) == expected


@pytest.mark.parametrize(
    "program",
    [
        pytest.param(Path("no such program"), id="this system has none"),
        pytest.param(Path(__file__), id="cannot run"),
        pytest.param(Path(sys.executable), id="fails"),
    ],
)
def test_python_answers_if_the_program_does_not(
    program: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(core, "CORE_PATH", program)

    assert outline([{"a": 1}]) == outline_in_python([{"a": 1}])


def test_an_answer_that_is_not_json_is_no_answer(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    monkeypatch.setattr(core, "CORE_PATH", Path(sys.executable))

    # Python runs what it reads from standard input
    assert core.run_core("-", "a string that prints nothing") is None

    assert "Python does the work" in caplog.text


def test_text_that_utf8_cannot_hold_is_left_to_python() -> None:
    lone_surrogate = json.loads(r'"\ud800"')

    assert core.run_core("outline", [[lone_surrogate], []]) is None
    assert outline([lone_surrogate]) == outline_in_python([lone_surrogate])
