"""Bounded query execution, rate limiting and provider circuit control."""

from __future__ import annotations

import asyncio
import contextvars
import hashlib
import threading
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from typing import Protocol

from openai import (
    APIConnectionError,
    APIStatusError,
    APITimeoutError,
    AuthenticationError,
    OpenAIError,
    RateLimitError,
)

from src.application import QueryCommand, QueryResult, RagApplicationService
from src.api.errors import ApiError
from src.api.metrics import RuntimeMetrics
from src.observability.tracing import current_tracing
from src.security import IdentityContext


def is_retryable_provider_error(exc: BaseException) -> bool:
    """Return whether a provider adapter may retry/count a transient failure."""
    if isinstance(exc, AuthenticationError):
        return False
    if isinstance(exc, (APITimeoutError, APIConnectionError, RateLimitError)):
        return True
    return isinstance(exc, APIStatusError) and exc.status_code >= 500


class CircuitOpenError(RuntimeError):
    """Raised before work when the provider circuit cannot accept a probe."""


class ProviderCircuitBreaker:
    """Thread-safe closed/open/half-open circuit with one recovery probe."""

    def __init__(
        self,
        *,
        failure_threshold: int,
        recovery_seconds: float,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        """Initialize bounded circuit policy.

        Args:
            failure_threshold: Consecutive transient failures before opening.
            recovery_seconds: Open duration before one half-open probe.
            clock: Monotonic time source for deterministic tests.
        """
        if failure_threshold <= 0 or recovery_seconds <= 0:
            raise ValueError("Circuit breaker limits must be greater than zero.")
        self._failure_threshold = failure_threshold
        self._recovery_seconds = recovery_seconds
        self._clock = clock
        self._lock = threading.Lock()
        self._state = "closed"
        self._consecutive_failures = 0
        self._opened_at = 0.0

    @property
    def state(self) -> str:
        """Return the current content-free circuit state."""
        with self._lock:
            return self._state

    def before_call(self) -> None:
        """Allow normal work or exactly one recovery probe.

        Raises:
            CircuitOpenError: If the circuit is open or a probe is in progress.
        """
        with self._lock:
            if self._state == "closed":
                return
            if self._state == "open" and (
                self._clock() - self._opened_at >= self._recovery_seconds
            ):
                self._state = "half_open"
                return
            raise CircuitOpenError("Provider circuit is open.")

    def record_success(self) -> None:
        """Close the circuit and clear consecutive failures."""
        with self._lock:
            self._state = "closed"
            self._consecutive_failures = 0
            self._opened_at = 0.0

    def record_failure(self) -> None:
        """Count one transient failure and open when the threshold is reached."""
        with self._lock:
            self._consecutive_failures += 1
            if (
                self._state == "half_open"
                or self._consecutive_failures >= self._failure_threshold
            ):
                self._state = "open"
                self._opened_at = self._clock()

    def record_probe_failure(self) -> None:
        """Reopen a half-open circuit after any failed recovery probe."""
        with self._lock:
            if self._state == "half_open":
                self._state = "open"
                self._opened_at = self._clock()


@dataclass
class _RateWindow:
    """Mutable request count for one fixed rate window."""

    started_at: float
    count: int


class InMemoryRateLimiter:
    """Bounded single-process fixed-window limiter keyed by a safe hash."""

    def __init__(
        self,
        *,
        requests: int,
        window_seconds: float,
        max_principals: int,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        """Initialize one bounded limiter.

        Args:
            requests: Maximum accepted requests in a fixed window.
            window_seconds: Window length in seconds.
            max_principals: Memory bound for distinct principal hashes.
            clock: Monotonic time source for deterministic tests.
        """
        if requests <= 0 or window_seconds <= 0 or max_principals <= 0:
            raise ValueError("Rate limiter settings must be greater than zero.")
        self._requests = requests
        self._window_seconds = window_seconds
        self._max_principals = max_principals
        self._clock = clock
        self._lock = threading.Lock()
        self._windows: dict[str, _RateWindow] = {}

    def allow(self, principal: str) -> bool:
        """Consume one request allowance for a hashed principal."""
        now = self._clock()
        with self._lock:
            window = self._windows.get(principal)
            if window is None or now - window.started_at >= self._window_seconds:
                if window is None and len(self._windows) >= self._max_principals:
                    self._evict_one(now)
                self._windows[principal] = _RateWindow(now, 1)
                return True
            if window.count >= self._requests:
                return False
            window.count += 1
            return True

    def _evict_one(self, now: float) -> None:
        """Evict an expired or oldest window to preserve the memory bound."""
        expired = [
            key
            for key, window in self._windows.items()
            if now - window.started_at >= self._window_seconds
        ]
        if expired:
            victim = min(expired)
        else:
            victim = min(
                self._windows,
                key=lambda key: (self._windows[key].started_at, key),
            )
        del self._windows[victim]


class TenantBudget(Protocol):
    """Replaceable hook for a shared tenant budget backend."""

    def allow(self, tenant_id: str | None) -> bool:
        """Return whether one tenant may start another query."""
        ...


class AllowAllTenantBudget:
    """Phase 3 no-op budget hook replaced by shared policy before scale-out."""

    def allow(self, tenant_id: str | None) -> bool:
        """Allow work without retaining tenant identity."""
        del tenant_id
        return True


@dataclass(frozen=True)
class QueryRuntimeSettings:
    """Validated controls for bounded query execution."""

    overall_timeout_seconds: float
    max_concurrent_queries: int
    rate_limit_requests: int
    rate_limit_window_seconds: float
    rate_limit_max_principals: int
    circuit_failure_threshold: int
    circuit_recovery_seconds: float

    def __post_init__(self) -> None:
        if min(
            self.overall_timeout_seconds,
            self.max_concurrent_queries,
            self.rate_limit_requests,
            self.rate_limit_window_seconds,
            self.rate_limit_max_principals,
            self.circuit_failure_threshold,
            self.circuit_recovery_seconds,
        ) <= 0:
            raise ValueError("Query runtime controls must be greater than zero.")

    @classmethod
    def from_config(cls) -> QueryRuntimeSettings:
        """Build runtime controls from central fail-fast configuration."""
        from src.config import (
            API_CIRCUIT_FAILURE_THRESHOLD,
            API_CIRCUIT_RECOVERY_SECONDS,
            API_MAX_CONCURRENT_QUERIES,
            API_OVERALL_REQUEST_TIMEOUT_SECONDS,
            API_RATE_LIMIT_MAX_PRINCIPALS,
            API_RATE_LIMIT_REQUESTS,
            API_RATE_LIMIT_WINDOW_SECONDS,
        )

        return cls(
            overall_timeout_seconds=API_OVERALL_REQUEST_TIMEOUT_SECONDS,
            max_concurrent_queries=API_MAX_CONCURRENT_QUERIES,
            rate_limit_requests=API_RATE_LIMIT_REQUESTS,
            rate_limit_window_seconds=API_RATE_LIMIT_WINDOW_SECONDS,
            rate_limit_max_principals=API_RATE_LIMIT_MAX_PRINCIPALS,
            circuit_failure_threshold=API_CIRCUIT_FAILURE_THRESHOLD,
            circuit_recovery_seconds=API_CIRCUIT_RECOVERY_SECONDS,
        )


def principal_key(identity: IdentityContext | None, client_host: str) -> str:
    """Return a non-reversible rate-limit key without retaining raw identity."""
    if identity is None:
        material = f"host:{client_host or 'unknown'}"
    else:
        material = f"identity:{identity.tenant_id}:{identity.user_id}"
    return hashlib.sha256(material.encode("utf-8")).hexdigest()


class QueryRuntime:
    """Apply bounded production controls around the synchronous RAG service."""

    def __init__(
        self,
        service: RagApplicationService,
        *,
        settings: QueryRuntimeSettings,
        metrics: RuntimeMetrics | None = None,
        rate_limiter: InMemoryRateLimiter | None = None,
        circuit_breaker: ProviderCircuitBreaker | None = None,
        tenant_budget: TenantBudget | None = None,
    ) -> None:
        """Initialize reusable controls and one bounded worker pool."""
        self._service = service
        self.settings = settings
        self.metrics = metrics or RuntimeMetrics()
        self.rate_limiter = rate_limiter or InMemoryRateLimiter(
            requests=settings.rate_limit_requests,
            window_seconds=settings.rate_limit_window_seconds,
            max_principals=settings.rate_limit_max_principals,
        )
        self.circuit_breaker = circuit_breaker or ProviderCircuitBreaker(
            failure_threshold=settings.circuit_failure_threshold,
            recovery_seconds=settings.circuit_recovery_seconds,
        )
        self._tenant_budget = tenant_budget or AllowAllTenantBudget()
        self._semaphore = asyncio.Semaphore(settings.max_concurrent_queries)
        self._executor = ThreadPoolExecutor(
            max_workers=settings.max_concurrent_queries,
            thread_name_prefix="rag-query",
        )

    async def execute(
        self,
        command: QueryCommand,
        *,
        principal: str,
        tenant_id: str | None,
    ) -> QueryResult:
        """Execute one query under rate, budget, timeout and circuit controls."""
        started = time.perf_counter()
        route = "unknown"
        outcome = "error"
        fallback = "none"
        self.metrics.request_started()
        try:
            if not self.rate_limiter.allow(principal):
                self.metrics.increment("rate_limited_total")
                self.metrics.record_security("rate_limited")
                outcome = "rejected"
                raise ApiError(
                    status_code=429,
                    code="RATE_LIMITED",
                    message="The request rate limit has been reached.",
                    retryable=True,
                )
            if not self._tenant_budget.allow(tenant_id):
                self.metrics.record_security("tenant_budget")
                outcome = "rejected"
                raise ApiError(
                    status_code=429,
                    code="TENANT_BUDGET_EXCEEDED",
                    message="The tenant request budget has been reached.",
                    retryable=False,
                )
            provider_call_started = False
            try:
                async with asyncio.timeout(self.settings.overall_timeout_seconds):
                    await self._semaphore.acquire()
                    try:
                        self.circuit_breaker.before_call()
                        loop = asyncio.get_running_loop()
                        worker_context = contextvars.copy_context()
                        future = loop.run_in_executor(
                            self._executor,
                            worker_context.run,
                            self._query_with_trace,
                            command,
                        )
                    except CircuitOpenError as exc:
                        self._semaphore.release()
                        self.metrics.increment("circuit_rejected_total")
                        self.metrics.record_security("circuit_open")
                        outcome = "rejected"
                        raise ApiError(
                            status_code=503,
                            code="PROVIDER_CIRCUIT_OPEN",
                            message="The model provider is temporarily unavailable.",
                            retryable=True,
                        ) from exc
                    except Exception:
                        self._semaphore.release()
                        raise
                    # asyncio timeout cannot stop a running worker thread. Shielding
                    # keeps its capacity slot occupied until the real work finishes,
                    # so repeated timeouts cannot grow the executor queue without bound.
                    future.add_done_callback(self._release_worker_capacity)
                    provider_call_started = True
                    result = await asyncio.shield(future)
            except TimeoutError as exc:
                if provider_call_started:
                    self.circuit_breaker.record_failure()
                self.metrics.increment("timeouts_total")
                outcome = "timeout"
                raise ApiError(
                    status_code=504,
                    code="REQUEST_TIMEOUT",
                    message="The request exceeded the configured processing timeout.",
                    retryable=True,
                ) from exc
            except OpenAIError as exc:
                if is_retryable_provider_error(exc):
                    self.circuit_breaker.record_failure()
                else:
                    self.circuit_breaker.record_success()
                raise
            except Exception:
                self.circuit_breaker.record_probe_failure()
                raise
            self.circuit_breaker.record_success()
            route = result.route
            outcome = "succeeded"
            fallback = result.retrieval.fallback or "none"
            return result
        except Exception:
            self.metrics.increment("errors_total")
            raise
        finally:
            self.metrics.request_finished()
            self.metrics.observe_query(
                route=route,
                mode=command.mode,
                outcome=outcome,
                fallback=fallback,
                duration_ms=(time.perf_counter() - started) * 1000,
            )

    def close(self) -> None:
        """Reject queued work and release executor resources during shutdown."""
        self._executor.shutdown(wait=False, cancel_futures=True)

    def _query_with_trace(self, command: QueryCommand) -> QueryResult:
        """Run synchronous graph work inside the propagated trace context."""
        tracing = current_tracing()
        with self.metrics.activate():
            with tracing.span(
                "rag.query",
                attributes={
                    "rag.retrieval_mode": command.mode,
                    "rag.top_k": command.top_k,
                },
            ) as span:
                result = self._service.query(command)
                tracing.set_attributes(
                    span,
                    {
                        "rag.route": result.route,
                        "rag.attempts": result.retrieval.attempts,
                        "rag.citation_count": len(result.citations),
                        "rag.fallback": result.retrieval.fallback or "none",
                    },
                )
                if result.route == "kb_query":
                    self.metrics.observe_retrieval(
                        mode=command.mode,
                        outcome="found" if result.hits else "not_found",
                    )
                    raw_decision = result.state.get("answer_decision", "unknown")
                    decision = (
                        str(raw_decision)
                        if isinstance(raw_decision, str)
                        else "unknown"
                    )
                    raw_reasons = result.state.get(
                        "answer_guardrail_reason_codes",
                        (),
                    )
                    reasons = (
                        tuple(
                            reason
                            for reason in raw_reasons
                            if isinstance(reason, str)
                        )
                        if isinstance(raw_reasons, (list, tuple))
                        else ()
                    )
                    self.metrics.observe_guardrail(decision, reasons)
                return result

    def _release_worker_capacity(
        self,
        future: asyncio.Future[QueryResult],
    ) -> None:
        """Release real worker capacity and consume any late safe exception state."""
        self._semaphore.release()
        if not future.cancelled():
            future.exception()
