"""The error for a request that cannot be met."""

from __future__ import annotations


class InputError(Exception):
    """The input does not allow what was asked. The text says why, to whoever asked."""
