"""Bounded content-free metrics registry for the enterprise API runtime."""

from __future__ import annotations

import contextvars
import math
import threading
from collections import Counter
from collections.abc import Iterator, Mapping
from contextlib import contextmanager

_current_metrics: contextvars.ContextVar[RuntimeMetrics | None] = (
    contextvars.ContextVar("runtime_metrics", default=None)
)


class RuntimeMetrics:
    """Thread-safe metrics whose complete series cardinality is code-bounded."""

    _KNOWN_COUNTERS = (
        "requests_total",
        "errors_total",
        "rate_limited_total",
        "timeouts_total",
        "circuit_rejected_total",
        "ingestion_submitted_total",
        "ingestion_succeeded_total",
        "ingestion_failed_total",
    )
    _COUNTER_LABELS = {
        "query_results_total": ("route", "mode", "outcome", "fallback"),
        "retrieval_results_total": ("mode", "outcome"),
        "reranker_events_total": ("outcome",),
        "guardrail_decisions_total": ("decision", "reason"),
        "security_events_total": ("event",),
        "provider_tokens_total": ("direction", "component"),
        "ingestion_documents_total": ("outcome",),
    }
    _HISTOGRAM_LABELS = {
        "query_duration_ms": ("route", "mode"),
        "retrieval_duration_ms": ("component", "mode"),
        "ingestion_duration_ms": ("status",),
    }
    _HISTOGRAM_BUCKETS = {
        "query_duration_ms": (
            50.0,
            100.0,
            250.0,
            500.0,
            1_000.0,
            2_500.0,
            5_000.0,
            15_000.0,
            60_000.0,
        ),
        "retrieval_duration_ms": (
            5.0,
            10.0,
            25.0,
            50.0,
            100.0,
            250.0,
            500.0,
            1_000.0,
            5_000.0,
        ),
        "ingestion_duration_ms": (
            100.0,
            500.0,
            1_000.0,
            5_000.0,
            15_000.0,
            60_000.0,
            300_000.0,
        ),
    }
    _LABEL_VALUES = {
        "route": frozenset({"direct", "kb_query", "unknown"}),
        "mode": frozenset(
            {
                "keyword",
                "semantic",
                "semantic_local",
                "hybrid",
                "hybrid_local",
                "qdrant",
                "enterprise",
            }
        ),
        "outcome": frozenset(
            {
                "succeeded",
                "found",
                "not_found",
                "error",
                "timeout",
                "rejected",
                "fallback",
                "new",
                "changed",
                "unchanged",
                "deleted",
            }
        ),
        "fallback": frozenset({"none", "keyword", "fusion_order"}),
        "component": frozenset(
            {
                "query",
                "router",
                "retrieval_llm",
                "rewriter",
                "generator",
                "enterprise",
                "lexical",
                "embedding",
                "vector",
                "fusion",
                "reranker",
                "context",
                "ingestion_embedding",
            }
        ),
        "decision": frozenset(
            {"ANSWER", "SAFE_PARTIAL", "NOT_FOUND", "unknown"}
        ),
        "reason": frozenset(
            {
                "none",
                "EMPTY_ANSWER",
                "INVALID_CONTEXT_HEADER",
                "UNKNOWN_CITATION_TITLE",
                "UNCITED_FACTUAL_UNIT",
                "UNSUPPORTED_HIGH_RISK_CLAIM",
                "NOT_FOUND_WITH_SUFFICIENT_EVIDENCE",
                "ANSWER_TOO_LONG",
                "UNSAFE_REPAIR_CLAIM_DROPPED",
                "CITATION_REPAIR_FAILED",
                "ANSWER_FAIL_CLOSED",
                "unknown",
            }
        ),
        "event": frozenset(
            {
                "authentication_required",
                "mode_rejected",
                "resource_limit",
                "rate_limited",
                "tenant_budget",
                "circuit_open",
            }
        ),
        "direction": frozenset({"input", "output", "total"}),
        "status": frozenset({"succeeded", "failed", "dry_run"}),
    }

    def __init__(self) -> None:
        """Initialize all fixed counters, histograms and the in-flight gauge."""
        self._lock = threading.Lock()
        self._counters: Counter[str] = Counter(
            {name: 0 for name in self._KNOWN_COUNTERS}
        )
        self._labeled_counters: Counter[tuple[str, tuple[str, ...]]] = Counter()
        self._histogram_counts: Counter[
            tuple[str, tuple[str, ...], float]
        ] = Counter()
        self._histogram_totals: Counter[tuple[str, tuple[str, ...]]] = Counter()
        self._histogram_sums: dict[tuple[str, tuple[str, ...]], float] = {}
        self._in_flight = 0

    @contextmanager
    def activate(self) -> Iterator[None]:
        """Expose this registry to nested provider/component adapters."""
        token = _current_metrics.set(self)
        try:
            yield
        finally:
            _current_metrics.reset(token)

    def increment(self, name: str) -> None:
        """Increment one legacy allowlisted counter.

        Args:
            name: Fixed metric name from the Phase 3 runtime contract.

        Raises:
            ValueError: If a caller attempts to create an unbounded metric name.
        """
        if name not in self._KNOWN_COUNTERS:
            raise ValueError("Metric name is not allowlisted.")
        with self._lock:
            self._counters[name] += 1

    def increment_labeled(
        self,
        name: str,
        labels: Mapping[str, str],
        *,
        amount: int = 1,
    ) -> None:
        """Increment one declared counter using finite label values."""
        if amount < 0:
            raise ValueError("Counter amount must not be negative.")
        values = self._validated_labels(name, labels, self._COUNTER_LABELS)
        with self._lock:
            self._labeled_counters[(name, values)] += amount

    def observe(
        self,
        name: str,
        value: float,
        labels: Mapping[str, str],
    ) -> None:
        """Record one finite non-negative value in a declared histogram."""
        numeric = float(value)
        if not math.isfinite(numeric) or numeric < 0:
            raise ValueError("Histogram values must be finite and non-negative.")
        values = self._validated_labels(name, labels, self._HISTOGRAM_LABELS)
        with self._lock:
            for bucket in self._HISTOGRAM_BUCKETS[name]:
                if numeric <= bucket:
                    self._histogram_counts[(name, values, bucket)] += 1
            key = (name, values)
            self._histogram_totals[key] += 1
            self._histogram_sums[key] = self._histogram_sums.get(key, 0.0) + numeric

    def observe_query(
        self,
        *,
        route: str,
        mode: str,
        outcome: str,
        fallback: str,
        duration_ms: float,
    ) -> None:
        """Record one query result and its end-to-end application duration."""
        self.increment_labeled(
            "query_results_total",
            {
                "route": route,
                "mode": mode,
                "outcome": outcome,
                "fallback": fallback,
            },
        )
        self.observe(
            "query_duration_ms",
            duration_ms,
            {"route": route, "mode": mode},
        )

    def observe_guardrail(self, decision: str, reasons: tuple[str, ...]) -> None:
        """Record a bounded answer decision and its stable reason codes."""
        normalized_decision = (
            decision
            if decision in self._LABEL_VALUES["decision"]
            else "unknown"
        )
        normalized_reasons = tuple(
            reason if reason in self._LABEL_VALUES["reason"] else "unknown"
            for reason in reasons
        ) or ("none",)
        for reason in normalized_reasons:
            self.increment_labeled(
                "guardrail_decisions_total",
                {"decision": normalized_decision, "reason": reason},
            )

    def observe_retrieval(self, *, mode: str, outcome: str) -> None:
        """Record one bounded retrieval result."""
        self.increment_labeled(
            "retrieval_results_total",
            {"mode": mode, "outcome": outcome},
        )

    def observe_retrieval_component(
        self,
        *,
        component: str,
        mode: str,
        duration_ms: float,
    ) -> None:
        """Record one measured retrieval component duration."""
        self.observe(
            "retrieval_duration_ms",
            duration_ms,
            {"component": component, "mode": mode},
        )

    def record_provider_tokens(
        self,
        *,
        component: str,
        usage: Mapping[str, int],
    ) -> None:
        """Add validated numeric token counts without provider payload content."""
        for direction in ("input", "output", "total"):
            value = usage.get(direction)
            if isinstance(value, int) and not isinstance(value, bool) and value >= 0:
                self.increment_labeled(
                    "provider_tokens_total",
                    {"direction": direction, "component": component},
                    amount=value,
                )

    def record_security(self, event: str) -> None:
        """Record one stable security-boundary outcome."""
        self.increment_labeled("security_events_total", {"event": event})

    def request_started(self) -> None:
        """Record a request and increase the in-flight gauge."""
        with self._lock:
            self._counters["requests_total"] += 1
            self._in_flight += 1

    def request_finished(self) -> None:
        """Decrease the in-flight gauge without allowing a negative value."""
        with self._lock:
            self._in_flight = max(0, self._in_flight - 1)

    def snapshot(self) -> dict[str, int]:
        """Return the detached Phase 3-compatible metric snapshot."""
        with self._lock:
            return {**self._counters, "in_flight": self._in_flight}

    def render_prometheus(self, *, circuit_state: str) -> str:
        """Render deterministic Prometheus exposition without identity labels."""
        with self._lock:
            snapshot = {**self._counters, "in_flight": self._in_flight}
            labeled = dict(self._labeled_counters)
            histogram_counts = dict(self._histogram_counts)
            histogram_totals = dict(self._histogram_totals)
            histogram_sums = dict(self._histogram_sums)
        lines = [
            "# HELP agentic_rag_api_up Whether the API process is serving.",
            "# TYPE agentic_rag_api_up gauge",
            "agentic_rag_api_up 1",
        ]
        for name in self._KNOWN_COUNTERS:
            metric = f"agentic_rag_api_{name}"
            lines.extend([f"# TYPE {metric} counter", f"{metric} {snapshot[name]}"])
        for name, label_names in self._COUNTER_LABELS.items():
            metric = f"agentic_rag_{name}"
            lines.append(f"# TYPE {metric} counter")
            for (stored_name, values), count in sorted(labeled.items()):
                if stored_name == name:
                    lines.append(
                        f"{metric}{self._render_labels(label_names, values)} {count}"
                    )
        for name, label_names in self._HISTOGRAM_LABELS.items():
            metric = f"agentic_rag_{name}"
            lines.append(f"# TYPE {metric} histogram")
            keys = sorted(key for key in histogram_totals if key[0] == name)
            for _, values in keys:
                for bucket in self._HISTOGRAM_BUCKETS[name]:
                    bucket_labels = (*values, self._format_number(bucket))
                    count = histogram_counts.get((name, values, bucket), 0)
                    lines.append(
                        f"{metric}_bucket"
                        f"{self._render_labels((*label_names, 'le'), bucket_labels)} "
                        f"{count}"
                    )
                total = histogram_totals[(name, values)]
                infinity_labels = (*values, "+Inf")
                lines.append(
                    f"{metric}_bucket"
                    f"{self._render_labels((*label_names, 'le'), infinity_labels)} "
                    f"{total}"
                )
                labels = self._render_labels(label_names, values)
                lines.append(
                    f"{metric}_sum{labels} "
                    f"{self._format_number(histogram_sums[(name, values)])}"
                )
                lines.append(f"{metric}_count{labels} {total}")
        lines.extend(
            [
                "# TYPE agentic_rag_api_in_flight gauge",
                f"agentic_rag_api_in_flight {snapshot['in_flight']}",
                "# TYPE agentic_rag_api_circuit_open gauge",
                "agentic_rag_api_circuit_open "
                + ("1" if circuit_state == "open" else "0"),
            ]
        )
        return "\n".join(lines) + "\n"

    @classmethod
    def _validated_labels(
        cls,
        name: str,
        labels: Mapping[str, str],
        schema: Mapping[str, tuple[str, ...]],
    ) -> tuple[str, ...]:
        """Return ordered label values after exact schema validation."""
        expected = schema.get(name)
        if expected is None:
            raise ValueError("Metric name is not allowlisted.")
        if set(labels) != set(expected):
            raise ValueError("Metric labels do not match the declared schema.")
        values = tuple(labels[label] for label in expected)
        for label, value in zip(expected, values):
            if value not in cls._LABEL_VALUES[label]:
                raise ValueError(f"Metric label value for {label!r} is not allowlisted.")
        return values

    @staticmethod
    def _render_labels(names: tuple[str, ...], values: tuple[str, ...]) -> str:
        """Render already-validated labels in declaration order."""
        if not names:
            return ""
        rendered = ",".join(
            f'{name}="{value}"' for name, value in zip(names, values)
        )
        return "{" + rendered + "}"

    @staticmethod
    def _format_number(value: float) -> str:
        """Render a stable compact Prometheus numeric value."""
        return format(value, ".12g")


def current_metrics() -> RuntimeMetrics | None:
    """Return the request-local metrics registry when one is active."""
    return _current_metrics.get()
