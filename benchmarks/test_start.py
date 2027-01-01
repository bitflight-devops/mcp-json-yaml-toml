"""Benchmarks of the whole program, from its start to its end.

A commit hook pays the start of ``check`` on every run, and an agent waits once for the
start of the server. They import different modules.
"""

from __future__ import annotations

import json
import os
import subprocess
from dataclasses import asdict
from typing import TYPE_CHECKING

import pytest
from benchmarks.conftest import build_catalog

from mcp_json_yaml_toml.tests.mcp_protocol_client import server_command

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path

    from pytest_codspeed import BenchmarkFixture

INITIALIZE = {
    "jsonrpc": "2.0",
    "id": 1,
    "method": "initialize",
    "params": {
        "protocolVersion": "2025-06-18",
        "capabilities": {},
        "clientInfo": {"name": "benchmark", "version": "1"},
    },
}


@pytest.fixture
def run_program(tmp_path: Path) -> Callable[[list[str], str], str]:
    """Return a function that runs the program to its end and returns its output."""
    home = tmp_path / "home"
    saved_schemas = home / ".cache" / "mcp-json-yaml-toml" / "schemas"
    saved_schemas.mkdir(parents=True)
    # Without a saved catalog, the program downloads one
    (saved_schemas / "catalog.json").write_text(
        json.dumps({"schemas": asdict(build_catalog())["schemas"]}), encoding="utf-8"
    )
    (tmp_path / "demo.json").write_text('{"name": "demo"}\n', encoding="utf-8")
    # The flame graph gets the names of Python functions only with PYTHONPERFSUPPORT
    env = os.environ | {"HOME": str(home), "PYTHONPERFSUPPORT": "1"}
    # The server does not open its log file when it finds this variable
    env.pop("PYTEST_CURRENT_TEST", None)

    def run(arguments: list[str], text: str) -> str:
        return subprocess.run(
            [*server_command(), *arguments],
            cwd=tmp_path,
            env=env,
            input=text,
            capture_output=True,
            check=True,
            encoding="utf-8",
        ).stdout

    return run


def test_start_check(
    benchmark: BenchmarkFixture, run_program: Callable[[list[str], str], str]
) -> None:
    """Check one small file that has no schema."""
    output = benchmark(run_program, ["check", "demo.json"], "")
    assert output == "1 file: 1 without a schema.\n"


def test_start_server(
    benchmark: BenchmarkFixture, run_program: Callable[[list[str], str], str]
) -> None:
    """Start the server, answer the first request, and stop at the end of the input."""
    output = benchmark(run_program, [], json.dumps(INITIALIZE) + "\n")
    assert json.loads(output)["result"]["serverInfo"]["name"] == "mcp-json-yaml-toml"
