"""Bounded transient retry helper for read-only Qdrant operations."""

from __future__ import annotations

import random
import time
from collections.abc import Callable
from typing import TypeVar

from qdrant_client.http.exceptions import ResponseHandlingException, UnexpectedResponse

from src.config import (
    QDRANT_MAX_RETRIES,
    QDRANT_RETRY_BASE_SECONDS,
    QDRANT_RETRY_MAX_SECONDS,
)

_Result = TypeVar("_Result")


def is_retryable_qdrant_error(exc: BaseException) -> bool:
    """Return whether a read-only Qdrant operation failed transiently."""
    if isinstance(exc, ResponseHandlingException):
        return True
    if isinstance(exc, UnexpectedResponse):
        return exc.status_code is not None and exc.status_code >= 500
    return isinstance(exc, (ConnectionError, TimeoutError, OSError))


def call_qdrant_with_retry(
    operation: Callable[[], _Result],
    *,
    max_retries: int = QDRANT_MAX_RETRIES,
    base_delay_seconds: float = QDRANT_RETRY_BASE_SECONDS,
    max_delay_seconds: float = QDRANT_RETRY_MAX_SECONDS,
    sleeper: Callable[[float], None] = time.sleep,
    jitter: Callable[[float, float], float] = random.uniform,
) -> _Result:
    """Run one idempotent read with bounded exponential backoff and jitter.

    Args:
        operation: Read-only Qdrant call safe to repeat.
        max_retries: Additional attempts after the first call.
        base_delay_seconds: Initial exponential-backoff ceiling.
        max_delay_seconds: Maximum backoff ceiling.
        sleeper: Delay adapter for deterministic tests.
        jitter: Full-jitter adapter for deterministic tests.

    Returns:
        The operation result.

    Raises:
        Exception: The original non-transient or exhausted failure.
    """
    if max_retries < 0 or base_delay_seconds < 0 or max_delay_seconds < 0:
        raise ValueError("Qdrant retry settings must not be negative.")
    if max_delay_seconds < base_delay_seconds:
        raise ValueError("Qdrant retry maximum must be at least the base delay.")
    for attempt in range(max_retries + 1):
        try:
            return operation()
        except Exception as exc:
            if not is_retryable_qdrant_error(exc) or attempt >= max_retries:
                raise
            ceiling = min(max_delay_seconds, base_delay_seconds * (2**attempt))
            sleeper(jitter(0.0, ceiling))
    raise AssertionError("unreachable")
