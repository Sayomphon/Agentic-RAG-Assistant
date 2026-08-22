"""Small content-free metrics registry for the Phase 3 API runtime."""

from __future__ import annotations

import threading
from collections import Counter


class RuntimeMetrics:
    """Thread-safe bounded counters without business-data labels."""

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

    def __init__(self) -> None:
        """Initialize all fixed-name counters and the in-flight gauge."""
        self._lock = threading.Lock()
        self._counters: Counter[str] = Counter(
            {name: 0 for name in self._KNOWN_COUNTERS}
        )
        self._in_flight = 0

    def increment(self, name: str) -> None:
        """Increment one allowlisted counter.

        Args:
            name: Fixed metric name from the runtime contract.

        Raises:
            ValueError: If a caller attempts to create an unbounded metric name.
        """
        if name not in self._KNOWN_COUNTERS:
            raise ValueError("Metric name is not allowlisted.")
        with self._lock:
            self._counters[name] += 1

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
        """Return a detached content-free metric snapshot."""
        with self._lock:
            return {**self._counters, "in_flight": self._in_flight}

    def render_prometheus(self, *, circuit_state: str) -> str:
        """Render fixed-name Prometheus exposition without identity labels."""
        snapshot = self.snapshot()
        lines = [
            "# HELP agentic_rag_api_up Whether the API process is serving.",
            "# TYPE agentic_rag_api_up gauge",
            "agentic_rag_api_up 1",
        ]
        for name in self._KNOWN_COUNTERS:
            metric = f"agentic_rag_api_{name}"
            lines.extend(
                [
                    f"# TYPE {metric} counter",
                    f"{metric} {snapshot[name]}",
                ]
            )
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
