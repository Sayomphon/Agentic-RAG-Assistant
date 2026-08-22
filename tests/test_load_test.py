"""Enterprise Phase 5 content-safe load-runner tests."""

from __future__ import annotations

import json
import unittest

import httpx

from src.operations.load_test import LoadTestSettings, run_load_test


class LoadTestSettingsTests(unittest.TestCase):
    """Reject unsafe remote targets and unbounded work."""

    def test_non_loopback_requires_https_and_two_explicit_approvals(self) -> None:
        cases = (
            {"endpoint": "http://api.example.test/v1/query"},
            {"endpoint": "https://api.example.test/v1/query"},
            {
                "endpoint": "https://api.example.test/v1/query",
                "allow_non_loopback_target": True,
            },
        )
        for overrides in cases:
            with self.subTest(overrides=overrides), self.assertRaises(
                (PermissionError, ValueError)
            ):
                LoadTestSettings(
                    request_count=2,
                    concurrency=1,
                    timeout_seconds=1.0,
                    mode="enterprise",
                    top_k=2,
                    **overrides,
                )
        approved = LoadTestSettings(
            endpoint="https://api.example.test/v1/query",
            request_count=2,
            concurrency=1,
            timeout_seconds=1.0,
            mode="enterprise",
            top_k=2,
            allow_non_loopback_target=True,
            allow_query_transfer=True,
        )
        self.assertEqual(approved.request_count, 2)

    def test_resource_bounds_fail_fast(self) -> None:
        for requests, concurrency in ((0, 1), (10_001, 1), (2, 3), (2, 0)):
            with self.subTest(values=(requests, concurrency)), self.assertRaises(
                ValueError
            ):
                LoadTestSettings(
                    endpoint="http://127.0.0.1:8000/v1/query",
                    request_count=requests,
                    concurrency=concurrency,
                    timeout_seconds=1.0,
                    mode="enterprise",
                    top_k=2,
                )


class LoadTestRunnerTests(unittest.IsolatedAsyncioTestCase):
    """Emit aggregate metrics while discarding query and response content."""

    async def test_report_contains_only_aggregate_status_and_latency(self) -> None:
        async def handler(request: httpx.Request) -> httpx.Response:
            body = json.loads(request.content)
            self.assertEqual(body["query"], "approved synthetic query")
            status_code = 200 if request.headers.get("x-test-sequence") is None else 500
            return httpx.Response(
                status_code,
                json={"answer": "sensitive-answer-must-be-discarded"},
            )

        settings = LoadTestSettings(
            endpoint="http://127.0.0.1:8000/v1/query",
            request_count=8,
            concurrency=3,
            timeout_seconds=1.0,
            mode="enterprise",
            top_k=2,
        )
        report = await run_load_test(
            settings,
            query="approved synthetic query",
            transport=httpx.MockTransport(handler),
        )
        rendered = json.dumps(report.__dict__)
        self.assertEqual(report.completed, 8)
        self.assertEqual(report.succeeded, 8)
        self.assertEqual(report.status_counts, {"200": 8})
        self.assertNotIn("approved synthetic query", rendered)
        self.assertNotIn("sensitive-answer", rendered)

    async def test_network_failures_are_counted_without_raw_errors(self) -> None:
        async def handler(request: httpx.Request) -> httpx.Response:
            raise httpx.ConnectError("raw-network-secret", request=request)

        settings = LoadTestSettings(
            endpoint="http://localhost:8000/v1/query",
            request_count=3,
            concurrency=2,
            timeout_seconds=1.0,
            mode="keyword",
            top_k=1,
        )
        report = await run_load_test(
            settings,
            query="synthetic",
            transport=httpx.MockTransport(handler),
        )
        self.assertEqual(report.network_errors, 3)
        self.assertEqual(report.failed, 3)
        self.assertNotIn("raw-network-secret", repr(report))


if __name__ == "__main__":
    unittest.main()
