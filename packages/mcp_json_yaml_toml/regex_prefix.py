"""Work out which text can follow the start of a regex match.

``re`` can say whether text matches, but not whether unfinished text could still
match.

Supported syntax: literals, escapes, character classes, groups, ``|``, ``*``, ``+``
and ``?``. Other syntax raises ``ValueError``.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from functools import lru_cache

__all__ = ["remaining_pattern"]


@dataclass(frozen=True)
class Chars:
    pattern: str


@dataclass(frozen=True)
class Sequence:
    items: tuple[Node, ...] = ()


@dataclass(frozen=True)
class Choice:
    options: tuple[Node, ...]


@dataclass(frozen=True)
class ZeroOrMore:
    item: Node


Node = Chars | Sequence | Choice | ZeroOrMore

EMPTY = Sequence()
TOKEN = re.compile(r"\\.|\[\^?(?:\\.|[^\\\]])+\]|[^\\\[]", re.DOTALL)
UNSUPPORTED = frozenset("{}^$.*+?")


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
    node: Node | None = parse(pattern)
    for char in text:
        if node is None:
            return None
        node = consume(node, char)
    return None if node is None else to_pattern(node)


@lru_cache
def parse(pattern: str) -> Node:
    tokens = TOKEN.findall(pattern)
    if "".join(tokens) != pattern:
        raise ValueError(f"Unsupported pattern: {pattern}")
    tokens.reverse()
    node = parse_choice(tokens)
    if tokens:
        raise ValueError(f"Unbalanced parenthesis in pattern: {pattern}")
    return node


def parse_choice(tokens: list[str]) -> Node:
    options = [parse_sequence(tokens)]
    while tokens and tokens[-1] == "|":
        tokens.pop()
        options.append(parse_sequence(tokens))
    return choice(*options)


def parse_sequence(tokens: list[str]) -> Node:
    items: list[Node] = []
    while tokens and tokens[-1] not in {"|", ")"}:
        item = parse_item(tokens)
        if tokens and tokens[-1] in {"*", "+", "?"}:
            match tokens.pop():
                case "*":
                    item = ZeroOrMore(item)
                case "+":
                    item = sequence(item, ZeroOrMore(item))
                case _:
                    item = choice(item, EMPTY)
        items.append(item)
    return sequence(*items)


def parse_item(tokens: list[str]) -> Node:
    part = tokens.pop()
    if part == "(":
        node = parse_choice(tokens)
        if not tokens:
            raise ValueError("Missing closing parenthesis in pattern")
        tokens.pop()
        return node
    if part in UNSUPPORTED:
        raise ValueError(f"Unsupported syntax in pattern: {part}")
    return Chars(part)


def sequence(*nodes: Node) -> Node:
    items: list[Node] = []
    for node in nodes:
        items.extend(node.items if isinstance(node, Sequence) else [node])
    return items[0] if len(items) == 1 else Sequence(tuple(items))


def choice(*nodes: Node) -> Node:
    options: dict[Node, None] = {}
    for node in nodes:
        options.update(
            dict.fromkeys(node.options if isinstance(node, Choice) else [node])
        )
    return next(iter(options)) if len(options) == 1 else Choice(tuple(options))


def can_be_empty(node: Node) -> bool:
    match node:
        case Chars():
            return False
        case ZeroOrMore():
            return True
        case Sequence(items):
            return all(can_be_empty(item) for item in items)
        case Choice(options):
            return any(can_be_empty(option) for option in options)


def consume(node: Node, char: str) -> Node | None:
    match node:
        case Chars(pattern):
            return EMPTY if re.fullmatch(pattern, char) else None
        case ZeroOrMore(item):
            rest = consume(item, char)
            return None if rest is None else sequence(rest, node)
        case Choice(options):
            rests = [consume(option, char) for option in options]
        case Sequence(items):
            rests = []
            for index, item in enumerate(items):
                rest = consume(item, char)
                if rest is not None:
                    rests.append(sequence(rest, *items[index + 1 :]))
                if not can_be_empty(item):
                    break
    possible = [rest for rest in rests if rest is not None]
    return choice(*possible) if possible else None


def to_pattern(node: Node) -> str:
    match node:
        case Chars(pattern):
            return pattern
        case ZeroOrMore(item):
            return f"{to_group(item)}*"
        case Sequence(items):
            return "".join(
                f"({to_pattern(item)})"
                if isinstance(item, Choice) and EMPTY not in item.options
                else to_pattern(item)
                for item in items
            )
        case Choice(options):
            texts = [to_pattern(option) for option in options if option != EMPTY]
            if len(texts) == len(options):
                return "|".join(texts)
            return f"{to_group(choice(*(o for o in options if o != EMPTY)))}?"


def to_group(node: Node) -> str:
    text = to_pattern(node)
    return text if isinstance(node, Chars) else f"({text})"
