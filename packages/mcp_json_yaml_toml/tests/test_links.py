from __future__ import annotations

import contextlib
from typing import TYPE_CHECKING

import pytest

from mcp_json_yaml_toml.tests.links import links_made, require_marker

if TYPE_CHECKING:
    from pathlib import Path


@pytest.mark.e2e
@pytest.mark.parametrize("make", ["symlink_to", "hardlink_to"])
def test_link_when_the_test_lacks_the_marker_then_fails(
    make: str, tmp_path: Path
) -> None:
    target = tmp_path / "target"
    target.touch()

    before = len(links_made)

    with contextlib.suppress(OSError):  # This account cannot create links
        getattr(tmp_path / "link", make)(target)

    with pytest.raises(pytest.fail.Exception, match=r"pytest\.mark\.e2e"):
        require_marker(links_made[before:], marked=False)


def test_link_when_pytest_makes_it_then_the_test_needs_no_marker(
    tmp_path_factory: pytest.TempPathFactory,
) -> None:
    before = len(links_made)

    tmp_path_factory.mktemp("folder")

    assert len(links_made) > before
