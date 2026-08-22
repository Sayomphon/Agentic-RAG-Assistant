"""Bounded, sanitized background ingestion jobs for the Phase 3 API."""

from __future__ import annotations

import contextvars
import json
import os
import re
import threading
import uuid
from collections.abc import Callable, Mapping
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field, replace
from datetime import datetime, timezone
from pathlib import Path
from types import MappingProxyType
from typing import Protocol

from src.api.metrics import RuntimeMetrics
from src.ingestion.embedder import LocalCorpusCacheEmbedder, OpenAIBatchEmbedder
from src.ingestion.pipeline import (
    IngestionReport,
    ingestion_failure_code,
    run_ingestion,
)
from src.ingestion.qdrant_store import QdrantStore, build_qdrant_client
from src.observability.tracing import current_tracing
from src.retrievers.base import load_chunks

INGESTION_JOB_CONFIG_VERSION = "phase3-ingestion-job-v1"
_JOB_STATUSES = frozenset(
    {
        "submitted",
        "running",
        "succeeded",
        "failed",
        "partially_succeeded",
        "cancelled",
    }
)
_JOB_ID_PATTERN = re.compile(r"^[a-f0-9]{32}$")
_SOURCE_SUFFIXES = frozenset({".txt"})


def _utc_now() -> datetime:
    """Return an aware UTC timestamp."""
    return datetime.now(timezone.utc)


def _timestamp(value: datetime | None) -> str | None:
    """Render one timestamp in stable UTC form."""
    if value is None:
        return None
    return value.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


def _parse_timestamp(value: object, *, optional: bool) -> datetime | None:
    """Parse one persisted job timestamp without accepting naive time."""
    if value is None and optional:
        return None
    if not isinstance(value, str):
        raise ValueError("Job timestamp is invalid.")
    parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise ValueError("Job timestamp must be timezone-aware.")
    return parsed.astimezone(timezone.utc)


