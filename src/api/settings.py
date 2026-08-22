"""Immutable FastAPI settings sourced from the central configuration module."""

from __future__ import annotations

from dataclasses import dataclass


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

    def __post_init__(self) -> None:
        if self.environment not in {"development", "staging", "production"}:
            raise ValueError("environment must name a supported deployment tier.")
        if not self.allowed_search_modes:
            raise ValueError("allowed_search_modes must not be empty.")
        if self.default_search_mode not in self.allowed_search_modes:
            raise ValueError("default_search_mode must be allowlisted.")
        if self.identity_mode not in {"development_fixture", "disabled"}:
            raise ValueError("identity_mode must name a supported identity adapter.")
        if self.identity_mode == "development_fixture" and self.environment != "development":
            raise ValueError("The development identity fixture is development-only.")
        if min(
            self.max_query_chars,
            self.max_conversation_id_chars,
            self.max_top_k,
        ) <= 0:
            raise ValueError("API request limits must be greater than zero.")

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
        )

        return cls(
            environment=API_ENVIRONMENT,
            default_search_mode=API_DEFAULT_SEARCH_MODE,
            allowed_search_modes=API_ALLOWED_SEARCH_MODES,
            identity_mode=API_IDENTITY_MODE,
            max_query_chars=API_MAX_QUERY_CHARS,
            max_conversation_id_chars=API_MAX_CONVERSATION_ID_CHARS,
            max_top_k=API_MAX_TOP_K,
        )
