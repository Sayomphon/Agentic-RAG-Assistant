"""Bounded content-safe HTTP load runner for the Enterprise RAG API."""

from __future__ import annotations

import argparse
import asyncio
import json
import math
import sys
import time
from collections import Counter
from collections.abc import Sequence
from dataclasses import asdict, dataclass
from pathlib import Path
from urllib.parse import urlsplit

import httpx

from src.security.secrets import load_secret

LOAD_REPORT_SCHEMA = "enterprise-load-report-v1"
_MAX_REQUESTS = 10_000
_MAX_CONCURRENCY = 256
_MAX_QUERY_CHARS = 4_000
_LOOPBACK_HOSTS = frozenset({"localhost", "127.0.0.1", "::1"})


@dataclass(frozen=True)
class LoadTestSettings:
    """Validated target and resource bounds for one load run."""

    endpoint: str
    request_count: int
    concurrency: int
    timeout_seconds: float
    mode: str
    top_k: int
    allow_non_loopback_target: bool = False
    allow_query_transfer: bool = False

    def __post_init__(self) -> None:
        """Reject unsafe targets and unbounded resource settings."""
        parsed = urlsplit(self.endpoint)
        if (
            parsed.scheme not in {"http", "https"}
            or not parsed.hostname
            or parsed.username
            or parsed.password
            or parsed.query
            or parsed.fragment
        ):
            raise ValueError("Load-test endpoint must be an absolute bounded HTTP URL.")
        loopback = parsed.hostname.casefold() in _LOOPBACK_HOSTS
        if not loopback and parsed.scheme != "https":
            raise ValueError("Non-loopback load targets must use HTTPS.")
        if not loopback and not (
            self.allow_non_loopback_target and self.allow_query_transfer
        ):
            raise PermissionError(
                "Non-loopback load tests require target and query-transfer approval."
            )
        if not 1 <= self.request_count <= _MAX_REQUESTS:
            raise ValueError("Load-test request count is outside the safe bound.")
        if not 1 <= self.concurrency <= min(self.request_count, _MAX_CONCURRENCY):
            raise ValueError("Load-test concurrency is outside the safe bound.")
        if not math.isfinite(self.timeout_seconds) or self.timeout_seconds <= 0:
            raise ValueError("Load-test timeout must be a positive finite number.")
        if self.mode not in {"keyword", "enterprise"}:
            raise ValueError("Load tests support only keyword or enterprise mode.")
        if not 1 <= self.top_k <= 8:
            raise ValueError("Load-test top_k must be between one and eight.")


@dataclass(frozen=True)
class LoadTestReport:
    """Aggregate-only result that never contains query or response content."""

    schema_version: str
    target_class: str
    request_count: int
    concurrency: int
    completed: int
    succeeded: int
    failed: int
    network_errors: int
    status_counts: dict[str, int]
    latency_p50_ms: float
    latency_p95_ms: float
    latency_p99_ms: float
    duration_ms: float
    requests_per_second: float