@dataclass(frozen=True)
class IngestionJob:
    """Immutable sanitized state for one background ingestion job."""

    job_id: str
    source: str
    source_path: Path
    tenant_id: str
    submitted_by: str
    dry_run: bool
    status: str
    submitted_at: datetime
    started_at: datetime | None = None
    ended_at: datetime | None = None
    counts: Mapping[str, int] = field(default_factory=dict)
    error_code: str | None = None
    error_summary: str | None = None
    config_version: str = INGESTION_JOB_CONFIG_VERSION

    def __post_init__(self) -> None:
        if not _JOB_ID_PATTERN.fullmatch(self.job_id):
            raise ValueError("Ingestion job ID is invalid.")
        if self.status not in _JOB_STATUSES:
            raise ValueError("Ingestion job status is invalid.")
        if not self.source or not self.tenant_id or not self.submitted_by:
            raise ValueError("Ingestion job identity fields must not be blank.")
        if self.submitted_at.tzinfo is None or self.submitted_at.utcoffset() is None:
            raise ValueError("Ingestion submission time must be timezone-aware.")
        if any(value < 0 for value in self.counts.values()):
            raise ValueError("Ingestion job counts must not be negative.")
        object.__setattr__(self, "counts", MappingProxyType(dict(self.counts)))

    def to_dict(self) -> dict[str, object]:
        """Return the persisted and API-safe representation."""
        return {
            "schema_version": "enterprise-api-ingestion-job-v1",
            "job_id": self.job_id,
            "source": self.source,
            "tenant_id": self.tenant_id,
            "submitted_by": self.submitted_by,
            "dry_run": self.dry_run,
            "status": self.status,
            "submitted_at": _timestamp(self.submitted_at),
            "started_at": _timestamp(self.started_at),
            "ended_at": _timestamp(self.ended_at),
            "counts": dict(self.counts),
            "error_code": self.error_code,
            "error_summary": self.error_summary,
            "config_version": self.config_version,
        }

    @classmethod
    def from_dict(cls, value: Mapping[str, object], *, source_path: Path) -> IngestionJob:
        """Validate one sanitized persisted job record."""
        expected = {
            "schema_version",
            "job_id",
            "source",
            "tenant_id",
            "submitted_by",
            "dry_run",
            "status",
            "submitted_at",
            "started_at",
            "ended_at",
            "counts",
            "error_code",
            "error_summary",
            "config_version",
        }
        if set(value) != expected or value.get("schema_version") != (
            "enterprise-api-ingestion-job-v1"
        ):
            raise ValueError("Persisted ingestion job schema is invalid.")
        counts = value.get("counts")
        if not isinstance(counts, dict) or any(
            not isinstance(key, str)
            or isinstance(count, bool)
            or not isinstance(count, int)
            for key, count in counts.items()
        ):
            raise ValueError("Persisted ingestion job counts are invalid.")
        text_fields = {
            name: value.get(name)
            for name in ("job_id", "source", "tenant_id", "submitted_by", "status")
        }
        if any(not isinstance(item, str) for item in text_fields.values()):
            raise ValueError("Persisted ingestion job identity is invalid.")
        dry_run = value.get("dry_run")
        if not isinstance(dry_run, bool):
            raise ValueError("Persisted ingestion job dry_run is invalid.")
        optional_text = {}
        for name in ("error_code", "error_summary"):
            item = value.get(name)
            if item is not None and not isinstance(item, str):
                raise ValueError("Persisted ingestion error metadata is invalid.")
            optional_text[name] = item
        config_version = value.get("config_version")
        if not isinstance(config_version, str) or not config_version:
            raise ValueError("Persisted ingestion config version is invalid.")
        return cls(
            job_id=text_fields["job_id"],  # type: ignore[arg-type]
            source=text_fields["source"],  # type: ignore[arg-type]
            source_path=source_path,
            tenant_id=text_fields["tenant_id"],  # type: ignore[arg-type]
            submitted_by=text_fields["submitted_by"],  # type: ignore[arg-type]
            dry_run=dry_run,
            status=text_fields["status"],  # type: ignore[arg-type]
            submitted_at=_parse_timestamp(  # type: ignore[arg-type]
                value.get("submitted_at"),
                optional=False,
            ),
            started_at=_parse_timestamp(value.get("started_at"), optional=True),
            ended_at=_parse_timestamp(value.get("ended_at"), optional=True),
            counts=counts,
            error_code=optional_text["error_code"],  # type: ignore[arg-type]
            error_summary=optional_text["error_summary"],  # type: ignore[arg-type]
            config_version=config_version,
        )


class IngestionJobStore:
    """Atomic owner-readable JSON state store for single-process Phase 3 jobs."""

    def __init__(self, directory: Path) -> None:
        """Bind a job directory without creating it until the first write."""
        self.directory = directory
        self._lock = threading.Lock()

    def save(self, job: IngestionJob) -> None:
        """Atomically persist one sanitized job record."""
        path = self._path(job.job_id)
        temporary = path.with_name(f".{job.job_id}.{uuid.uuid4().hex}.tmp")
        content = json.dumps(job.to_dict(), ensure_ascii=False, indent=2) + "\n"
        with self._lock:
            self.directory.mkdir(parents=True, exist_ok=True)
            self.directory.chmod(0o700)
            temporary.write_text(content, encoding="utf-8")
            temporary.chmod(0o600)
            os.replace(temporary, path)
            path.chmod(0o600)

    def get(self, job_id: str, *, source_root: Path) -> IngestionJob | None:
        """Load one job or return ``None`` when its safe ID is unknown."""
        path = self._path(job_id)
        with self._lock:
            if not path.is_file():
                return None
            try:
                value = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError) as exc:
                raise ValueError("Persisted ingestion job is unreadable.") from exc
        if not isinstance(value, dict) or not isinstance(value.get("source"), str):
            raise ValueError("Persisted ingestion job is invalid.")
        source_path = (source_root.resolve(strict=True) / value["source"]).resolve(
            strict=False
        )
        if not source_path.is_relative_to(source_root.resolve(strict=True)):
            raise ValueError("Persisted ingestion source escapes the configured root.")
        return IngestionJob.from_dict(value, source_path=source_path)

    def list_job_ids(self) -> tuple[str, ...]:
        """Return deterministic safe IDs present in the state directory."""
        if not self.directory.is_dir():
            return ()
        return tuple(
            sorted(
                path.stem
                for path in self.directory.glob("*.json")
                if _JOB_ID_PATTERN.fullmatch(path.stem)
            )
        )

    def _path(self, job_id: str) -> Path:
        """Resolve a validated job ID beneath the configured state directory."""
        if not _JOB_ID_PATTERN.fullmatch(job_id):
            raise ValueError("Ingestion job ID is invalid.")
        return self.directory / f"{job_id}.json"


