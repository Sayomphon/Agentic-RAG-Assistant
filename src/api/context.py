"""Request and W3C trace context propagation for the HTTP boundary."""

from __future__ import annotations

import contextvars
import re
import uuid
from collections.abc import Awaitable, Callable
from typing import Any

from starlette.datastructures import Headers, MutableHeaders

_TRACEPARENT_PATTERN = re.compile(
    r"^([0-9a-f]{2})-([0-9a-f]{32})-([0-9a-f]{16})-([0-9a-f]{2})$"
)
_request_id: contextvars.ContextVar[str] = contextvars.ContextVar(
    "request_id",
    default="req-unavailable",
)
_trace_id: contextvars.ContextVar[str] = contextvars.ContextVar(
    "trace_id",
    default="0" * 32,
)


def current_request_id() -> str:
    """Return the server-generated request identity for the active context."""
    return _request_id.get()


def current_trace_id() -> str:
    """Return the validated or generated trace identity for the active context."""
    return _trace_id.get()


def _trace_id_from_header(value: str | None) -> str:
    """Accept only a valid non-zero W3C trace identity."""
    match = _TRACEPARENT_PATTERN.fullmatch((value or "").strip().lower())
    if (
        match
        and match.group(1) != "ff"
        and match.group(2) != "0" * 32
        and match.group(3) != "0" * 16
    ):
        return match.group(2)
    return uuid.uuid4().hex


class RequestContextMiddleware:
    """Pure ASGI middleware adding safe request and trace response headers."""

    def __init__(self, app: Callable[..., Awaitable[None]]) -> None:
        """Wrap one ASGI application.

        Args:
            app: Downstream ASGI callable.
        """
        self._app = app

    async def __call__(
        self,
        scope: dict[str, Any],
        receive: Callable[[], Awaitable[dict[str, Any]]],
        send: Callable[[dict[str, Any]], Awaitable[None]],
    ) -> None:
        """Install context for HTTP requests and leave other ASGI scopes unchanged."""
        if scope.get("type") != "http":
            await self._app(scope, receive, send)
            return
        headers = Headers(scope=scope)
        request_id = f"req-{uuid.uuid4().hex}"
        trace_id = _trace_id_from_header(headers.get("traceparent"))
        request_token = _request_id.set(request_id)
        trace_token = _trace_id.set(trace_id)
        scope.setdefault("state", {})["request_id"] = request_id
        scope["state"]["trace_id"] = trace_id

        async def send_with_context(message: dict[str, Any]) -> None:
            """Attach immutable server context to the response start event."""
            if message.get("type") == "http.response.start":
                response_headers = MutableHeaders(scope=message)
                response_headers["X-Request-ID"] = request_id
                response_headers["X-Trace-ID"] = trace_id
            await send(message)

        try:
            await self._app(scope, receive, send_with_context)
        finally:
            _trace_id.reset(trace_token)
            _request_id.reset(request_token)
