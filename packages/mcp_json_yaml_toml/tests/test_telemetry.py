"""Tests for OpenTelemetry integration."""

from __future__ import annotations

from contextlib import nullcontext
from unittest.mock import patch

import pytest
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter

from mcp_json_yaml_toml.backends.base import YQExecutionError
from mcp_json_yaml_toml.backends.yq_process import run_yq
from mcp_json_yaml_toml.telemetry import TRACER_NAME


def make_test_provider() -> tuple[TracerProvider, InMemorySpanExporter]:
    """Create a TracerProvider with an InMemorySpanExporter for testing."""
    exporter = InMemorySpanExporter()
    provider = TracerProvider()
    provider.add_span_processor(SimpleSpanProcessor(exporter))
    return provider, exporter


@pytest.mark.integration
@pytest.mark.parametrize(
    ("text", "returncode"), [("name: test\nvalue: 42\n", 0), ("a: [", 1)]
)
def test_run_yq_when_it_ends_then_its_span_has_the_expression_and_the_result(
    text: str, returncode: int
) -> None:
    provider, exporter = make_test_provider()

    with (
        patch(
            "mcp_json_yaml_toml.backends.yq_process.get_tracer",
            return_value=provider.get_tracer(TRACER_NAME),
        ),
        pytest.raises(YQExecutionError) if returncode else nullcontext(),
    ):
        run_yq("keys", text)

    [span] = exporter.get_finished_spans()
    assert span.name == "yq.execute"
    assert span.attributes == {"yq.expression": "keys", "yq.returncode": returncode}
