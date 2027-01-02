"""Benchmarks of a check whose schema comes from a shared catalog.

CI counts the work of the processor for the server and for the programs that it starts,
``jyt-core`` and Git. The time in the operating system and the time spent waiting are not in
the numbers. The web host and the Git host run on the same computer, so their work is.
"""

from __future__ import annotations

import threading
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

import pytest

from mcp_json_yaml_toml import downloads
from mcp_json_yaml_toml.schemas import git_files
from mcp_json_yaml_toml.server import data_schema
from mcp_json_yaml_toml.tests.test_git_files import (
    HOST,
    ORDERS,
    entry,
    extend,
    start_host,
    start_manager,
    validate,
)
from mcp_json_yaml_toml.tests.test_linked_schemas import SchemaServer
from mcp_json_yaml_toml.tests.test_schema_choice import write

if TYPE_CHECKING:
    from collections.abc import Callable, Generator
    from pathlib import Path

    from pytest_codspeed import BenchmarkFixture
    from pytest_mock import MockerFixture


@dataclass(frozen=True)
class FailingCatalog:
    """A shared catalog whose host answers that it does not have it.

    Attributes:
        times_asked: Counts the requests that the host got for it.
        answer: The part of the host's answer that a check repeats.
    """

    times_asked: Callable[[], int]
    answer: str


@pytest.fixture(autouse=True)
def computer(
    tmp_path: Path, mocker: MockerFixture, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Start with nothing saved, whatever this computer has."""
    start_manager(tmp_path, mocker)
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("no_proxy", "*")
    # The first download in each minute of the clock reads all certificates. That costs more
    # than ten times as much as the check, and would be in the numbers of some runs only
    monkeypatch.setattr(downloads, "KEEP_SECONDS", 1e9)
    # Git gets one second to tell the address of its host. Under simulation, that is hardly
    # enough, and the check would report the timeout instead of the answer of the host
    monkeypatch.setattr(git_files, "LOCAL_SECONDS", 30.0)


@pytest.fixture
def shop(tmp_path: Path) -> Path:
    """Make a repository with a file that names no schema."""
    shop = tmp_path / "shop"
    (shop / ".git").mkdir(parents=True)
    write(shop / "data/orders/a.json", '{"id": 7}')
    return shop


@pytest.fixture
def web() -> Generator[SchemaServer]:
    """Start a web host.

    Yields:
        The host. It has nothing until a test puts it there.
    """
    with SchemaServer() as web:
        threading.Thread(target=web.serve_forever, daemon=True).start()
        yield web
        web.shutdown()


@pytest.fixture(params=["web", "git"])
def failing_catalog(
    request: pytest.FixtureRequest,
    shop: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> FailingCatalog:
    """Let the shop use a catalog that its web host or Git host does not have."""
    if request.param == "web":
        web: SchemaServer = request.getfixturevalue("web")
        data_schema("add_catalog", name="acme", uri=web.address("/catalog.json"))
        return FailingCatalog(lambda: len(web.asked), "HTTP 404")
    host = start_host(tmp_path, monkeypatch)
    host.publish("orders", ORDERS, "v1")
    extend(shop, f"git+{HOST}/orders.git#v9")
    return FailingCatalog(
        lambda: host.was_asked_for("orders"), "couldn't find remote ref v9"
    )


def test_check_with_saved_catalog(
    benchmark: BenchmarkFixture, shop: Path, web: SchemaServer
) -> None:
    """Check a file when its schema and the catalog, which has 100 entries, are saved."""
    order = web.address("/order.json")
    others = [entry(f"{n}", web.address(f"/{n}"), f"data/{n}/*") for n in range(99)]
    web.schemas["/catalog.json"] = {
        "schemas": [*others, entry("Order", order, "data/orders/*")]
    }
    web.schemas["/order.json"] = {"properties": {"id": {"type": "string"}}}
    data_schema("add_catalog", name="acme", uri=web.address("/catalog.json"))
    validate(shop)

    result: dict[str, Any] = benchmark(validate, shop)

    assert result["schema_check"] == "invalid", result
    assert result["schema_info"]["url"] == order
    assert web.asked == ["/catalog.json", "/order.json"]


def test_check_after_catalog_failed(
    benchmark: BenchmarkFixture, shop: Path, failing_catalog: FailingCatalog
) -> None:
    """Check a file less than a minute after its catalog failed, without a new request."""
    validate(shop)

    result: dict[str, Any] = benchmark(validate, shop)

    assert failing_catalog.answer in result["schema_message"], result
    assert failing_catalog.times_asked() == 1


def test_first_check_after_refresh_when_catalog_fails_again(
    benchmark: BenchmarkFixture, shop: Path, failing_catalog: FailingCatalog
) -> None:
    """Check a file when a refresh lets the server ask for its failed catalog again.

    The refresh is not measured, and neither is the time to read the certificates.
    """
    validate(shop)
    asked_before: list[int] = []

    def refresh() -> None:
        data_schema("refresh")
        asked_before.append(failing_catalog.times_asked())

    result: dict[str, Any] = benchmark.pedantic(lambda: validate(shop), setup=refresh)

    assert failing_catalog.answer in result["schema_message"], result
    assert failing_catalog.times_asked() > asked_before[-1]
