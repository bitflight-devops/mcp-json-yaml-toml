"""Benchmarks of the steps in Python.

CI measures these, and not the benchmarks of the tools in ``test_tools.py``, which need
``jyt-core``.
"""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING

from benchmarks.conftest import build_catalog

from mcp_json_yaml_toml.schemas.lookup import Step, decide
from mcp_json_yaml_toml.schemas.manager import catalog_schemas

if TYPE_CHECKING:
    from pytest_codspeed import BenchmarkFixture


def test_match_file_in_catalog(benchmark: BenchmarkFixture) -> None:
    """Find a file's schema in a catalog as large as Schema Store's in December 2026."""
    catalog = build_catalog()
    path = Path("/home/user/project/.github/workflows/test.yml")

    def match() -> list[str]:
        step = Step(catalog_schemas(path, catalog, "schemastore", named_by=""))
        return [schema.name for schema in decide([step]).chosen()]

    # The server compiles each glob once and then keeps it
    match()

    assert benchmark(match) == ["GitHub Workflow"]