def resolve_ingestion_source(source: str, root: Path) -> Path:
    """Resolve a local source beneath one configured ingestion root.

    Args:
        source: Relative file or directory identifier from the API request.
        root: Trusted server-side source root.

    Returns:
        Existing resolved source contained by ``root``.

    Raises:
        ValueError: If the source is broad, hidden, unsupported or escapes the root.
        FileNotFoundError: If the accepted relative source does not exist.
    """
    if not isinstance(source, str) or not source.strip():
        raise ValueError("Ingestion source must not be blank.")
    normalized = source.strip().replace("\\", "/")
    relative = Path(normalized)
    if relative.is_absolute() or normalized in {".", ".."}:
        raise ValueError("Ingestion source must be a bounded relative path.")
    if any(part in {"", ".", ".."} or part.startswith(".") for part in relative.parts):
        raise ValueError("Ingestion source contains an unsafe path component.")
    root_path = root.resolve(strict=True)
    candidate = (root_path / relative).resolve(strict=False)
    if not candidate.is_relative_to(root_path):
        raise ValueError("Ingestion source escapes the configured root.")
    if not candidate.exists():
        raise FileNotFoundError("Ingestion source does not exist.")
    if candidate.is_file() and candidate.suffix.lower() not in _SOURCE_SUFFIXES:
        raise ValueError("Ingestion source file type is not supported.")
    if not candidate.is_file() and not candidate.is_dir():
        raise ValueError("Ingestion source must be a regular file or directory.")
    if candidate.is_dir() and not any(candidate.glob("*.txt")):
        raise ValueError("Ingestion source directory contains no supported files.")
    return candidate


class IngestionWorker(Protocol):
    """Injected synchronous ingestion boundary used by the job manager."""

    def __call__(self, job: IngestionJob) -> IngestionReport:
        """Execute one validated job and return a sanitized report."""
        ...


class IngestionQueueFull(RuntimeError):
    """Raised before persistence when the bounded job queue is full."""


class _DryRunEmbedder:
    """Prevent accidental provider access during an API dry run."""

    requires_external_transfer = False

    def embed_texts(self, texts: object, *, batch_size: int) -> object:
        """Fail if the ingestion dry-run contract attempts embedding."""
        del texts, batch_size
        raise AssertionError("dry-run must never request embeddings")


