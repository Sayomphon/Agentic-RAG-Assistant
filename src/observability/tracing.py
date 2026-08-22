"""Optional manual OpenTelemetry tracing with content-free attributes."""

from __future__ import annotations

import contextvars
import logging
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass
from typing import Any

from opentelemetry import trace
from opentelemetry.context import Context
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import (
    BatchSpanProcessor,
    SimpleSpanProcessor,
    SpanExporter,
)
from opentelemetry.sdk.trace.sampling import ParentBased, TraceIdRatioBased
from opentelemetry.trace import INVALID_SPAN, Span, Status, StatusCode, Tracer
from opentelemetry.trace.propagation.tracecontext import TraceContextTextMapPropagator

from src.observability.redaction import AttributeValue, sanitize_span_attributes

logger = logging.getLogger(__name__)

ALLOWED_SPAN_NAMES = frozenset(
    {
        "http.request",
        "rag.context_builder",
        "rag.embedding.query",
        "rag.feedback.submit",
        "rag.fusion.rrf",
        "rag.graph.direct_responder",
        "rag.graph.report_generator",
        "rag.graph.retriever",
        "rag.graph.rewriter",
        "rag.graph.router",
        "rag.ingestion.embedding",
        "rag.ingestion.job",
        "rag.ingestion.upsert",
        "rag.query",
        "rag.reranker",
        "rag.retrieval.enterprise",
        "rag.retrieval.lexical",
        "rag.vector_search",
    }
)


@dataclass(frozen=True)
class TraceSettings:
    """Validated settings for one process-local tracing runtime."""

    enabled: bool
    service_name: str
    service_version: str
    environment: str
    endpoint: str
    insecure: bool
    sample_ratio: float
    max_attribute_chars: int

    def __post_init__(self) -> None:
        if not all(
            value.strip()
            for value in (
                self.service_name,
                self.service_version,
                self.environment,
                self.endpoint,
            )
        ):
            raise ValueError("Tracing string settings must not be blank.")
        if not 0.0 <= self.sample_ratio <= 1.0:
            raise ValueError("sample_ratio must be between zero and one.")
        if self.max_attribute_chars <= 0:
            raise ValueError("max_attribute_chars must be greater than zero.")

    @classmethod
    def from_config(cls) -> TraceSettings:
        """Build settings from the central fail-fast configuration."""
        from src.config import (
            API_ENVIRONMENT,
            OTEL_ENABLED,
            OTEL_EXPORTER_OTLP_ENDPOINT,
            OTEL_EXPORTER_OTLP_INSECURE,
            OTEL_SERVICE_NAME,
            OTEL_SERVICE_VERSION,
            OTEL_TRACE_SAMPLE_RATIO,
            TELEMETRY_MAX_ATTRIBUTE_CHARS,
        )

        return cls(
            enabled=OTEL_ENABLED,
            service_name=OTEL_SERVICE_NAME,
            service_version=OTEL_SERVICE_VERSION,
            environment=API_ENVIRONMENT,
            endpoint=OTEL_EXPORTER_OTLP_ENDPOINT,
            insecure=OTEL_EXPORTER_OTLP_INSECURE,
            sample_ratio=OTEL_TRACE_SAMPLE_RATIO,
            max_attribute_chars=TELEMETRY_MAX_ATTRIBUTE_CHARS,
        )


