"""HTTP response hardening for the FastAPI trust boundary."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from typing import Any

from starlette.datastructures import MutableHeaders


class SecurityHeadersMiddleware:
    """Attach deterministic browser and cache protections to HTTP responses."""

    def __init__(
        self,
        app: Callable[..., Awaitable[None]],
        *,
        production: bool,
    ) -> None:
        """Wrap one ASGI application.

        Args:
            app: Downstream ASGI callable.
            production: Whether HTTPS-only production protections apply.
        """
        self._app = app
        self._production = production

    async def __call__(
        self,
        scope: dict[str, Any],
        receive: Callable[[], Awaitable[dict[str, Any]]],
        send: Callable[[dict[str, Any]], Awaitable[None]],
    ) -> None:
        """Apply headers to HTTP responses and pass through other scopes."""
        if scope.get("type") != "http":
            await self._app(scope, receive, send)
            return

        async def send_with_security_headers(message: dict[str, Any]) -> None:
            """Add authoritative content-free response security headers."""
            if message.get("type") == "http.response.start":
                headers = MutableHeaders(scope=message)
                headers["Cache-Control"] = "no-store"
                headers["X-Content-Type-Options"] = "nosniff"
                headers["X-Frame-Options"] = "DENY"
                headers["Referrer-Policy"] = "no-referrer"
                headers["Permissions-Policy"] = (
                    "camera=(), geolocation=(), microphone=(), payment=()"
                )
                if self._production:
                    headers["Content-Security-Policy"] = (
                        "default-src 'none'; frame-ancestors 'none'; "
                        "base-uri 'none'; form-action 'none'"
                    )
                    headers["Strict-Transport-Security"] = (
                        "max-age=31536000; includeSubDomains"
                    )
            await send(message)

        await self._app(scope, receive, send_with_security_headers)
