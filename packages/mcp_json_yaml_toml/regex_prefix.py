"""Work out which text can follow the start of a regex match.

``re`` can say whether text matches, but not whether unfinished text could still
match. This module reads a pattern into a small tree and consumes the text one
character at a time. What is left of the tree is the pattern for the rest.

Supported syntax: literals, escapes, character classes, groups, ``|``, ``*``, ``+``
and ``?``. Other syntax raises ``ValueError``.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from functools import lru_cache

__all__ = ["remaining_pattern"]


@dataclass(frozen=True)
class _Chars:
    r"""One character that matches a pattern such as ``a``, ``\d`` or ``[a-z]``."""

    pattern: str


@dataclass(frozen=True)
class _Sequence:
    """Nodes that match one after the other. Without items, it matches no text."""

    items: tuple[_Node, ...] = ()


@dataclass(frozen=True)
class _Choice:
    """Two or more different nodes, of which one matches."""

    options: tuple[_Node, ...]


@dataclass(frozen=True)
class _Repeat:
    """A node that matches any number of times, including zero."""

    item: _Node


_Node = _Chars | _Sequence | _Choice | _Repeat

_NOTHING = _Sequence()
_TOKEN = re.compile(r"\\.|\[\^?(?:\\.|[^\\\]])+\]|[^\\\[]", re.DOTALL)
_UNSUPPORTED = frozenset("{}^$.*+?")


def remaining_pattern(pattern: str, text: str) -> str | None:
    """Get the pattern that must match whatever is added to the text.

    Args:
        pattern: The pattern that the finished text must match.
        text: The start of the text.

    Returns:
        The pattern for the rest, or None if no continuation can match.

    Raises:
        ValueError: If the pattern uses unsupported syntax.
    """
    node: _Node | None = _parse(pattern)
    for char in text:
        if node is None:
            return None
        node = _consume(node, char)
    return None if node is None else _to_pattern(node)


@lru_cache
def _parse(pattern: str) -> _Node:
    """Read a pattern into a tree."""
    tokens = _TOKEN.findall(pattern)
    if "".join(tokens) != pattern:
        raise ValueError(f"Unsupported pattern: {pattern}")
    tokens.reverse()
    node = _parse_choice(tokens)
    if tokens:
        raise ValueError(f"Unbalanced parenthesis in pattern: {pattern}")
    return node


def _parse_choice(tokens: list[str]) -> _Node:
    """Read alternatives up to a closing parenthesis or the end."""
    options = [_parse_sequence(tokens)]
    while tokens and tokens[-1] == "|":
        tokens.pop()
        options.append(_parse_sequence(tokens))
    return _choice(*options)


def _parse_sequence(tokens: list[str]) -> _Node:
    """Read items up to ``|``, a closing parenthesis or the end."""
    items: list[_Node] = []
    while tokens and tokens[-1] not in {"|", ")"}:
        item = _parse_item(tokens)
        while tokens and tokens[-1] in {"*", "+", "?"}:
            match tokens.pop():
                case "*":
                    item = _Repeat(item)
                case "+":
                    item = _sequence(item, _Repeat(item))
                case _:
                    item = _choice(item, _NOTHING)
        items.append(item)
    return _sequence(*items)


def _parse_item(tokens: list[str]) -> _Node:
    """Read one group or character."""
    part = tokens.pop()
    if part == "(":
        node = _parse_choice(tokens)
        if not tokens:
            raise ValueError("Missing closing parenthesis in pattern")
        tokens.pop()
        return node
    if part in _UNSUPPORTED:
        raise ValueError(f"Unsupported syntax in pattern: {part}")
    return _Chars(part)


def _sequence(*nodes: _Node) -> _Node:
    """Join nodes, without nesting sequences."""
    items: list[_Node] = []
    for node in nodes:
        items.extend(node.items if isinstance(node, _Sequence) else [node])
    return items[0] if len(items) == 1 else _Sequence(tuple(items))


def _choice(*nodes: _Node) -> _Node:
    """Combine alternatives, without nesting or repeating any."""
    options: dict[_Node, None] = {}
    for node in nodes:
        options.update(
            dict.fromkeys(node.options if isinstance(node, _Choice) else [node])
        )
    return next(iter(options)) if len(options) == 1 else _Choice(tuple(options))


def _can_be_empty(node: _Node) -> bool:
    """Tell whether a node matches no text."""
    match node:
        case _Chars():
            return False
        case _Repeat():
            return True
        case _Sequence(items):
            return all(_can_be_empty(item) for item in items)
        case _Choice(options):
            return any(_can_be_empty(option) for option in options)


def _consume(node: _Node, char: str) -> _Node | None:
    """Get what must follow a character, or None if the node cannot start with it."""
    match node:
        case _Chars(pattern):
            return _NOTHING if re.fullmatch(pattern, char) else None
        case _Repeat(item):
            rest = _consume(item, char)
            return None if rest is None else _sequence(rest, node)
        case _Choice(options):
            rests = [_consume(option, char) for option in options]
        case _Sequence(items):
            rests = []
            for index, item in enumerate(items):
                rest = _consume(item, char)
                if rest is not None:
                    rests.append(_sequence(rest, *items[index + 1 :]))
                if not _can_be_empty(item):
                    break
    possible = [rest for rest in rests if rest is not None]
    return _choice(*possible) if possible else None


def _to_pattern(node: _Node) -> str:
    """Write a tree as a pattern."""
    match node:
        case _Chars(pattern):
            return pattern
        case _Repeat(item):
            return f"{_to_group(item)}*"
        case _Sequence(items):
            return "".join(
                f"({_to_pattern(item)})"
                if isinstance(item, _Choice) and _NOTHING not in item.options
                else _to_pattern(item)
                for item in items
            )
        case _Choice(options):
            texts = [_to_pattern(option) for option in options if option != _NOTHING]
            if len(texts) == len(options):
                return "|".join(texts)
            return f"{_to_group(_choice(*(o for o in options if o != _NOTHING)))}?"


def _to_group(node: _Node) -> str:
    """Write a node so that a following ``*`` or ``?`` applies to all of it."""
    text = _to_pattern(node)
    return text if isinstance(node, _Chars) else f"({text})"
