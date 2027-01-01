"""What replies say about the choice of a schema.

It is how a schema was found, why there is none, and how to choose one.
"""

from __future__ import annotations


def cut_middle(text: str, limit: int) -> str:
    """Cut the middle out of a long text."""
    half = limit // 2
    return text if len(text) <= limit else f"{text[:half]} [...] {text[-half:]}"
