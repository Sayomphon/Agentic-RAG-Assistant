"""Deterministic tests for Phase 3 timeout, rate and circuit controls."""

from __future__ import annotations

import asyncio
import threading
import time
import unittest
from unittest.mock import patch

import httpx
from openai import AuthenticationError, InternalServerError

from src.application import QueryCommand, QueryResult, RetrievalSummary
from src.api.errors import ApiError
from src.api.metrics import RuntimeMetrics
from src.api.runtime import (
    CircuitOpenError,
    InMemoryRateLimiter,
    ProviderCircuitBreaker,
    QueryRuntime,
    QueryRuntimeSettings,
    is_retryable_provider_error,
)
from src.config import API_MAX_OUTPUT_TOKENS, API_PROVIDER_MAX_RETRIES
from src.retrievers.qdrant_retry import call_qdrant_with_retry


def _result(command: QueryCommand) -> QueryResult:
    """Return a minimal valid result for runtime-control tests."""
    return QueryResult(
        answer="answer",
        route="kb_query",
        conversation_id=command.conversation_id,
        citations=(),
        retrieval=RetrievalSummary(command.mode, 1, None),
        snippets=(),
        hits=(),
        search_query=command.query,
        search_attempts=(command.query,),
        state={},
    )


def _settings(
    *,
    timeout: float = 1.0,
    concurrency: int = 2,
    rate_requests: int = 100,
    circuit_threshold: int = 2,
) -> QueryRuntimeSettings:
    """Build small deterministic runtime settings."""
    return QueryRuntimeSettings(
        overall_timeout_seconds=timeout,
        max_concurrent_queries=concurrency,
        rate_limit_requests=rate_requests,
        rate_limit_window_seconds=60.0,
        rate_limit_max_principals=100,
        circuit_failure_threshold=circuit_threshold,
        circuit_recovery_seconds=10.0,
    )


class _Service:
    """Synchronous service double with injectable delay/error and concurrency probe."""

    def __init__(self, *, delay: float = 0.0, error: Exception | None = None) -> None:
        self.delay = delay
        self.error = error
        self._lock = threading.Lock()
        self.active = 0
        self.max_active = 0
        self.calls = 0

    def query(self, command: QueryCommand) -> QueryResult:
        with self._lock:
            self.calls += 1
            self.active += 1
            self.max_active = max(self.max_active, self.active)
        try:
            if self.delay:
                time.sleep(self.delay)
            if self.error is not None:
                raise self.error
            return _result(command)
        finally:
            with self._lock:
                self.active -= 1


class CircuitBreakerTests(unittest.TestCase):
    """Pin closed/open/half-open state transitions."""

    def test_opens_then_allows_one_recovery_probe(self) -> None:
        now = [0.0]
        breaker = ProviderCircuitBreaker(
            failure_threshold=2,
            recovery_seconds=10.0,
            clock=lambda: now[0],
        )
        breaker.record_failure()
        self.assertEqual(breaker.state, "closed")
        breaker.record_failure()
        self.assertEqual(breaker.state, "open")
        with self.assertRaises(CircuitOpenError):
            breaker.before_call()
        now[0] = 10.0
        breaker.before_call()
        self.assertEqual(breaker.state, "half_open")
        with self.assertRaises(CircuitOpenError):
            breaker.before_call()
        breaker.record_success()
        self.assertEqual(breaker.state, "closed")

    def test_non_provider_probe_failure_reopens_half_open_circuit(self) -> None:
        now = [0.0]
        breaker = ProviderCircuitBreaker(
            failure_threshold=1,
            recovery_seconds=10.0,
            clock=lambda: now[0],
        )
        breaker.record_failure()
        now[0] = 10.0
        breaker.before_call()
        breaker.record_probe_failure()
        self.assertEqual(breaker.state, "open")
        with self.assertRaises(CircuitOpenError):
            breaker.before_call()

    def test_retry_classifier_excludes_authentication(self) -> None:
        request = httpx.Request("POST", "https://api.openai.com/v1/responses")
        auth_response = httpx.Response(401, request=request)
        auth = AuthenticationError("bad", response=auth_response, body={})
        server_response = httpx.Response(503, request=request)
        server = InternalServerError("down", response=server_response, body={})
        self.assertFalse(is_retryable_provider_error(auth))
        self.assertTrue(is_retryable_provider_error(server))


