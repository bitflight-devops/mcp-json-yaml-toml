from __future__ import annotations

import multiprocessing
import os
import shutil

import pytest

from mcp_json_yaml_toml.tests.fakes import require_fakes_to_run


def test_fake_when_code_never_calls_it_then_fails_and_names_it(
    request: pytest.FixtureRequest,
) -> None:
    with (
        pytest.MonkeyPatch.context() as patch,
        pytest.raises(pytest.fail.Exception, match=r"os\.replace"),
        require_fakes_to_run(patch, request.node.originalname),
    ):
        patch.setattr(os, "replace", lambda *_: None)


def test_fake_when_code_calls_it_then_passes(request: pytest.FixtureRequest) -> None:
    with (
        pytest.MonkeyPatch.context() as patch,
        require_fakes_to_run(patch, request.node.originalname),
    ):
        patch.setattr(shutil, "which", lambda name: f"/fake/{name}")

        assert shutil.which("yq") == "/fake/yq"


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
