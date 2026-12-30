"""The check runs in a pytest of its own, with the shared conftest.py."""

from __future__ import annotations

import pytest

pytest_plugins = "pytester"
pytestmark = pytest.mark.e2e

MAKE_LINK = """
import contextlib
import pytest

def link(folder, make="symlink_to"):
    (folder / "target").touch()
    with contextlib.suppress(OSError):  # This account cannot create links
        getattr(folder / "link", make)(folder / "target")
"""

UNMARKED = {
    "symbolic": "def test_a(tmp_path): link(tmp_path)",
    "hard": "def test_a(tmp_path): link(tmp_path, 'hardlink_to')",
    "shared-fixture": """
@pytest.fixture(scope="module")
def shared(tmp_path_factory): link(tmp_path_factory.mktemp("shared"))

def test_a(shared): pass
""",
}


@pytest.fixture
def run(pytester: pytest.Pytester) -> pytest.Pytester:
    pytester.makeconftest("from mcp_json_yaml_toml.tests.conftest import *")
    pytester.makeini("[pytest]\nmarkers = e2e")
    return pytester


@pytest.mark.parametrize("test", UNMARKED.values(), ids=UNMARKED)
def test_link_when_the_test_lacks_the_marker_then_fails(
    test: str, run: pytest.Pytester
) -> None:
    run.makepyfile(MAKE_LINK + test)

    result = run.runpytest()

    result.assert_outcomes(passed=1, errors=1)
    result.stdout.fnmatch_lines("*Add @pytest.mark.e2e*")


@pytest.mark.parametrize(
    "test",
    [
        pytest.param(
            "@pytest.mark.e2e\ndef test_a(tmp_path): link(tmp_path)", id="marked"
        ),
        pytest.param(
            "def test_a(tmp_path_factory): tmp_path_factory.mktemp('a')",
            id="link-of-pytest",
        ),
    ],
)
def test_link_when_every_system_runs_it_or_pytest_makes_it_then_passes(
    test: str, run: pytest.Pytester
) -> None:
    run.makepyfile(MAKE_LINK + test)

    run.runpytest().assert_outcomes(passed=1)
