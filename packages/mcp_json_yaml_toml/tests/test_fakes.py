from __future__ import annotations

import multiprocessing
import os
import shutil
from typing import Any

import pytest

from mcp_json_yaml_toml.tests.fakes import must_not_run, require_fakes_to_run


@pytest.mark.parametrize(
    ("args", "kwargs"),
    [
        ((os, "replace", lambda *_: None), {}),
        (("os.replace", lambda *_: None), {}),
        ((), {"target": os, "name": "replace", "value": lambda *_: None}),
    ],
    ids=["object", "dotted-name", "keywords"],
)
def test_fake_when_code_never_calls_it_then_fails_and_names_it(
    request: pytest.FixtureRequest, args: tuple[Any, ...], kwargs: dict[str, Any]
) -> None:
    with (
        pytest.MonkeyPatch.context() as patch,
        pytest.raises(pytest.fail.Exception, match=r"os\.replace"),
        require_fakes_to_run(patch, request.node.originalname),
    ):
        patch.setattr(*args, **kwargs)


def test_fake_when_another_replaces_it_unused_then_fails(
    request: pytest.FixtureRequest,
) -> None:
    with pytest.MonkeyPatch.context() as patch:
        check = require_fakes_to_run(patch, request.node.originalname)
        check.__enter__()
        patch.setattr(shutil, "which", lambda _: "first")
        patch.setattr(shutil, "which", lambda _: "second")
        shutil.which("yq")

        with pytest.raises(pytest.fail.Exception, match="which"):
            check.__exit__(None, None, None)


def test_fake_when_only_the_check_could_call_it_then_fails(
    request: pytest.FixtureRequest,
) -> None:
    """Installing a fake must not call an earlier one, such as a fake os.stat."""
    stat = os.stat

    def fake_stat(*args: Any, **options: Any) -> os.stat_result:
        return stat(*args, **options)

    with pytest.MonkeyPatch.context() as patch:
        check = require_fakes_to_run(patch, request.node.originalname)
        check.__enter__()
        patch.setattr(os, "stat", fake_stat)
        patch.setattr(shutil, "which", lambda _: None)
        patch.undo()

        with pytest.raises(pytest.fail.Exception, match=r"os\.stat"):
            check.__exit__(None, None, None)


def test_fake_when_code_calls_it_then_passes(request: pytest.FixtureRequest) -> None:
    with (
        pytest.MonkeyPatch.context() as patch,
        require_fakes_to_run(patch, request.node.originalname),
    ):
        patch.setattr(shutil, "which", lambda name: f"/fake/{name}")

        assert shutil.which("yq") == "/fake/yq"


def test_must_not_run_when_code_never_calls_it_then_passes(
    request: pytest.FixtureRequest,
) -> None:
    with (
        pytest.MonkeyPatch.context() as patch,
        require_fakes_to_run(patch, request.node.originalname),
    ):
        patch.setattr(os, "replace", must_not_run)


def test_must_not_run_when_code_calls_it_then_fails(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(shutil, "which", must_not_run)

    with pytest.raises(pytest.fail.Exception, match="must not call"):
        shutil.which("yq")


def test_fake_when_a_fixture_installs_it_then_may_stay_unused(
    request: pytest.FixtureRequest,
) -> None:
    def fixture(patch: pytest.MonkeyPatch) -> None:
        patch.setattr(os, "replace", lambda *_: None)

    with (
        pytest.MonkeyPatch.context() as patch,
        require_fakes_to_run(patch, request.node.originalname),
    ):
        fixture(patch)


def test_fake_when_another_process_calls_it_then_passes(
    request: pytest.FixtureRequest,
) -> None:
    with (
        pytest.MonkeyPatch.context() as patch,
        require_fakes_to_run(patch, request.node.originalname),
    ):
        patch.setattr(shutil, "which", lambda _: None)

        process = multiprocessing.get_context("fork").Process(
            target=lambda: shutil.which("yq")
        )
        process.start()
        process.join()
