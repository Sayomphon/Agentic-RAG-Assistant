"""Immutable presentation-neutral contracts for the RAG application layer."""

from __future__ import annotations

from dataclasses import dataclass, field
from types import MappingProxyType
from typing import Mapping

from src.retrievers import ScoredChunk
from src.security import IdentityContext

QUERY_MODES = frozenset(
    {
        "keyword",
        "semantic",
        "semantic_local",
        "hybrid",
        "hybrid_local",
        "qdrant",
        "enterprise",
    }
)


@dataclass(frozen=True)
class QueryCommand:
    """One validated query passed by a trusted presentation adapter.

    Attributes:
        query: User question after presentation-level size validation.
        mode: Explicit retrieval mode selected by trusted application policy.
        top_k: Hard result cap for retrieval.
        conversation_id: Optional correlation identity; no conversation state is stored.
        identity: Trusted identity constructed outside an untrusted request body.
    """

    query: str
    mode: str
    top_k: int
    conversation_id: str | None = None
    identity: IdentityContext | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.query, str) or not self.query.strip():
            raise ValueError("query must be a non-empty string.")
        if not isinstance(self.mode, str) or self.mode.strip().lower() not in QUERY_MODES:
            raise ValueError("mode must name a supported retrieval implementation.")
        if isinstance(self.top_k, bool) or not isinstance(self.top_k, int):
            raise ValueError("top_k must be an integer.")
        if self.top_k <= 0:
            raise ValueError("top_k must be greater than zero.")
        if self.conversation_id is not None:
            if not isinstance(self.conversation_id, str):
                raise ValueError("conversation_id must be a string or null.")
            normalized_conversation_id = self.conversation_id.strip()
            if not normalized_conversation_id:
                raise ValueError("conversation_id must not be blank.")
            object.__setattr__(self, "conversation_id", normalized_conversation_id)
        if self.identity is not None and not isinstance(
            self.identity,
            IdentityContext,
        ):
            raise ValueError("identity must be a validated IdentityContext.")
        object.__setattr__(self, "query", self.query.strip())
        object.__setattr__(self, "mode", self.mode.strip().lower())


@dataclass(frozen=True)
class Citation:
    """One deduplicated source identity safe for presentation layers."""

    title: str
    document_id: str | None
    document_version: str | None
    source_uri: str | None


@dataclass(frozen=True)
class RetrievalSummary:
    """Content-free retrieval facts returned with a query result."""

    mode: str
    attempts: int
    fallback: str | None


@dataclass(frozen=True)
class QueryResult:
    """Presentation-neutral result produced from one completed graph run."""

    answer: str
    route: str
    conversation_id: str | None
    citations: tuple[Citation, ...]
    retrieval: RetrievalSummary
    snippets: tuple[str, ...]
    hits: tuple[ScoredChunk, ...]
    search_query: str
    search_attempts: tuple[str, ...]
    state: Mapping[str, object] = field(repr=False, compare=False)

    def __post_init__(self) -> None:
        object.__setattr__(self, "state", MappingProxyType(dict(self.state)))


@dataclass(frozen=True)
class QueryEvent:
    """One stable application-stage event emitted during a streaming query."""

    stage: str
    values: Mapping[str, object] = field(default_factory=dict)
    result: QueryResult | None = None

    def __post_init__(self) -> None:
        object.__setattr__(self, "values", MappingProxyType(dict(self.values)))


@dataclass(frozen=True)
class RetrievalRuntimeStatus:
    """Sanitized readiness information for one retrieval mode."""

    mode: str
    available: bool
    active_source: str
    fallback: str | None
