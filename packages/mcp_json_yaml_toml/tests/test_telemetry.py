"""Tests for OpenTelemetry integration."""

from __future__ import annotations

import json
from typing import TYPE_CHECKING
from unittest.mock import patch

import pytest
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter

from mcp_json_yaml_toml.backends.base import FormatType
from mcp_json_yaml_toml.telemetry import _TRACER_NAME

if TYPE_CHECKING:
    from pathlib import Path


def _make_test_provider() -> tuple[TracerProvider, InMemorySpanExporter]:
    """Create a TracerProvider with an InMemorySpanExporter for testing."""
    exporter = InMemorySpanExporter()
    provider = TracerProvider()
    provider.add_span_processor(SimpleSpanProcessor(exporter))
    return provider, exporter


class TestYqExecuteSpan:
    """Tests for custom yq.execute span emission."""

    @pytest.fixture
    def otel_capture(self) -> tuple[TracerProvider, InMemorySpanExporter]:
        """Create a test provider and the exporter that captures its spans."""
        return _make_test_provider()

    def test_execute_yq_when_json_query_then_emits_span(
        self, otel_capture: tuple[TracerProvider, InMemorySpanExporter], tmp_path: Path
    ) -> None:
        """execute_yq emits a 'yq.execute' span with expected attributes."""
        from mcp_json_yaml_toml.backends.yq import execute_yq

        provider, exporter = otel_capture
        test_tracer = provider.get_tracer(_TRACER_NAME)

        test_file = tmp_path / "test.json"
        test_file.write_text(json.dumps({"name": "test", "value": 42}))

        with patch(
            "mcp_json_yaml_toml.backends.yq_process.get_tracer",
            return_value=test_tracer,
        ):
            result = execute_yq(
                expression=".",
                input_file=str(test_file),
                input_format=FormatType.JSON,
                output_format=FormatType.JSON,
            )
        assert result.returncode == 0

        spans = exporter.get_finished_spans()
        yq_spans = [s for s in spans if s.name == "yq.execute"]
        assert len(yq_spans) == 1

        span = yq_spans[0]
        attrs = span.attributes
        assert attrs is not None
        assert attrs["yq.expression"] == "."
        assert attrs["yq.input_format"] == "json"
        assert attrs["yq.output_format"] == "json"
        assert attrs["yq.returncode"] == 0
        exporter.clear()

    def test_optimize_when_file_has_keys_then_spans_leave_them_out(
        self, otel_capture: tuple[TracerProvider, InMemorySpanExporter]
    ) -> None:
        """Traces may go to another service, so they must not hold a file's keys."""
        from mcp_json_yaml_toml.yaml_optimizer import optimize_yaml_file

        provider, exporter = otel_capture
        with patch(
            "mcp_json_yaml_toml.backends.yq_process.get_tracer",
            return_value=provider.get_tracer(_TRACER_NAME),
        ):
            optimized = optimize_yaml_file(
                "x: &x {q: 1}\ny: *x\nsecret1: [1, 2, 3]\nsecret2: [1, 2, 3]\n"
            )

        assert optimized is not None
        assert "secret2: *secret1" in optimized
        spans = [span.to_json() for span in exporter.get_finished_spans()]
        assert spans
        assert not [span for span in spans if "secret" in span]

    def test_execute_yq_when_yaml_input_then_records_correct_format(
        self, otel_capture: tuple[TracerProvider, InMemorySpanExporter], tmp_path: Path
    ) -> None:
        """execute_yq records correct format attributes for YAML input."""
        from mcp_json_yaml_toml.backends.yq import execute_yq

        provider, exporter = otel_capture
        test_tracer = provider.get_tracer(_TRACER_NAME)

        test_file = tmp_path / "test.yaml"
        test_file.write_text("name: hello\ncount: 5\n")

        with patch(
            "mcp_json_yaml_toml.backends.yq_process.get_tracer",
            return_value=test_tracer,
        ):
            result = execute_yq(
                expression=".name",
                input_file=str(test_file),
                input_format=FormatType.YAML,
                output_format=FormatType.JSON,
            )
        assert result.returncode == 0

        spans = exporter.get_finished_spans()
        yq_spans = [s for s in spans if s.name == "yq.execute"]
        assert len(yq_spans) == 1
        attrs = yq_spans[0].attributes
        assert attrs is not None
        assert attrs["yq.input_format"] == "yaml"
        exporter.clear()

    def test_execute_yq_when_error_then_still_emits_span(
        self, otel_capture: tuple[TracerProvider, InMemorySpanExporter], tmp_path: Path
    ) -> None:
        """execute_yq still emits span even when yq returns an error."""
        from mcp_json_yaml_toml.backends.base import YQExecutionError
        from mcp_json_yaml_toml.backends.yq import execute_yq

        provider, exporter = otel_capture
        test_tracer = provider.get_tracer(_TRACER_NAME)

        test_file = tmp_path / "bad.json"
        test_file.write_text("not valid json {{{")

        with (
            patch(
                "mcp_json_yaml_toml.backends.yq_process.get_tracer",
                return_value=test_tracer,
            ),
            pytest.raises(YQExecutionError),
        ):
            execute_yq(
                expression=".missing",
                input_file=str(test_file),
                input_format=FormatType.JSON,
                output_format=FormatType.JSON,
            )

        # returncode is set before the error is raised
        spans = exporter.get_finished_spans()
        yq_spans = [s for s in spans if s.name == "yq.execute"]
        assert len(yq_spans) == 1
        attrs = yq_spans[0].attributes
        assert attrs is not None
        assert attrs["yq.expression"] == ".missing"
        exporter.clear()
