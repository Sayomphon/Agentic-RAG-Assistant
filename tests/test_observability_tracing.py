"""Tests for optional content-free OpenTelemetry tracing."""

from __future__ import annotations

import unittest
from unittest.mock import patch

from opentelemetry.sdk.trace.export.in_memory_span_exporter import (
    InMemorySpanExporter,
)

from src.graph import build_graph
from src.observability.tracing import (
    TraceSettings,
    TracingRuntime,
    current_tracing,
    record_token_usage,
)


def _settings(*, enabled: bool) -> TraceSettings:
    """Build deterministic test tracing settings."""
    return TraceSettings(
        enabled=enabled,
        service_name="agentic-rag-test",
        service_version="test-v1",
        environment="test",
        endpoint="http://127.0.0.1:4317",
        insecure=True,
        sample_ratio=1.0,
        max_attribute_chars=128,
    )


class TracingRuntimeTests(unittest.TestCase):
    def test_disabled_runtime_never_constructs_an_exporter(self) -> None:
        runtime = TracingRuntime(_settings(enabled=False))

        with runtime.span(
            "rag.query",
            attributes={"rag.retrieval_mode": "keyword"},
        ):
            pass

        self.assertIsNone(runtime._provider)

    def test_exported_span_contains_only_sanitized_attributes(self) -> None:
        exporter = InMemorySpanExporter()
        runtime = TracingRuntime(
            _settings(enabled=True),
            exporter=exporter,
            synchronous_export=True,
        )
        with runtime.span(
            "rag.query",
            attributes={
                "rag.retrieval_mode": "enterprise",
                "rag.reason_code": "Bearer abc.def.ghi",
            },
        ):
            pass

        spans = exporter.get_finished_spans()
        self.assertEqual(len(spans), 1)
        self.assertEqual(spans[0].name, "rag.query")
        self.assertNotIn("abc.def.ghi", str(spans[0].attributes))
        runtime.shutdown()

    def test_exception_exports_type_without_message_or_event(self) -> None:
        exporter = InMemorySpanExporter()
        runtime = TracingRuntime(
            _settings(enabled=True),
            exporter=exporter,
            synchronous_export=True,
        )

        with self.assertRaisesRegex(RuntimeError, "employee@example.com"):
            with runtime.span("rag.query"):
                raise RuntimeError("employee@example.com")

        span = exporter.get_finished_spans()[0]
        self.assertEqual(span.attributes["error.type"], "RuntimeError")
        self.assertEqual(span.events, ())
        runtime.shutdown()

    def test_runtime_activation_is_context_local_and_reversible(self) -> None:
        runtime = TracingRuntime(_settings(enabled=False))
        before = current_tracing()

        with runtime.activate():
            self.assertIs(current_tracing(), runtime)

        self.assertIs(current_tracing(), before)

    def test_unknown_span_or_attribute_is_rejected(self) -> None:
        runtime = TracingRuntime(_settings(enabled=False))
        with self.assertRaisesRegex(ValueError, "Span name"):
            with runtime.span("dynamic.user.input"):
                pass
        with self.assertRaisesRegex(ValueError, "not allowlisted"):
            with runtime.span("rag.query", attributes={"rag.query": "secret"}):
                pass

    def test_graph_nodes_are_children_of_the_query_span(self) -> None:
        exporter = InMemorySpanExporter()
        runtime = TracingRuntime(
            _settings(enabled=True),
            exporter=exporter,
            synchronous_export=True,
        )
        with (
            patch("src.graph.router_node", return_value={"route": "direct"}),
            patch(
                "src.graph.direct_responder_node",
                return_value={"report": "hello"},
            ),
        ):
            graph = build_graph()
        with runtime.activate():
            with runtime.span("rag.query") as parent:
                graph.invoke({"query": "hello", "snippets": [], "report": ""})

        spans = {span.name: span for span in exporter.get_finished_spans()}
        self.assertEqual(
            spans["rag.graph.router"].parent.span_id,
            parent.get_span_context().span_id,
        )
        self.assertEqual(
            spans["rag.graph.direct_responder"].parent.span_id,
            parent.get_span_context().span_id,
        )
        runtime.shutdown()

    def test_provider_usage_accepts_only_non_negative_integers(self) -> None:
        class _Response:
            usage_metadata = {
                "input_tokens": 11,
                "output_tokens": 7,
                "total_tokens": 18,
                "raw_prompt": "must never be exported",
            }

        exporter = InMemorySpanExporter()
        runtime = TracingRuntime(
            _settings(enabled=True),
            exporter=exporter,
            synchronous_export=True,
        )
        with runtime.activate():
            with runtime.span("rag.graph.router"):
                record_token_usage(_Response(), component="router")

        attributes = exporter.get_finished_spans()[0].attributes
        self.assertEqual(attributes["rag.total_tokens"], 18)
        self.assertNotIn("raw_prompt", str(attributes))
        runtime.shutdown()


if __name__ == "__main__":
    unittest.main()