class DefaultIngestionWorker:
    """Adapt the existing deterministic Phase 1 pipeline to a background job."""

    def __init__(self) -> None:
        """Capture trusted ingestion and storage settings from central config."""
        from src.config import (
            API_ALLOW_CORPUS_EMBEDDINGS,
            API_INGESTION_ACL_GROUPS,
            API_INGESTION_CLASSIFICATION,
            EMBEDDING_CACHE_DIR,
            EMBEDDING_MODEL,
            QDRANT_API_KEY,
            QDRANT_COLLECTION,
            QDRANT_TIMEOUT_SECONDS,
            QDRANT_URL,
        )

        self._allow_corpus_embeddings = API_ALLOW_CORPUS_EMBEDDINGS
        self._acl_groups = API_INGESTION_ACL_GROUPS
        self._classification = API_INGESTION_CLASSIFICATION
        self._embedding_cache_dir = EMBEDDING_CACHE_DIR
        self._embedding_model = EMBEDDING_MODEL
        self._qdrant_api_key = QDRANT_API_KEY
        self._qdrant_collection = QDRANT_COLLECTION
        self._qdrant_timeout_seconds = QDRANT_TIMEOUT_SECONDS
        self._qdrant_url = QDRANT_URL

    def __call__(self, job: IngestionJob) -> IngestionReport:
        """Run one job with tenant and transfer policy fixed by trusted state."""
        client = build_qdrant_client(
            url=self._qdrant_url,
            api_key=self._qdrant_api_key,
            timeout_seconds=self._qdrant_timeout_seconds,
        )
        try:
            if job.dry_run:
                embedder = _DryRunEmbedder()
            elif self._allow_corpus_embeddings:
                embedder = OpenAIBatchEmbedder(model=self._embedding_model)
            else:
                embedder = LocalCorpusCacheEmbedder.from_chunks(
                    load_chunks(str(job.source_path)),
                    model=self._embedding_model,
                    cache_dir=self._embedding_cache_dir,
                )
            return run_ingestion(
                source=job.source_path,
                tenant_id=job.tenant_id,
                store=QdrantStore(client, self._qdrant_collection),
                embedder=embedder,
                dry_run=job.dry_run,
                allow_corpus_embeddings=self._allow_corpus_embeddings,
                classification=self._classification,
                acl_groups=self._acl_groups,
                job_id=job.job_id,
            )
        finally:
            client.close()


