"""A check that the fakes a test installs take part in it."""

from __future__ import annotations

import functools
import inspect
import multiprocessing
from contextlib import contextmanager
from typing import TYPE_CHECKING, Any, cast

import pytest

if TYPE_CHECKING:
    from collections.abc import Callable, Generator


def must_not_run(*_: object, **__: object) -> None:
    """Take the place of a function that the code must not call in this test."""
    pytest.fail("The code called a function that this test says it must not call.")


@contextmanager
def require_fakes_to_run(
    monkeypatch: pytest.MonkeyPatch, test_name: str
) -> Generator[None]:
    """Fail when a function that the test passes to monkeypatch.setattr never runs.

    Such a test passes whatever the code does with the thing it means to fake.
    Fakes from fixtures are not checked, because not every test needs them.
    """
    calls: list[tuple[str, Any]] = []
    install = cast("Callable[..., None]", monkeypatch.setattr)

    def install_and_watch(*args: Any, **kwargs: Any) -> None:
        arguments = (
            dict(zip(("target", "name", "value", "raising"), args, strict=False))
            | kwargs
        )
        # setattr("module.name", fake) has no value
        fake_key = "value" if "value" in arguments else "name"
        fake = arguments[fake_key]
        # inspect.stack() reads source files, which would call a fake os.stat
        frame = inspect.currentframe()
        caller = frame.f_back.f_code.co_name if frame and frame.f_back else ""
        if caller != test_name or not inspect.isfunction(fake) or fake is must_not_run:
            install(*args, **kwargs)
            return
        target = [arguments[key] for key in ("target", "name") if key != fake_key]
        name = ".".join(getattr(part, "__name__", str(part)) for part in target)
        # Shared memory, because a server that the test forks may make the call
        called = multiprocessing.RawValue("b", 0)
        calls.append((name, called))

        @functools.wraps(fake)
        def watched(*fake_args: Any, **fake_kwargs: Any) -> Any:
            called.value = 1
            return fake(*fake_args, **fake_kwargs)

        install(**arguments | {fake_key: watched})

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(monkeypatch, "setattr", install_and_watch)
        yield
    if not_called := [name for name, called in calls if not called.value]:
        pytest.fail(
            f"The code never called the fake for {', '.join(not_called)}, so it"
            " proves nothing. Patch the name that the code uses. If the code must not"
            " call it, patch in must_not_run from tests/fakes.py."
        )
