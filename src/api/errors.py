"""Structured, content-free error handling for the FastAPI boundary."""

from __future__ import annotations

import logging
from collections.abc import Mapping

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from openai import (
    APIConnectionError,
    APIStatusError,
    APITimeoutError,
    AuthenticationError,
    OpenAIError,
    RateLimitError,
)
from starlette.exceptions import HTTPException as StarletteHTTPException

from src.api.context import current_request_id

logger = logging.getLogger(__name__)


class ApiError(RuntimeError):
    """One safe HTTP error with a stable machine-readable code."""

    def __init__(
        self,
        *,
        status_code: int,
        code: str,
        message: str,
        retryable: bool,
        headers: Mapping[str, str] | None = None,
    ) -> None:
        """Initialize an error without retaining unsafe exception content."""
        super().__init__(code)
        self.status_code = status_code
        self.code = code
        self.message = message
        self.retryable = retryable
        self.headers = dict(headers or {})


def error_response(error: ApiError) -> JSONResponse:
    """Render the canonical API error envelope."""
    return JSONResponse(
        status_code=error.status_code,
        headers=error.headers,
        content={
            "request_id": current_request_id(),
            "error": {
                "code": error.code,
                "message": error.message,
                "retryable": error.retryable,
            },
        },
    )


def _provider_error(exc: OpenAIError) -> ApiError:
    """Classify provider failures without copying provider-controlled text."""
    if isinstance(exc, AuthenticationError):
        return ApiError(
            status_code=503,
            code="PROVIDER_CONFIGURATION_ERROR",
            message="The model provider is not configured for this service.",
            retryable=False,
        )
    if isinstance(exc, APITimeoutError):
        return ApiError(
            status_code=504,
            code="PROVIDER_TIMEOUT",
            message="The model provider did not respond before the timeout.",
            retryable=True,
        )
    if isinstance(exc, (RateLimitError, APIConnectionError)) or (
        isinstance(exc, APIStatusError) and exc.status_code >= 500
    ):
        return ApiError(
            status_code=503,
            code="PROVIDER_UNAVAILABLE",
            message="The model provider is temporarily unavailable.",
            retryable=True,
        )
    return ApiError(
        status_code=502,
        code="PROVIDER_REQUEST_FAILED",
        message="The model provider rejected the request.",
        retryable=False,
    )


def install_exception_handlers(app: FastAPI) -> None:
    """Install canonical handlers on one FastAPI application."""

    @app.exception_handler(ApiError)
    async def handle_api_error(request: Request, exc: ApiError) -> JSONResponse:
        """Return a declared application error."""
        del request
        return error_response(exc)

    @app.exception_handler(RequestValidationError)
    async def handle_validation_error(
        request: Request,
        exc: RequestValidationError,
    ) -> JSONResponse:
        """Hide raw rejected inputs while preserving a stable validation code."""
        del request, exc
        return error_response(
            ApiError(
                status_code=422,
                code="INVALID_REQUEST",
                message="The request body or parameters are invalid.",
                retryable=False,
            )
        )

    @app.exception_handler(StarletteHTTPException)
    async def handle_http_error(
        request: Request,
        exc: StarletteHTTPException,
    ) -> JSONResponse:
        """Map framework routing failures without returning raw detail."""
        del request
        code = "RESOURCE_NOT_FOUND" if exc.status_code == 404 else "HTTP_ERROR"
        message = (
            "The requested resource was not found."
            if exc.status_code == 404
            else "The HTTP request could not be completed."
        )
        return error_response(
            ApiError(
                status_code=exc.status_code,
                code=code,
                message=message,
                retryable=False,
            )
        )

    @app.exception_handler(OpenAIError)
    async def handle_provider_error(
        request: Request,
        exc: OpenAIError,
    ) -> JSONResponse:
        """Translate provider failures into content-free transport errors."""
        del request
        return error_response(_provider_error(exc))

    @app.exception_handler(Exception)
    async def handle_unexpected_error(
        request: Request,
        exc: Exception,
    ) -> JSONResponse:
        """Return a generic error and log only type plus request identity."""
        del request
        logger.error(
            "Unhandled API failure type=%s request_id=%s",
            type(exc).__name__,
            current_request_id(),
        )
        return error_response(
            ApiError(
                status_code=500,
                code="INTERNAL_ERROR",
                message="The service could not complete the request.",
                retryable=False,
            )
        )