async def run_load_test(
    settings: LoadTestSettings,
    *,
    query: str,
    bearer_token: str | None = None,
    transport: httpx.AsyncBaseTransport | None = None,
) -> LoadTestReport:
    """Execute bounded requests and return aggregate latency/status metrics.

    Args:
        settings: Validated endpoint and load bounds.
        query: Synthetic or approved query; never persisted in the report.
        bearer_token: Optional trusted token loaded outside command arguments.
        transport: Injectable HTTP transport for deterministic tests.

    Returns:
        Aggregate metrics with no query, answer, snippet or raw error.

    Raises:
        ValueError: If the query is blank or exceeds the safe size bound.
    """
    if not query.strip() or len(query) > _MAX_QUERY_CHARS:
        raise ValueError("Load-test query is blank or exceeds the safe bound.")
    headers = {"Authorization": f"Bearer {bearer_token}"} if bearer_token else None
    queue: asyncio.Queue[int] = asyncio.Queue()
    for request_index in range(settings.request_count):
        queue.put_nowait(request_index)
    latencies: list[float] = []
    statuses: Counter[str] = Counter()
    network_errors = 0
    started = time.perf_counter()
    timeout = httpx.Timeout(settings.timeout_seconds)
    async with httpx.AsyncClient(
        headers=headers,
        timeout=timeout,
        transport=transport,
        follow_redirects=False,
    ) as client:

        async def worker() -> None:
            """Consume bounded work while discarding every response body."""
            nonlocal network_errors
            while not queue.empty():
                try:
                    queue.get_nowait()
                except asyncio.QueueEmpty:
                    return
                request_started = time.perf_counter()
                try:
                    response = await client.post(
                        settings.endpoint,
                        json={
                            "query": query,
                            "retrieval": {
                                "mode": settings.mode,
                                "top_k": settings.top_k,
                            },
                        },
                    )
                    statuses[str(response.status_code)] += 1
                except httpx.HTTPError:
                    network_errors += 1
                finally:
                    latencies.append(
                        (time.perf_counter() - request_started) * 1_000
                    )
                    queue.task_done()

        await asyncio.gather(*(worker() for _ in range(settings.concurrency)))
    duration_ms = (time.perf_counter() - started) * 1_000
    succeeded = sum(
        count
        for status_code, count in statuses.items()
        if 200 <= int(status_code) < 300
    )
    completed = len(latencies)
    parsed = urlsplit(settings.endpoint)
    target_class = (
        "loopback" if parsed.hostname.casefold() in _LOOPBACK_HOSTS else "approved_remote"
    )
    return LoadTestReport(
        schema_version=LOAD_REPORT_SCHEMA,
        target_class=target_class,
        request_count=settings.request_count,
        concurrency=settings.concurrency,
        completed=completed,
        succeeded=succeeded,
        failed=completed - succeeded,
        network_errors=network_errors,
        status_counts=dict(sorted(statuses.items())),
        latency_p50_ms=_percentile(latencies, 0.50),
        latency_p95_ms=_percentile(latencies, 0.95),
        latency_p99_ms=_percentile(latencies, 0.99),
        duration_ms=round(duration_ms, 3),
        requests_per_second=round(
            completed / (duration_ms / 1_000),
            3,
        ) if duration_ms > 0 else 0.0,
    )


def _percentile(values: Sequence[float], percentile: float) -> float:
    """Return a deterministic nearest-rank percentile in milliseconds."""
    if not values:
        return 0.0
    ordered = sorted(values)
    rank = max(0, math.ceil(percentile * len(ordered)) - 1)
    return round(ordered[rank], 3)


def _parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    """Parse bounded CLI arguments without accepting secrets on command line."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--endpoint",
        default="http://127.0.0.1:8000/v1/query",
    )
    parser.add_argument("--query-file", type=Path)
    parser.add_argument("--requests", type=int, default=20)
    parser.add_argument("--concurrency", type=int, default=4)
    parser.add_argument("--timeout-seconds", type=float, default=60.0)
    parser.add_argument("--mode", choices=("keyword", "enterprise"), default="enterprise")
    parser.add_argument("--top-k", type=int, default=6)
    parser.add_argument("--allow-non-loopback-target", action="store_true")
    parser.add_argument("--allow-query-transfer", action="store_true")
    return parser.parse_args(argv)


def main(argv: Sequence[str] | None = None) -> int:
    """Run a load test and print only aggregate JSON metrics."""
    arguments = _parse_args(argv)
    try:
        query = (
            arguments.query_file.read_text(encoding="utf-8").strip()
            if arguments.query_file
            else "What is the synthetic policy verification procedure?"
        )
        settings = LoadTestSettings(
            endpoint=arguments.endpoint,
            request_count=arguments.requests,
            concurrency=arguments.concurrency,
            timeout_seconds=arguments.timeout_seconds,
            mode=arguments.mode,
            top_k=arguments.top_k,
            allow_non_loopback_target=arguments.allow_non_loopback_target,
            allow_query_transfer=arguments.allow_query_transfer,
        )
        report = asyncio.run(
            run_load_test(
                settings,
                query=query,
                bearer_token=load_secret("LOAD_TEST_BEARER_TOKEN"),
            )
        )
    except (OSError, UnicodeDecodeError, ValueError, PermissionError):
        print("Load test failed; inspect approved target and configuration.", file=sys.stderr)
        return 1
    print(json.dumps(asdict(report), sort_keys=True))
    return 0 if report.failed == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
