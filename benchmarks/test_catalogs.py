"""Benchmarks of a check that uses a shared catalog or a catalog that the user added.

The shared catalog is in Git, and the added one on the web.

CI counts the work of the processor for the server and for the programs that it starts,
``jyt-core`` and Git. The time in the operating system and the time spent waiting are not in
the numbers. The web host and the Git host run on the same computer, so the numbers include
their work.
"""

from __future__ import annotations

import json
from typing import TYPE_CHECKING, Any, Protocol

import pytest

from mcp_json_yaml_toml import downloads
from mcp_json_yaml_toml.programs import REPOSITORY_VARIABLES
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
from mcp_json_yaml_toml.tests.test_linked_schemas import start_web_host
from mcp_json_yaml_toml.tests.test_schema_choice import write

if TYPE_CHECKING:
    from collections.abc import Generator
    from pathlib import Path

    from pytest_codspeed import BenchmarkFixture
    from pytest_mock import MockerFixture

    from mcp_json_yaml_toml.tests.test_git_files import GitHost
    from mcp_json_yaml_toml.tests.test_linked_schemas import SchemaServer


def build_shop_catalog(order: str) -> dict[str, Any]:
    """Build a catalog with 100 entries. The last one is for the file of the shop.

    Args:
        order: The address of the schema for that file.
    """
    others = [
        entry(f"{n}", order.replace("order", f"{n}"), f"data/{n}/*") for n in range(99)
    ]
    return {"schemas": [*others, entry("Order", order, "data/orders/*")]}


class ShopCatalog(Protocol):
    """A catalog that the shop uses. At first, its host does not have what the shop asks for.

    Attributes:
        refusal: What a check says after the host did not have what the shop asks for.
    """

    refusal: str

    def publish(self) -> str:
        """Put what the shop asks for on the host, and return the address of the shop's schema."""

    def times_asked(self) -> int:
        """Count the requests that the host got."""


class AddedCatalog:
    """A catalog on the web that the user added."""

    refusal = "HTTP 404"

    def __init__(self, web: SchemaServer) -> None:
        """Add the catalog."""
        self.web = web
        data_schema("add_catalog", name="acme", uri=web.address("/catalog.json"))

    def publish(self) -> str:
        """Put the catalog on the host, and return the address of the shop's schema."""
        order = self.web.address("/order.json")
        self.web.schemas["/catalog.json"] = build_shop_catalog(order)
        self.web.schemas["/order.json"] = {"properties": {"id": {"type": "string"}}}
        return order

    def times_asked(self) -> int:
        """Count the requests that the host got."""
        return len(self.web.asked)


class SharedCatalog:
    """A catalog in Git that the shop extends. At first, its host does not have the tag."""

    refusal = "couldn't find remote ref v9"

    def __init__(self, host: GitHost, shop: Path) -> None:
        """Name the catalog in the side file of the shop."""
        self.host = host
        host.publish("orders", ORDERS, "v1")
        extend(shop, f"git+{HOST}/orders.git#v9")

    def publish(self) -> str:
        """Put the tag on the host, and return the address of the shop's schema."""
        catalog = build_shop_catalog("../contracts/order.schema.json")
        files = {".schemas/catalog.json": json.dumps(catalog)}
        commit = self.host.publish("orders", files, "v9")
        return f"git+{HOST}/orders.git#{commit}:contracts/order.schema.json"

    def times_asked(self) -> int:
        """Count the times that the host was asked to send something."""
        return self.host.was_asked_for("orders")


@pytest.fixture(autouse=True)
def nothing_saved(
    tmp_path: Path, mocker: MockerFixture, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Start a server with nothing saved, and change the settings that a result could depend on."""
    # In a Git hook, these name the repository of the hook, and a benchmark could write into it
    for name in REPOSITORY_VARIABLES:
        monkeypatch.delenv(name, raising=False)
    start_manager(tmp_path, mocker)
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("no_proxy", "*")
    # The first download in each minute of the clock reads all certificates. That costs
    # several times as much as the check, and would be in the numbers of some runs only
    monkeypatch.setattr(downloads, "KEEP_SECONDS", 1e9)
    # After a refusal, Git gets one second to tell the address of its host. In simulations on
    # one computer, it took up to 0.7 seconds. If a second is not enough, the check says that
    # the host took too long, and not what it answered
    monkeypatch.setattr(git_files, "LOCAL_SECONDS", 30.0)


@pytest.fixture
def shop(tmp_path: Path) -> Path:
    """Make a repository with a file that names no schema."""
    shop = tmp_path / "shop"
    (shop / ".git").mkdir(parents=True)
    write(shop / "data/orders/a.json", '{"id": 7}')
    return shop


@pytest.fixture(params=["added-web", "shared-git"])
def catalog(
    request: pytest.FixtureRequest,
    shop: Path,
    tmp_path: Path,
    mocker: MockerFixture,
    monkeypatch: pytest.MonkeyPatch,
) -> Generator[ShopCatalog]:
    """Let the shop use a catalog, and start a host for it.

    Yields:
        The catalog. No check has asked for it yet.
    """
    if request.param == "shared-git":
        yield SharedCatalog(start_host(tmp_path, monkeypatch), shop)
        return
    with start_web_host() as web:
        added = AddedCatalog(web)
        # The server asked the host when the catalog was added, and a check can repeat that
        # answer without reading the catalog. A server that starts now has to ask the host itself
        start_manager(tmp_path, mocker)
        yield added


def test_check_with_saved_catalog(
    benchmark: BenchmarkFixture, shop: Path, catalog: ShopCatalog
) -> None:
    """Check a file when the catalog and the schema that it names are saved."""
    schema = catalog.publish()
    validate(shop)
    asked_before = catalog.times_asked()

    result: dict[str, Any] = benchmark(validate, shop)

    assert result["schema_check"] == "invalid", result
    assert result["schema_info"]["url"] == schema
    assert catalog.times_asked() == asked_before


def test_check_after_catalog_failed(
    benchmark: BenchmarkFixture, shop: Path, catalog: ShopCatalog
) -> None:
    """Check a file less than a minute after its catalog failed, without a new request."""
    validate(shop)
    asked_before = catalog.times_asked()

    result: dict[str, Any] = benchmark(validate, shop)

    assert catalog.refusal in result["schema_message"], result
    assert catalog.times_asked() == asked_before


def test_first_check_after_refresh_when_catalog_fails_again(
    benchmark: BenchmarkFixture, shop: Path, catalog: ShopCatalog
) -> None:
    """Check a file when a refresh lets the server ask for its failed catalog again.

    The refresh is not measured, and neither is the time to read the certificates.
    """
    validate(shop)
    asked_before: list[int] = []

    def refresh() -> None:
        data_schema("refresh")
        asked_before.append(catalog.times_asked())

    result: dict[str, Any] = benchmark.pedantic(lambda: validate(shop), setup=refresh)

    assert catalog.refusal in result["schema_message"], result
    assert catalog.times_asked() > asked_before[-1]
