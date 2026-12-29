"""Tests for finding the pattern that continues unfinished text."""

from __future__ import annotations

import re

import pytest

from mcp_json_yaml_toml.lmql_constraints import ConstraintRegistry, RegexConstraint
from mcp_json_yaml_toml.regex_prefix import remaining_pattern


@pytest.mark.parametrize(
    ("name", "text"),
    [
        ("YQ_PATH", ".users[0].name"),
        ("YQ_PATH", ".data.items[*].id"),
        ("YQ_EXPRESSION", ".users[] | select(.active) | length"),
        ("KEY_PATH", "database.host_1"),
        ("KEY_PATH", """.files["a\\\\.\\u00e9"][-10].'b c'.d"""),
    ],
)
def test_remaining_pattern_when_text_is_cut_anywhere_then_matches_the_rest(
    name: str, text: str
) -> None:
    """Every start of a valid value can be continued to that value."""
    constraint = ConstraintRegistry.get(name)
    assert constraint is not None
    assert issubclass(constraint, RegexConstraint)

    for end in range(len(text) + 1):
        rest = remaining_pattern(constraint.PATTERN, text[:end])
        assert rest is not None, text[:end]
        assert re.fullmatch(rest, text[end:]), (text[:end], rest)


@pytest.mark.parametrize(
    ("pattern", "text", "expected"),
    [
        ("abc", "ab", "c"),
        ("abc", "abc", ""),
        ("abc", "b", None),
        ("a*b", "aa", "a*b"),
        ("a+b", "a", "a*b"),
        ("(ab)*c", "a", "b(ab)*c"),
        ("(a|ab)c", "a", "b?c"),
        ("ab|acd", "a", "b|cd"),
        ("(ab|acd)e", "a", "(b|cd)e"),
        ("(ab)?c", "a", "bc"),
        ("a(bc)?", "a", "(bc)?"),
        (r"\[\d+\]", "[1", r"\d*\]"),
        ("[^)]x", ")", None),
        (r"[\]a]b", "]", "b"),
        ("(a*)*b", "aaa", "a*(a*)*b"),
    ],
)
def test_remaining_pattern_when_text_is_consumed_then_returns_what_is_left(
    pattern: str, text: str, expected: str | None
) -> None:
    assert remaining_pattern(pattern, text) == expected


@pytest.mark.parametrize(
    "pattern",
    ["a{2}", "^a", "a$", ".", "(?:a)", "(a", "a)", "[a", "*a", "a\\", "a+?", "a**"],
)
def test_remaining_pattern_when_syntax_is_unsupported_then_raises(pattern: str) -> None:
    """A pattern is never silently misread."""
    with pytest.raises(ValueError, match="pattern"):
        remaining_pattern(pattern, "a")
