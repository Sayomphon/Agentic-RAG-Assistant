"""Strict versioned HTTP schemas for Enterprise Phase 3."""

from __future__ import annotations

from datetime import datetime
import re
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from src.config import (
    API_DEFAULT_SEARCH_MODE,
    API_MAX_CONVERSATION_ID_CHARS,
    API_MAX_QUERY_CHARS,
    API_MAX_TOP_K,
    TOP_K,
)

_CONVERSATION_ID_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:-]*$")
SearchMode = Literal[
    "keyword",
    "semantic",
    "semantic_local",
    "hybrid",
    "hybrid_local",
    "qdrant",
    "enterprise",
]


class RetrievalOptions(BaseModel):
    """Allowlisted retrieval controls accepted from an API client."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    mode: SearchMode = API_DEFAULT_SEARCH_MODE  # type: ignore[assignment]
    top_k: int = Field(default=min(TOP_K, API_MAX_TOP_K), ge=1, le=API_MAX_TOP_K)


class QueryRequest(BaseModel):
    """Version 1 query body; authorization claims are deliberately absent."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    query: str = Field(min_length=1, max_length=API_MAX_QUERY_CHARS)
    conversation_id: str | None = Field(
        default=None,
        min_length=1,
        max_length=API_MAX_CONVERSATION_ID_CHARS,
    )
    retrieval: RetrievalOptions = Field(default_factory=RetrievalOptions)

    @field_validator("query")
    @classmethod
    def validate_query(cls, value: str) -> str:
        """Trim surrounding whitespace and reject an effectively blank query."""
        normalized = value.strip()
        if not normalized:
            raise ValueError("query must not be blank.")
        return normalized

    @field_validator("conversation_id")
    @classmethod
    def validate_conversation_id(cls, value: str | None) -> str | None:
        """Accept only bounded correlation-safe conversation identities."""
        if value is None:
            return None
        normalized = value.strip()
        if not _CONVERSATION_ID_PATTERN.fullmatch(normalized):
            raise ValueError("conversation_id contains unsupported characters.")
        return normalized


class CitationResponse(BaseModel):
    """One source identity returned without snippet content."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    title: str
    document_id: str | None
    document_version: str | None
    source_uri: str | None


class RetrievalResponse(BaseModel):
    """Content-free retrieval metadata for one answer."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    mode: SearchMode
    attempts: int = Field(ge=0)
    fallback: str | None


class QueryResponse(BaseModel):
    """Version 1 query response."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    request_id: str
    trace_id: str
    conversation_id: str | None
    answer: str
    route: Literal["kb_query", "direct"]
    citations: list[CitationResponse]
    retrieval: RetrievalResponse


class ErrorDetail(BaseModel):
    """Stable machine-readable error information."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    code: str
    message: str
    retryable: bool


class ErrorResponse(BaseModel):
    """Canonical API error envelope."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    request_id: str
    error: ErrorDetail


class HealthResponse(BaseModel):
    """Content-free liveness or readiness response."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    status: Literal["ok", "not_ready"]
    checks: dict[str, str]


class IngestionJobRequest(BaseModel):
    """Safe ingestion submission body without tenant or transfer controls."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    source: str = Field(min_length=1, max_length=512)
    dry_run: bool = True

    @field_validator("source")
    @classmethod
    def validate_source(cls, value: str) -> str:
        """Trim source identity while filesystem policy stays server-side."""
        normalized = value.strip()
        if not normalized:
            raise ValueError("source must not be blank.")
        return normalized


class IngestionJobResponse(BaseModel):
    """Sanitized status for one background ingestion job."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    job_id: str
    source: str
    tenant_id: str
    submitted_by: str
    dry_run: bool
    status: Literal[
        "submitted",
        "running",
        "succeeded",
        "failed",
        "partially_succeeded",
        "cancelled",
    ]
    submitted_at: datetime
    started_at: datetime | None
    ended_at: datetime | None
    counts: dict[str, int]
    error_code: str | None
    error_summary: str | None
    config_version: str


class FeedbackRequest(BaseModel):
    """Content-free feedback body correlated to one owned successful trace."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    trace_id: str = Field(pattern=r"^[0-9a-f]{32}$")
    rating: Literal["positive", "negative"]
    reason_code: Literal[
        "helpful",
        "not_relevant",
        "incomplete",
        "incorrect",
        "citation_issue",
        "not_found_issue",
        "unsafe_response",
    ]
    @model_validator(mode="after")
    def validate_rating_reason(self) -> FeedbackRequest:
        """Require positive/helpful or negative/problem reason consistency."""
        if (self.rating == "positive") != (self.reason_code == "helpful"):
            raise ValueError("rating and reason_code are inconsistent.")
        return self


class FeedbackResponse(BaseModel):
    """Persisted content-free feedback acknowledgement."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    feedback_id: str
    trace_id: str
    rating: Literal["positive", "negative"]
    reason_code: str
    route: Literal["kb_query", "direct"]
    retrieval_mode: SearchMode
    submitted_at: datetime
