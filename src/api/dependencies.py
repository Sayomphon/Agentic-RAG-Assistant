"""Dependency container and trusted identity adapters for FastAPI."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

from fastapi import Depends, Request

from src.application import RagApplicationService
from src.api.runtime import QueryRuntime
from src.api.jobs import IngestionJobManager
from src.api.settings import ApiSettings
from src.evaluation.feedback import FeedbackStore
from src.security import IdentityContext, configured_poc_identity


class IdentityProvider(Protocol):
    """Trusted identity source resolved outside request-controlled JSON."""

    def resolve(self) -> IdentityContext | None:
        """Return a validated identity or ``None`` when authentication is absent."""
        ...


class ConfiguredIdentityProvider:
    """Phase 3 adapter for the development-only process identity fixture."""

    def __init__(self, settings: ApiSettings) -> None:
        """Bind the adapter to validated deployment settings."""
        self._settings = settings

    def resolve(self) -> IdentityContext | None:
        """Resolve only the server-side fixture; never inspect request data."""
        if self._settings.identity_mode != "development_fixture":
            return None
        return configured_poc_identity()


class StaticIdentityProvider:
    """Injectable trusted provider used by isolated application tests."""

    def __init__(self, identity: IdentityContext | None) -> None:
        """Store one immutable test or trusted application identity."""
        self._identity = identity

    def resolve(self) -> IdentityContext | None:
        """Return the configured immutable identity."""
        return self._identity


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
    dependencies: ApiDependencies = Depends(get_dependencies),
) -> IdentityContext | None:
    """Resolve identity exclusively through the trusted server adapter."""
    return dependencies.identity_provider.resolve()