class TracingRuntime:
    """Own an isolated tracer provider without changing global SDK state."""

    def __init__(
        self,
        settings: TraceSettings,
        *,
        exporter: SpanExporter | None = None,
        synchronous_export: bool = False,
    ) -> None:
        """Initialize no-op tracing or one explicit OTLP exporter.

        Args:
            settings: Validated runtime settings.
            exporter: Injectable exporter used by deterministic tests.
            synchronous_export: Use immediate export for deterministic tests.
        """
        self.settings = settings
        self._provider: TracerProvider | None = None
        if not settings.enabled:
            self._tracer = trace.NoOpTracerProvider().get_tracer(
                settings.service_name,
                settings.service_version,
            )
            return

        resolved_exporter = exporter
        if resolved_exporter is None:
            # The network-capable exporter is imported and created only after
            # an explicit enable flag, keeping offline keyword startup inert.
            from opentelemetry.exporter.otlp.proto.grpc.trace_exporter import (
                OTLPSpanExporter,
            )

            resolved_exporter = OTLPSpanExporter(
                endpoint=settings.endpoint,
                insecure=settings.insecure,
            )
        provider = TracerProvider(
            resource=Resource.create(
                {
                    "service.name": settings.service_name,
                    "service.version": settings.service_version,
                    "deployment.environment.name": settings.environment,
                }
            ),
            sampler=ParentBased(TraceIdRatioBased(settings.sample_ratio)),
        )
        processor = (
            SimpleSpanProcessor(resolved_exporter)
            if synchronous_export
            else BatchSpanProcessor(resolved_exporter)
        )
        provider.add_span_processor(processor)
        self._provider = provider
        self._tracer = provider.get_tracer(
            settings.service_name,
            settings.service_version,
        )

    @contextmanager
    def activate(self) -> Iterator[None]:
        """Make this runtime available to nested application components."""
        token = _current_runtime.set(self)
        try:
            yield
        finally:
            _current_runtime.reset(token)

    @contextmanager
    def span(
        self,
        name: str,
        *,
        attributes: dict[str, AttributeValue] | None = None,
        parent_context: Context | None = None,
    ) -> Iterator[Span]:
        """Create one reviewed span without automatic exception content.

        Args:
            name: Fixed span name from the instrumentation contract.
            attributes: Allowlisted, content-free attributes.
            parent_context: Optional extracted W3C parent context.

        Yields:
            The active span, or a no-op span when tracing is disabled.

        Raises:
            ValueError: If the span name or an attribute is not allowlisted.
        """
        if name not in ALLOWED_SPAN_NAMES:
            raise ValueError(f"Span name {name!r} is not allowlisted.")
        safe_attributes = sanitize_span_attributes(
            attributes,
            max_chars=self.settings.max_attribute_chars,
        )
        try:
            span_manager = self._tracer.start_as_current_span(
                name,
                context=parent_context,
                attributes=safe_attributes,
                record_exception=False,
                set_status_on_exception=False,
            )
        except Exception:
            logger.warning("Tracing span creation failed; continuing without a span.")
            yield INVALID_SPAN
            return
        try:
            active_span = span_manager.__enter__()
        except Exception:
            logger.warning("Tracing span activation failed; continuing without a span.")
            yield INVALID_SPAN
            return
        try:
            yield active_span
        except BaseException as exc:
            self.set_attributes(
                active_span,
                {"error.type": type(exc).__name__},
            )
            try:
                active_span.set_status(Status(StatusCode.ERROR))
            except Exception:
                logger.warning("Tracing status update failed; continuing request.")
            try:
                span_manager.__exit__(type(exc), exc, exc.__traceback__)
            except Exception:
                logger.warning("Tracing span close failed; preserving request failure.")
            raise
        else:
            try:
                span_manager.__exit__(None, None, None)
            except Exception:
                logger.warning("Tracing span close failed; request still succeeded.")

    def extract_parent(self, carrier: Mapping[str, str]) -> Context:
        """Extract only W3C Trace Context fields from request headers."""
        return TraceContextTextMapPropagator().extract(carrier=carrier)

    def set_attributes(
        self,
        span: Span,
        attributes: dict[str, AttributeValue],
    ) -> None:
        """Add validated attributes without letting telemetry faults affect work."""
        safe_attributes = sanitize_span_attributes(
            attributes,
            max_chars=self.settings.max_attribute_chars,
        )
        try:
            for name, value in safe_attributes.items():
                span.set_attribute(name, value)
        except Exception:
            logger.warning("Tracing attribute update failed; continuing request.")

    @staticmethod
    def trace_id(span: Span) -> str | None:
        """Return a lower-case W3C trace ID for a valid span context."""
        span_context = span.get_span_context()
        if not span_context.is_valid:
            return None
        return format(span_context.trace_id, "032x")

    def shutdown(self) -> None:
        """Flush and stop the owned provider when tracing is enabled."""
        if self._provider is not None:
            self._provider.shutdown()


_NOOP_SETTINGS = TraceSettings(
    enabled=False,
    service_name="enterprise-agentic-rag",
    service_version="noop",
    environment="development",
    endpoint="http://localhost:4317",
    insecure=True,
    sample_ratio=0.0,
    max_attribute_chars=256,
)
_NOOP_RUNTIME = TracingRuntime(_NOOP_SETTINGS)
_current_runtime: contextvars.ContextVar[TracingRuntime] = contextvars.ContextVar(
    "tracing_runtime",
    default=_NOOP_RUNTIME,
)


def current_tracing() -> TracingRuntime:
    """Return the explicitly activated runtime or the process-safe no-op."""
    return _current_runtime.get()


def record_token_usage(response: object, *, component: str) -> None:
    """Attach only validated numeric provider usage to trace and metrics."""
    usage = getattr(response, "usage_metadata", None)
    if not isinstance(usage, Mapping):
        return
    attributes: dict[str, AttributeValue] = {}
    for source_name, attribute_name in (
        ("input_tokens", "rag.input_tokens"),
        ("output_tokens", "rag.output_tokens"),
        ("total_tokens", "rag.total_tokens"),
    ):
        value = usage.get(source_name)
        if isinstance(value, int) and not isinstance(value, bool) and value >= 0:
            attributes[attribute_name] = value
    if attributes:
        current_tracing().set_attributes(trace.get_current_span(), attributes)
        from src.api.metrics import current_metrics

        metrics = current_metrics()
        if metrics is not None:
            numeric_usage = {}
            for attribute_name, direction in (
                ("rag.input_tokens", "input"),
                ("rag.output_tokens", "output"),
                ("rag.total_tokens", "total"),
            ):
                value = attributes.get(attribute_name)
                if isinstance(value, int) and not isinstance(value, bool):
                    numeric_usage[direction] = value
            metrics.record_provider_tokens(
                component=component,
                usage=numeric_usage,
            )
