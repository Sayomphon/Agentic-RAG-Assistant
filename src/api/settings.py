"""Immutable FastAPI settings sourced from the central configuration module."""

from __future__ import annotations

import re
from dataclasses import dataclass

_HOST_PATTERN = re.compile(
    r"(?:\*\.)?(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)*"
    r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\Z"
)


@dataclass(frozen=True)
class ApiSettings:
    """Validated API settings injectable into the application factory."""

    environment: str
    default_search_mode: str
    allowed_search_modes: tuple[str, ...]
    identity_mode: str
    max_query_chars: int
    max_conversation_id_chars: int
    max_top_k: int
    ingestion_required_roles: tuple[str, ...] = ()
    trusted_hosts: tuple[str, ...] = ("localhost", "127.0.0.1", "testserver")

    def __post_init__(self) -> None:
        if self.environment not in {"development", "staging", "production"}:
            raise ValueError("environment must name a supported deployment tier.")
        if not self.allowed_search_modes:
            raise ValueError("allowed_search_modes must not be empty.")
        if self.default_search_mode not in self.allowed_search_modes:
            raise ValueError("default_search_mode must be allowlisted.")
        if self.identity_mode not in {"development_fixture", "disabled", "oidc"}:
            raise ValueError("identity_mode must name a supported identity adapter.")
        if self.identity_mode == "development_fixture" and self.environment != "development":
            raise ValueError("The development identity fixture is development-only.")
        if (
            self.environment != "development"
            and "enterprise" in self.allowed_search_modes
            and self.identity_mode != "oidc"
        ):
            raise ValueError("Protected staging/production API modes require OIDC.")
        if min(
            self.max_query_chars,
            self.max_conversation_id_chars,
            self.max_top_k,
        ) <= 0:
            raise ValueError("API request limits must be greater than zero.")
        if not self.trusted_hosts or any(
            host != host.lower()
            or (host != "*" and not _HOST_PATTERN.fullmatch(host))
            for host in self.trusted_hosts
        ):
            raise ValueError("trusted_hosts must contain valid lowercase host names.")
        if len(set(self.trusted_hosts)) != len(self.trusted_hosts):
            raise ValueError("trusted_hosts must not contain duplicates.")
        if self.environment != "development" and "*" in self.trusted_hosts:
            raise ValueError("Wildcard trusted hosts are development-only.")

    @classmethod
    def from_config(cls) -> ApiSettings:
        """Build settings from the typed, fail-fast central configuration."""
        from src.config import (
            API_ALLOWED_SEARCH_MODES,
            API_DEFAULT_SEARCH_MODE,
            API_ENVIRONMENT,
            API_IDENTITY_MODE,
            API_MAX_CONVERSATION_ID_CHARS,
            API_MAX_QUERY_CHARS,
            API_MAX_TOP_K,
            API_INGESTION_REQUIRED_ROLES,
            API_TRUSTED_HOSTS,
        )

        return cls(
            environment=API_ENVIRONMENT,
            default_search_mode=API_DEFAULT_SEARCH_MODE,
            allowed_search_modes=API_ALLOWED_SEARCH_MODES,
            identity_mode=API_IDENTITY_MODE,
            max_query_chars=API_MAX_QUERY_CHARS,
            max_conversation_id_chars=API_MAX_CONVERSATION_ID_CHARS,
            max_top_k=API_MAX_TOP_K,
            ingestion_required_roles=API_INGESTION_REQUIRED_ROLES,
            trusted_hosts=API_TRUSTED_HOSTS,
        )
