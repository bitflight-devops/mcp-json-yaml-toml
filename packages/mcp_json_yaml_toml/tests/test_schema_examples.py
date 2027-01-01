"""Runs the examples that say which schema a file has."""

from __future__ import annotations

import json
from operator import itemgetter
from pathlib import Path
from typing import TYPE_CHECKING, Any

import httpx
import pytest

from mcp_json_yaml_toml.schemas import SchemaManager
from mcp_json_yaml_toml.server import data_schema

if TYPE_CHECKING:
    from pytest_mock import MockerFixture

pytestmark = pytest.mark.integration

EXAMPLES = json.loads(
    Path(__file__).with_name("schema_examples.json").read_text("utf-8")
)["examples"]


@pytest.mark.parametrize("example", EXAMPLES, ids=itemgetter("name"))
def test_validate_when_run_on_an_example_then_uses_the_expected_schema(
    example: dict[str, Any], tmp_path: Path, mocker: MockerFixture
) -> None:
    web = example.get("web", {})
    mocker.patch(
        "httpx.HTTPTransport.handle_request",
        side_effect=lambda request: (
            httpx.Response(200, json=web[str(request.url)])
            if str(request.url) in web
            else httpx.Response(404)
        ),
    )
    manager = SchemaManager(cache_dir=tmp_path / "cache")
    mocker.patch("mcp_json_yaml_toml.tools.schema.schema_manager", manager)
    repository = tmp_path / "repository"
    (repository / ".git").mkdir(parents=True)
    for name, content in example["files"].items():
        path = repository / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(content), "utf-8")

    result = data_schema("validate", str(repository / example["file"]))

    expected = example["expected"]
    schema = expected["schema"]
    url = schema if "://" in schema else (repository / schema).as_uri()
    assert (result["schema_check"], result["schema_info"]["url"]) == (
        expected["check"],
        url,
    )
    assert expected.get("says", "") in result.get("schema_message", "")