class RateLimiterTests(unittest.TestCase):
    """Verify fixed-window counts and bounded principal storage behavior."""

    def test_enforces_limit_and_resets_after_window(self) -> None:
        now = [0.0]
        limiter = InMemoryRateLimiter(
            requests=2,
            window_seconds=10.0,
            max_principals=2,
            clock=lambda: now[0],
        )
        self.assertTrue(limiter.allow("a"))
        self.assertTrue(limiter.allow("a"))
        self.assertFalse(limiter.allow("a"))
        now[0] = 10.0
        self.assertTrue(limiter.allow("a"))


class RetryPolicyTests(unittest.TestCase):
    """Verify provider and Qdrant attempts are explicit and bounded."""

    def test_qdrant_transient_retry_count_and_backoff_are_bounded(self) -> None:
        outcomes: list[object] = [OSError("temporary"), "ready"]
        delays: list[float] = []

        def operation() -> str:
            value = outcomes.pop(0)
            if isinstance(value, BaseException):
                raise value
            return value  # type: ignore[return-value]

        result = call_qdrant_with_retry(
            operation,
            max_retries=1,
            base_delay_seconds=0.5,
            max_delay_seconds=1.0,
            sleeper=delays.append,
            jitter=lambda _low, high: high,
        )
        self.assertEqual(result, "ready")
        self.assertEqual(delays, [0.5])

    def test_qdrant_non_transient_failure_is_not_retried(self) -> None:
        calls = [0]

        def operation() -> None:
            calls[0] += 1
            raise ValueError("invalid request")

        with self.assertRaises(ValueError):
            call_qdrant_with_retry(operation, max_retries=3)
        self.assertEqual(calls[0], 1)

    @patch("src.agents.ChatOpenAI")
    def test_chat_client_receives_bounded_sdk_retry_policy(self, chat_openai) -> None:
        from src.agents import get_llm

        get_llm.cache_clear()
        self.addCleanup(get_llm.cache_clear)
        get_llm(7.0)
        self.assertEqual(chat_openai.call_args.kwargs["timeout"], 7.0)
        self.assertEqual(
            chat_openai.call_args.kwargs["max_retries"],
            API_PROVIDER_MAX_RETRIES,
        )
        self.assertEqual(
            chat_openai.call_args.kwargs["max_tokens"],
            API_MAX_OUTPUT_TOKENS,
        )


