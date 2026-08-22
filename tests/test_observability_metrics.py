"""Tests for bounded Phase 4 metrics and legacy exposition compatibility."""

from __future__ import annotations

import json
import unittest
from pathlib import Path

from src.api.metrics import RuntimeMetrics, current_metrics


class RuntimeMetricsTests(unittest.TestCase):
    def test_legacy_phase3_counters_remain_available(self) -> None:
        metrics = RuntimeMetrics()
        metrics.request_started()
        metrics.increment("timeouts_total")
        metrics.request_finished()

        rendered = metrics.render_prometheus(circuit_state="closed")
        self.assertIn("agentic_rag_api_requests_total 1", rendered)
        self.assertIn("agentic_rag_api_timeouts_total 1", rendered)
        self.assertIn("agentic_rag_api_in_flight 0", rendered)

    def test_labeled_counter_and_histogram_render_deterministically(self) -> None:
        metrics = RuntimeMetrics()
        metrics.observe_query(
            route="kb_query",
            mode="enterprise",
            outcome="succeeded",
            fallback="none",
            duration_ms=125.0,
        )
        metrics.observe_retrieval(mode="enterprise", outcome="found")
        metrics.record_provider_tokens(
            component="generator",
            usage={"input": 10, "output": 5, "total": 15},
        )

        first = metrics.render_prometheus(circuit_state="closed")
        second = metrics.render_prometheus(circuit_state="closed")
        self.assertEqual(first, second)
        self.assertIn(
            'agentic_rag_query_results_total{route="kb_query",'
            'mode="enterprise",outcome="succeeded",fallback="none"} 1',
            first,
        )
        self.assertIn(
            'agentic_rag_query_duration_ms_count{route="kb_query",'
            'mode="enterprise"} 1',
            first,
        )
        self.assertIn(
            'agentic_rag_provider_tokens_total{direction="total",'
            'component="generator"} 15',
            first,
        )

    def test_dynamic_names_labels_and_business_values_are_rejected(self) -> None:
        metrics = RuntimeMetrics()
        with self.assertRaisesRegex(ValueError, "Metric name"):
            metrics.increment_labeled("tenant_metric", {"tenant": "customer-a"})
        with self.assertRaisesRegex(ValueError, "labels"):
            metrics.increment_labeled(
                "security_events_total",
                {"tenant": "customer-a"},
            )
        with self.assertRaisesRegex(ValueError, "not allowlisted"):
            metrics.record_security("employee@example.com")

        rendered = metrics.render_prometheus(circuit_state="closed")
        self.assertNotIn("customer-a", rendered)
        self.assertNotIn("employee@example.com", rendered)

    def test_active_registry_is_context_local_and_reversible(self) -> None:
        metrics = RuntimeMetrics()
        self.assertIsNone(current_metrics())
        with metrics.activate():
            self.assertIs(current_metrics(), metrics)
        self.assertIsNone(current_metrics())


class DashboardContractTests(unittest.TestCase):
    def test_all_provisioned_dashboards_are_valid_content_free_json(self) -> None:
        dashboard_root = (
            Path(__file__).resolve().parents[1] / "config" / "grafana" / "dashboards"
        )
        paths = sorted(dashboard_root.glob("*.json"))
        self.assertEqual(len(paths), 4)
        for path in paths:
            with self.subTest(path=path.name):
                raw = path.read_text(encoding="utf-8")
                payload = json.loads(raw)
                self.assertIn("title", payload)
                self.assertNotIn("tenant_id", raw)
                self.assertNotIn("user_id", raw)
                self.assertNotIn("query_text", raw)


if __name__ == "__main__":
    unittest.main()
