"""Content-free feedback persistence and trace ownership for Phase 4."""

from __future__ import annotations

import json
import re
import threading
import uuid
from dataclasses import asdict, dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Callable

FEEDBACK_SCHEMA_VERSION = "enterprise-feedback-v1"
FEEDBACK_RATINGS = frozenset({"positive", "negative"})
FEEDBACK_REASON_CODES = frozenset(
    {
        "helpful",
        "not_relevant",
        "incomplete",
        "incorrect",
        "citation_issue",
        "not_found_issue",
        "unsafe_response",
    }
)
FEEDBACK_ROUTES = frozenset({"kb_query", "direct"})
FEEDBACK_MODES = frozenset(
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
_TRACE_ID_PATTERN = re.compile(r"^[0-9a-f]{32}$")
_PRINCIPAL_HASH_PATTERN = re.compile(r"^[0-9a-f]{64}$")


class FeedbackTraceNotOwned(LookupError):
    """Raised when a trace is unknown or belongs to another principal."""


class FeedbackAlreadySubmitted(RuntimeError):
    """Raised when an owned trace already has one feedback event."""


@dataclass(frozen=True)
class _OwnedTrace:
    """Ephemeral ownership and trusted runtime dimensions for one trace."""

    principal_hash: str
    registered_at: datetime
    route: str
    retrieval_mode: str
    submitted: bool = False


@dataclass(frozen=True)
class FeedbackRecord:
    """One persisted feedback event without business content or identity."""

    schema_version: str
    feedback_id: str
    trace_id: str
    rating: str
    reason_code: str
    route: str
    retrieval_mode: str
    submitted_at: str

    def to_dict(self) -> dict[str, object]:
        """Return a detached JSON-compatible record."""
        return asdict(self)


class FeedbackStore:
    """Single-replica bounded store with in-memory principal ownership."""

    def __init__(
        self,
        root: Path,
        *,
        max_records: int,
        max_age_days: int,
        now: Callable[[], datetime] | None = None,
    ) -> None:
        """Initialize owner-readable storage and bounded retention policy.

        Args:
            root: Local directory for content-free JSON records.
            max_records: Maximum persisted record count.
            max_age_days: Maximum record and ownership age.
            now: Injectable aware UTC clock.
        """
        if max_records <= 0 or max_age_days <= 0:
            raise ValueError("Feedback retention settings must be greater than zero.")
        self.root = root
        self._max_records = max_records
        self._max_age = timedelta(days=max_age_days)
        self._now = now or (lambda: datetime.now(timezone.utc))
        self._lock = threading.Lock()
        self._ownership: dict[str, _OwnedTrace] = {}
        self.root.mkdir(parents=True, exist_ok=True)
        self.root.chmod(0o700)

    def register_trace(
        self,
        trace_id: str,
        principal_hash: str,
        *,
        route: str,
        retrieval_mode: str,
    ) -> None:
        """Register successful-query ownership without persisting identity."""
        self._validate_identity(trace_id, principal_hash)
        self._validate_runtime_dimensions(route, retrieval_mode)
        now = self._aware_now()
        with self._lock:
            self._prune_ownership(now)
            if trace_id not in self._ownership and len(self._ownership) >= self._max_records:
                oldest = min(
                    self._ownership,
                    key=lambda key: (self._ownership[key].registered_at, key),
                )
                del self._ownership[oldest]
            self._ownership[trace_id] = _OwnedTrace(
                principal_hash=principal_hash,
                registered_at=now,
                route=route,
                retrieval_mode=retrieval_mode,
            )

    def submit(
        self,
        *,
        trace_id: str,
        principal_hash: str,
        rating: str,
        reason_code: str,
    ) -> FeedbackRecord:
        """Persist one owned, schema-bounded feedback event atomically."""
        self._validate_identity(trace_id, principal_hash)
        self._validate_feedback(rating, reason_code)
        now = self._aware_now()
        with self._lock:
            self._prune_ownership(now)
            owner = self._ownership.get(trace_id)
            if owner is None or owner.principal_hash != principal_hash:
                raise FeedbackTraceNotOwned("Feedback trace is not owned.")
            if owner.submitted:
                raise FeedbackAlreadySubmitted("Feedback was already submitted.")
            self._prune_files(now)
            self._enforce_capacity()
            record = FeedbackRecord(
                schema_version=FEEDBACK_SCHEMA_VERSION,
                feedback_id=uuid.uuid4().hex,
                trace_id=trace_id,
                rating=rating,
                reason_code=reason_code,
                route=owner.route,
                retrieval_mode=owner.retrieval_mode,
                submitted_at=now.isoformat().replace("+00:00", "Z"),
            )
            self._write_atomic(record)
            self._ownership[trace_id] = _OwnedTrace(
                principal_hash=owner.principal_hash,
                registered_at=owner.registered_at,
                route=owner.route,
                retrieval_mode=owner.retrieval_mode,
                submitted=True,
            )
            return record

    def _aware_now(self) -> datetime:
        """Return normalized UTC from the injected aware clock."""
        now = self._now()
        if now.tzinfo is None or now.utcoffset() is None:
            raise ValueError("Feedback clock must return an aware datetime.")
        return now.astimezone(timezone.utc)

    @staticmethod
    def _validate_identity(trace_id: str, principal_hash: str) -> None:
        """Validate correlation and one-way principal identities."""
        if not _TRACE_ID_PATTERN.fullmatch(trace_id):
            raise ValueError("Feedback trace ID is invalid.")
        if not _PRINCIPAL_HASH_PATTERN.fullmatch(principal_hash):
            raise ValueError("Feedback principal hash is invalid.")

    @staticmethod
    def _validate_feedback(
        rating: str,
        reason_code: str,
    ) -> None:
        """Validate finite feedback dimensions and rating consistency."""
        if rating not in FEEDBACK_RATINGS or reason_code not in FEEDBACK_REASON_CODES:
            raise ValueError("Feedback rating or reason code is invalid.")
        if (rating == "positive") != (reason_code == "helpful"):
            raise ValueError("Feedback rating and reason code are inconsistent.")

    @staticmethod
    def _validate_runtime_dimensions(route: str, retrieval_mode: str) -> None:
        """Validate server-derived runtime dimensions before registration."""
        if route not in FEEDBACK_ROUTES:
            raise ValueError("Feedback route is invalid.")
        if retrieval_mode not in FEEDBACK_MODES:
            raise ValueError("Feedback retrieval mode is invalid.")

    def _prune_ownership(self, now: datetime) -> None:
        """Remove expired in-memory ownership without exposing identities."""
        expired = [
            trace_id
            for trace_id, owned in self._ownership.items()
            if now - owned.registered_at > self._max_age
        ]
        for trace_id in expired:
            del self._ownership[trace_id]

    def _prune_files(self, now: datetime) -> None:
        """Delete local records beyond the explicit age-retention bound."""
        cutoff = now.timestamp() - self._max_age.total_seconds()
        for path in self.root.glob("*.json"):
            if path.stat().st_mtime < cutoff:
                path.unlink()

    def _enforce_capacity(self) -> None:
        """Evict oldest records until one bounded write slot is available."""
        records = sorted(
            self.root.glob("*.json"),
            key=lambda path: (path.stat().st_mtime_ns, path.name),
        )
        for path in records[: max(0, len(records) - self._max_records + 1)]:
            path.unlink()

    def _write_atomic(self, record: FeedbackRecord) -> None:
        """Write one unique record via owner-only temporary replacement."""
        path = self.root / f"{record.feedback_id}.json"
        temporary = self.root / f".{record.feedback_id}.tmp"
        with temporary.open("x", encoding="utf-8") as handle:
            handle.write(
                json.dumps(record.to_dict(), ensure_ascii=False, sort_keys=True)
                + "\n"
            )
        temporary.chmod(0o600)
        temporary.replace(path)
        path.chmod(0o600)


def build_feedback_store() -> FeedbackStore:
    """Build the local Phase 4 store from central trusted configuration."""
    from src.config import (
        API_FEEDBACK_DIR,
        API_FEEDBACK_MAX_AGE_DAYS,
        API_FEEDBACK_MAX_RECORDS,
    )

    return FeedbackStore(
        Path(API_FEEDBACK_DIR),
        max_records=API_FEEDBACK_MAX_RECORDS,
        max_age_days=API_FEEDBACK_MAX_AGE_DAYS,
    )