class QueryRuntimeTests(unittest.IsolatedAsyncioTestCase):
    """Exercise timeout, rate, circuit and concurrency controls end to end."""

    async def test_overall_timeout_is_sanitized_and_counted(self) -> None:
        service = _Service(delay=0.05)
        runtime = QueryRuntime(
            service,  # type: ignore[arg-type]
            settings=_settings(timeout=0.01),
        )
        try:
            with self.assertRaises(ApiError) as caught:
                await runtime.execute(
                    QueryCommand(query="policy", mode="keyword", top_k=1),
                    principal="principal",
                    tenant_id=None,
                )
            self.assertEqual(caught.exception.code, "REQUEST_TIMEOUT")
            self.assertEqual(runtime.metrics.snapshot()["timeouts_total"], 1)
        finally:
            runtime.close()

    async def test_timed_out_worker_retains_capacity_until_it_finishes(self) -> None:
        service = _Service(delay=0.06)
        runtime = QueryRuntime(
            service,  # type: ignore[arg-type]
            settings=_settings(timeout=0.01, concurrency=1, circuit_threshold=10),
        )
        command = QueryCommand(query="policy", mode="keyword", top_k=1)
        try:
            with self.assertRaises(ApiError):
                await runtime.execute(
                    command,
                    principal="first",
                    tenant_id=None,
                )
            with self.assertRaises(ApiError):
                await runtime.execute(
                    command,
                    principal="second",
                    tenant_id=None,
                )
            await asyncio.sleep(0.08)
            self.assertEqual(service.calls, 1)
        finally:
            runtime.close()

    async def test_queue_wait_timeout_does_not_open_provider_circuit(self) -> None:
        service = _Service()
        runtime = QueryRuntime(
            service,  # type: ignore[arg-type]
            settings=_settings(timeout=0.01, concurrency=1, circuit_threshold=1),
        )
        await runtime._semaphore.acquire()
        try:
            with self.assertRaises(ApiError):
                await runtime.execute(
                    QueryCommand(query="policy", mode="keyword", top_k=1),
                    principal="principal",
                    tenant_id=None,
                )
            self.assertEqual(runtime.circuit_breaker.state, "closed")
            self.assertEqual(service.calls, 0)
        finally:
            runtime._semaphore.release()
            runtime.close()

    async def test_rate_limit_rejects_before_service_execution(self) -> None:
        service = _Service()
        runtime = QueryRuntime(
            service,  # type: ignore[arg-type]
            settings=_settings(rate_requests=1),
        )
        command = QueryCommand(query="policy", mode="keyword", top_k=1)
        try:
            await runtime.execute(command, principal="principal", tenant_id=None)
            with self.assertRaises(ApiError) as caught:
                await runtime.execute(command, principal="principal", tenant_id=None)
            self.assertEqual(caught.exception.code, "RATE_LIMITED")
            self.assertEqual(service.calls, 1)
        finally:
            runtime.close()

    async def test_transient_failure_opens_circuit(self) -> None:
        request = httpx.Request("POST", "https://api.openai.com/v1/responses")
        response = httpx.Response(503, request=request)
        service = _Service(
            error=InternalServerError("raw", response=response, body={})
        )
        runtime = QueryRuntime(
            service,  # type: ignore[arg-type]
            settings=_settings(circuit_threshold=1),
        )
        command = QueryCommand(query="policy", mode="keyword", top_k=1)
        try:
            with self.assertRaises(InternalServerError):
                await runtime.execute(command, principal="one", tenant_id=None)
            with self.assertRaises(ApiError) as caught:
                await runtime.execute(command, principal="two", tenant_id=None)
            self.assertEqual(caught.exception.code, "PROVIDER_CIRCUIT_OPEN")
            self.assertEqual(service.calls, 1)
        finally:
            runtime.close()

    async def test_executor_never_exceeds_configured_concurrency(self) -> None:
        service = _Service(delay=0.02)
        runtime = QueryRuntime(
            service,  # type: ignore[arg-type]
            settings=_settings(concurrency=2),
        )
        command = QueryCommand(query="policy", mode="keyword", top_k=1)
        try:
            await asyncio.gather(
                *(
                    runtime.execute(
                        command,
                        principal=f"principal-{index}",
                        tenant_id=None,
                    )
                    for index in range(6)
                )
            )
            self.assertEqual(service.calls, 6)
            self.assertLessEqual(service.max_active, 2)
        finally:
            runtime.close()

    async def test_metrics_exposition_has_no_business_identifiers(self) -> None:
        metrics = RuntimeMetrics()
        rendered = metrics.render_prometheus(circuit_state="closed")
        self.assertNotIn("tenant-a", rendered)
        self.assertNotIn("private policy question", rendered)
        self.assertNotIn("employee-001", rendered)
        self.assertIn("agentic_rag_api_requests_total", rendered)


if __name__ == "__main__":
    unittest.main()
