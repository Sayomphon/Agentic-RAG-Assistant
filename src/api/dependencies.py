"""Dependency container and trusted identity adapters for FastAPI."""

from __future__ import annotations

from dataclasses import dataclass
from inspect import Signature, signature
from typing import Callable, Protocol, cast

from fastapi import Depends, Request

from src.application import RagApplicationService
from src.api.errors import ApiError
from src.api.runtime import QueryRuntime
from src.api.jobs import IngestionJobManager
from src.api.settings import ApiSettings
from src.evaluation.feedback import FeedbackStore
from src.security import IdentityContext, configured_poc_identity
from src.security.oidc import (
    Authenticator,
    OidcAuthenticationError,
    OidcProviderUnavailable,
)


class IdentityProvider(Protocol):
    """Trusted identity source resolved outside request-controlled JSON."""

    def resolve(self, request: Request | None = None) -> IdentityContext | None:
        """Return a validated identity or ``None`` when authentication is absent."""
        ...

    def ready(self) -> bool:
        """Return whether the provider has complete startup configuration."""
        ...


class ConfiguredIdentityProvider:
    """Phase 3 adapter for the development-only process identity fixture."""

    def __init__(self, settings: ApiSettings) -> None:
        """Bind the adapter to validated deployment settings."""
        self._settings = settings

    def resolve(self, request: Request | None = None) -> IdentityContext | None:
        """Resolve only the server-side fixture; never inspect request data."""
        del request
        if self._settings.identity_mode != "development_fixture":
            return None
        return configured_poc_identity()

    def ready(self) -> bool:
        """Return whether a development identity is configured."""
        return self.resolve() is not None


class StaticIdentityProvider:
    """Injectable trusted provider used by isolated application tests."""

    def __init__(self, identity: IdentityContext | None) -> None:
        """Store one immutable test or trusted application identity."""
        self._identity = identity

    def resolve(self, request: Request | None = None) -> IdentityContext | None:
        """Return the configured immutable identity."""
        del request
        return self._identity

    def ready(self) -> bool:
        """Return whether an injected identity is available."""
        return self._identity is not None


class OidcIdentityProvider:
    """Request-aware Bearer adapter over the validated OIDC authenticator."""

    def __init__(self, authenticator: Authenticator) -> None:
        """Store the validated token authentication boundary."""
        self._authenticator = authenticator

    def resolve(self, request: Request | None = None) -> IdentityContext | None:
        """Authenticate a Bearer token without retaining or reflecting it."""
        if request is None:
            return None
        authorization = request.headers.get("Authorization", "").strip()
        if not authorization:
            return None
        scheme, separator, token = authorization.partition(" ")
        if not separator or scheme.casefold() != "bearer" or not token.strip():
            raise _authentication_error("AUTHENTICATION_INVALID")
        try:
            identity = self._authenticator.authenticate(token.strip())
        except OidcAuthenticationError as exc:
            raise _authentication_error("AUTHENTICATION_INVALID") from exc
        except OidcProviderUnavailable as exc:
            raise ApiError(
                status_code=503,
                code="AUTHENTICATION_UNAVAILABLE",
                message="The identity provider is temporarily unavailable.",
                retryable=True,
            ) from exc
        if not isinstance(identity, IdentityContext):
            raise _authentication_error("AUTHENTICATION_INVALID")
        return identity

    def ready(self) -> bool:
        """Return true after fail-fast OIDC construction has succeeded."""
        return True


class _CompatibleIdentityProvider:
    """Adapt legacy no-argument resolvers to the request-aware contract."""

    def __init__(self, provider: object) -> None:
        """Validate the injected provider and cache its invocation shape."""
        resolver = getattr(provider, "resolve", None)
        if not callable(resolver):
            raise TypeError("Identity provider must define a callable resolve method.")
        try:
            resolver_signature = signature(resolver)
        except (TypeError, ValueError) as exc:
            raise TypeError("Identity provider resolve signature is not inspectable.") from exc
        self._accepts_request = _accepts_request(resolver_signature)
        self._provider = provider
        self._resolver = cast(Callable[..., IdentityContext | None], resolver)

    def resolve(self, request: Request | None = None) -> IdentityContext | None:
        """Resolve through the current or legacy trusted-provider interface."""
        identity = (
            self._resolver(request)
            if self._accepts_request
            else self._resolver()
        )
        if identity is not None and not isinstance(identity, IdentityContext):
            raise TypeError("Identity provider returned an invalid identity type.")
        return identity

    def ready(self) -> bool:
        """Delegate readiness or derive it from a legacy no-argument resolver."""
        readiness = getattr(self._provider, "ready", None)
        if callable(readiness):
            return bool(readiness())
        if self._accepts_request:
            return False
        return self.resolve() is not None


def _accepts_request(resolver_signature: Signature) -> bool:
    """Return whether a bound resolver accepts one request argument."""
    try:
        resolver_signature.bind(None)
    except TypeError:
        try:
            resolver_signature.bind()
        except TypeError as exc:
            raise TypeError(
                "Identity provider resolve must accept zero or one request argument."
            ) from exc
        return False
    return True


def adapt_identity_provider(provider: object) -> IdentityProvider:
    """Return a validated request-aware adapter for an injected provider.

    Args:
        provider: Current or legacy trusted identity provider.

    Returns:
        A provider supporting request-aware resolution and readiness checks.

    Raises:
        TypeError: If the provider does not satisfy either supported contract.
    """
    return _CompatibleIdentityProvider(provider)


def _authentication_error(code: str) -> ApiError:
    """Return the canonical content-free Bearer authentication error."""
    return ApiError(
        status_code=401,
        code=code,
        message="A valid Bearer token is required.",
        retryable=False,
        headers={"WWW-Authenticate": "Bearer"},
    )


def build_identity_provider(settings: ApiSettings) -> IdentityProvider:
    """Build the configured trusted identity adapter."""
    if settings.identity_mode == "oidc":
        from src.security.oidc import build_oidc_authenticator

        return OidcIdentityProvider(build_oidc_authenticator())
    return ConfiguredIdentityProvider(settings)


@dataclass(frozen=True)
class ApiDependencies:
    """Process-wide dependencies initialized by the application lifespan."""

    service: RagApplicationService
    identity_provider: IdentityProvider
    query_runtime: QueryRuntime
    ingestion_jobs: IngestionJobManager
    feedback_store: FeedbackStore


def get_dependencies(request: Request) -> ApiDependencies:
    """Return the initialized dependency container for one request."""
    return request.app.state.dependencies


def get_trusted_identity(
    request: Request,
    dependencies: ApiDependencies = Depends(get_dependencies),
) -> IdentityContext | None:
    """Resolve identity exclusively through the trusted server adapter."""
    return dependencies.identity_provider.resolve(request)