class IngestionJobManager:
    """Single-process bounded job executor with persistent sanitized state."""

    def __init__(
        self,
        *,
        source_root: Path,
        store: IngestionJobStore,
        worker: IngestionWorker,
        max_workers: int,
        max_pending_jobs: int,
        metrics: RuntimeMetrics,
        now: Callable[[], datetime] = _utc_now,
    ) -> None:
        """Initialize a bounded manager around injected side-effect adapters."""
        if max_workers <= 0 or max_pending_jobs <= 0:
            raise ValueError("Ingestion worker and queue limits must be greater than zero.")
        self.source_root = source_root.resolve(strict=True)
        self.store = store
        self._worker = worker
        self._metrics = metrics
        self._now = now
        self._executor = ThreadPoolExecutor(
            max_workers=max_workers,
            thread_name_prefix="rag-ingestion",
        )
        self._capacity = threading.BoundedSemaphore(max_pending_jobs)

    def submit(
        self,
        *,
        source: str,
        tenant_id: str,
        submitted_by: str,
        dry_run: bool,
    ) -> IngestionJob:
        """Validate, persist and enqueue one ingestion job."""
        source_path = resolve_ingestion_source(source, self.source_root)
        if not self._capacity.acquire(blocking=False):
            raise IngestionQueueFull("Ingestion queue is full.")
        normalized_source = source_path.relative_to(self.source_root).as_posix()
        job = IngestionJob(
            job_id=uuid.uuid4().hex,
            source=normalized_source,
            source_path=source_path,
            tenant_id=tenant_id,
            submitted_by=submitted_by,
            dry_run=dry_run,
            status="submitted",
            submitted_at=self._now(),
        )
        try:
            self.store.save(job)
            self._metrics.increment("ingestion_submitted_total")
            worker_context = contextvars.copy_context()
            self._executor.submit(worker_context.run, self._run, job)
        except Exception:
            self._capacity.release()
            raise
        return job

    def get(self, job_id: str) -> IngestionJob | None:
        """Return current persisted job state."""
        return self.store.get(job_id, source_root=self.source_root)

    def recover_interrupted(self) -> int:
        """Mark pre-restart submitted/running records failed deterministically."""
        recovered = 0
        for job_id in self.store.list_job_ids():
            try:
                job = self.get(job_id)
            except (FileNotFoundError, ValueError):
                continue
            if job is None or job.status not in {"submitted", "running"}:
                continue
            self.store.save(
                replace(
                    job,
                    status="failed",
                    ended_at=self._now(),
                    error_code="WORKER_INTERRUPTED",
                    error_summary="The ingestion worker stopped before completion.",
                )
            )
            self._metrics.increment("ingestion_failed_total")
            recovered += 1
        return recovered

    def close(self) -> None:
        """Reject queued jobs and release worker resources during shutdown."""
        self._executor.shutdown(wait=False, cancel_futures=True)

    def _run(self, job: IngestionJob) -> None:
        """Execute one submitted job and persist a terminal sanitized state."""
        tracing = current_tracing()
        try:
            with tracing.span(
                "rag.ingestion.job",
                attributes={
                    "rag.config_version": job.config_version,
                    "rag.dry_run": job.dry_run,
                },
            ) as span:
                running = replace(job, status="running", started_at=self._now())
                self.store.save(running)
                try:
                    report = self._worker(running)
                except Exception as exc:
                    error_code = ingestion_failure_code(exc)
                    failed = replace(
                        running,
                        status="failed",
                        ended_at=self._now(),
                        error_code=error_code,
                        error_summary="The ingestion job could not be completed.",
                    )
                    self.store.save(failed)
                    self._metrics.increment("ingestion_failed_total")
                    tracing.set_attributes(
                        span,
                        {"rag.status": "failed", "rag.reason_code": error_code},
                    )
                    return
                counts = {
                    "parsed_documents": report.parsed_documents,
                    "parsed_chunks": report.parsed_chunks,
                    "warnings": report.warnings,
                    "new": report.new,
                    "changed": report.changed,
                    "unchanged": report.unchanged,
                    "deleted": report.deleted,
                    "metadata_refreshed": report.metadata_refreshed,
                    "embedding_api_calls": report.embedding_api_calls,
                    "embedding_tokens": report.embedding_tokens,
                }
                succeeded = replace(
                    running,
                    status="succeeded",
                    ended_at=self._now(),
                    counts=counts,
                )
                self.store.save(succeeded)
                self._metrics.increment("ingestion_succeeded_total")
                for outcome, count in (
                    ("new", report.new),
                    ("changed", report.changed),
                    ("unchanged", report.unchanged),
                    ("deleted", report.deleted),
                ):
                    self._metrics.increment_labeled(
                        "ingestion_documents_total",
                        {"outcome": outcome},
                        amount=count,
                    )
                self._metrics.record_provider_tokens(
                    component="ingestion_embedding",
                    usage={"total": report.embedding_tokens},
                )
                self._metrics.observe(
                    "ingestion_duration_ms",
                    report.duration_ms,
                    {"status": "dry_run" if report.dry_run else "succeeded"},
                )
                tracing.set_attributes(
                    span,
                    {
                        "rag.status": "succeeded",
                        "rag.document_count": report.parsed_documents,
                        "rag.api_call_count": report.embedding_api_calls,
                        "rag.total_tokens": report.embedding_tokens,
                        "rag.new_count": report.new,
                        "rag.changed_count": report.changed,
                        "rag.unchanged_count": report.unchanged,
                        "rag.deleted_count": report.deleted,
                        "rag.duration_ms": report.duration_ms,
                    },
                )
        finally:
            self._capacity.release()


def build_ingestion_job_manager(metrics: RuntimeMetrics) -> IngestionJobManager:
    """Build the default bounded manager from central trusted configuration."""
    from src.config import (
        API_INGESTION_JOB_DIR,
        API_INGESTION_MAX_PENDING_JOBS,
        API_INGESTION_SOURCE_ROOT,
        API_INGESTION_WORKERS,
    )

    return IngestionJobManager(
        source_root=Path(API_INGESTION_SOURCE_ROOT),
        store=IngestionJobStore(Path(API_INGESTION_JOB_DIR)),
        worker=DefaultIngestionWorker(),
        max_workers=API_INGESTION_WORKERS,
        max_pending_jobs=API_INGESTION_MAX_PENDING_JOBS,
        metrics=metrics,
    )
