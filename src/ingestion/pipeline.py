"""Incremental Qdrant ingestion service and command-line interface."""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import time
import uuid
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Sequence

from src.config import (
    CHUNKING_VERSION,
    DEFAULT_TENANT_ID,
    EMBEDDING_CACHE_DIR,
    EMBEDDING_MODEL,
    EMBEDDING_VERSION,
    INGESTION_BATCH_SIZE,
    INGESTION_DELETE_MODE,
    INGESTION_PROMPT_INJECTION_POLICY,
    INGESTION_SECURITY_SCAN_MAX_CHARS,
    QDRANT_API_KEY,
    QDRANT_COLLECTION,
    QDRANT_TIMEOUT_SECONDS,
    QDRANT_URL,
)
from src.ingestion.diff import compute_incremental_diff
from src.ingestion.embedder import (
    BatchEmbedder,
    EmbeddingError,
    LocalCorpusCacheEmbedder,
    OpenAIBatchEmbedder,
)
from src.ingestion.qdrant_store import (
    QdrantStore,
    QdrantStoreError,
    build_qdrant_client,
)
from src.ingestion.records import build_chunk_records
from src.observability.tracing import current_tracing
from src.security.prompt_injection import scan_prompt_injection

_REPORT_SCHEMA = "enterprise-ingestion-report-v1"
_DEFAULT_REPORT_DIR = Path(".cache/ingestion/jobs")
_JOB_ID_PATTERN = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,127}")


class CorpusTransferApprovalRequired(PermissionError):
    """Raised before external embeddings when consent is not explicit."""


class PromptInjectionBlocked(PermissionError):
    """Raised before side effects when protected-ingestion scanning blocks."""


@dataclass(frozen=True)
class IngestionReport:
    schema_version: str
    job_id: str
    status: str
    dry_run: bool
    tenant_id: str
    collection: str
    source_scope_hash: str
    corpus_hash: str
    parsed_documents: int
    parsed_chunks: int
    warnings: int
    new: int
    changed: int
    unchanged: int
    deleted: int
    metadata_refreshed: int
    embedding_api_calls: int
    embedding_tokens: int
    vector_size: int
    upsert_latency_ms: float
    duration_ms: float
    error_code: str | None = None
    security_findings: int = 0
    security_finding_codes: tuple[str, ...] = ()

    def to_dict(self) -> dict[str, object]:
        return asdict(self)


class _DryRunEmbedder:
    """Marker ensuring the CLI dry-run never initializes an API client."""

    requires_external_transfer = False

    def embed_texts(self, texts, *, batch_size: int):
        raise AssertionError("dry-run must never request embeddings")


def _validated_job_id(job_id: str) -> str:
    if not _JOB_ID_PATTERN.fullmatch(job_id):
        raise ValueError(
            "job_id must contain only letters, numbers, dot, underscore, or hyphen."
        )
    return job_id


def _scope_hash(scope: str) -> str:
    import hashlib

    return f"sha256:{hashlib.sha256(scope.encode('utf-8')).hexdigest()}"


def run_ingestion(
    *,
    source: str | Path,
    tenant_id: str,
    store: QdrantStore,
    embedder: BatchEmbedder,
    dry_run: bool,
    allow_corpus_embeddings: bool,
    classification: str = "internal",
    acl_groups: tuple[str, ...] = (),
    allow_empty_source: bool = False,
    batch_size: int = INGESTION_BATCH_SIZE,
    delete_mode: str = INGESTION_DELETE_MODE,
    chunking_version: str = CHUNKING_VERSION,
    embedding_model: str = EMBEDDING_MODEL,
    embedding_version: str = EMBEDDING_VERSION,
    job_id: str | None = None,
    prompt_injection_policy: str = INGESTION_PROMPT_INJECTION_POLICY,
    security_scan_max_chars: int = INGESTION_SECURITY_SCAN_MAX_CHARS,
) -> IngestionReport:
    """Build, compare, embed, and apply one idempotent ingestion run."""
    started = time.perf_counter()
    resolved_job_id = _validated_job_id(job_id or str(uuid.uuid4()))
    built = build_chunk_records(
        source,
        tenant_id=tenant_id,
        classification=classification,
        acl_groups=acl_groups,
        chunking_version=chunking_version,
        embedding_model=embedding_model,
        embedding_version=embedding_version,
        allow_empty_source=allow_empty_source,
    )
    if prompt_injection_policy not in {"off", "audit", "block"}:
        raise ValueError("Prompt-injection policy must be off, audit, or block.")
    security_scan = scan_prompt_injection(
        built.records if prompt_injection_policy != "off" else (),
        max_chars_per_record=security_scan_max_chars,
    )
    if prompt_injection_policy == "block" and security_scan.has_high_risk:
        raise PromptInjectionBlocked(
            "Protected ingestion blocked suspicious instruction content."
        )
    collection_exists = store.collection_exists()
    existing = (
        store.load_existing(
            tenant_id=tenant_id,
            ingestion_scope=built.ingestion_scope,
        )
        if collection_exists
        else ()
    )
    diff = compute_incremental_diff(built.records, existing)
    counts = diff.counts()

    if dry_run:
        return IngestionReport(
            schema_version=_REPORT_SCHEMA,
            job_id=resolved_job_id,
            status="dry_run",
            dry_run=True,
            tenant_id=tenant_id,
            collection=store.collection_name,
            source_scope_hash=_scope_hash(built.ingestion_scope),
            corpus_hash=built.corpus_hash,
            parsed_documents=len(built.documents),
            parsed_chunks=len(built.records),
            warnings=len(built.warnings),
            **counts,
            metadata_refreshed=len(diff.metadata_refresh),
            embedding_api_calls=0,
            embedding_tokens=0,
            vector_size=store.vector_size() if collection_exists else 0,
            upsert_latency_ms=0.0,
            duration_ms=round((time.perf_counter() - started) * 1000, 3),
            security_findings=len(security_scan.findings),
            security_finding_codes=security_scan.codes,
        )

    if (
        diff.requires_embedding
        and embedder.requires_external_transfer
        and not allow_corpus_embeddings
    ):
        raise CorpusTransferApprovalRequired(
            "Corpus embedding requires explicit external-transfer approval."
        )

    tracing = current_tracing()
    with tracing.span(
        "rag.ingestion.embedding",
        attributes={
            "rag.batch_size": batch_size,
            "rag.embedding_count": len(diff.requires_embedding),
        },
    ) as embedding_span:
        batch = embedder.embed_texts(
            [record.embedding_text() for record in diff.requires_embedding],
            batch_size=batch_size,
        )
        tracing.set_attributes(
            embedding_span,
            {
                "rag.total_tokens": batch.total_tokens,
                "rag.result_count": len(batch.vectors),
            },
        )
    if batch.vectors:
        vector_size = batch.vector_size
    elif collection_exists:
        vector_size = store.vector_size()
    elif built.records:
        raise EmbeddingError("A new collection requires at least one embedding vector.")
    else:
        vector_size = 0

    applied = {
        "inserted": 0,
        "updated": 0,
        "skipped": len(diff.unchanged),
        "deleted": 0,
        "metadata_refreshed": 0,
        "upsert_latency_ms": 0.0,
    }
    if vector_size:
        with tracing.span(
            "rag.ingestion.upsert",
            attributes={
                "rag.batch_size": batch_size,
                "rag.candidate_count": len(diff.requires_embedding),
            },
        ) as upsert_span:
            applied = store.apply(
                diff,
                batch.vectors,
                vector_size=vector_size,
                batch_size=batch_size,
                delete_mode=delete_mode,
            )
            tracing.set_attributes(
                upsert_span,
                {
                    "rag.upserted_count": applied["inserted"]
                    + applied["updated"],
                    "rag.deleted_count": applied["deleted"],
                    "rag.duration_ms": float(applied["upsert_latency_ms"]),
                },
            )
    return IngestionReport(
        schema_version=_REPORT_SCHEMA,
        job_id=resolved_job_id,
        status="succeeded",
        dry_run=False,
        tenant_id=tenant_id,
        collection=store.collection_name,
        source_scope_hash=_scope_hash(built.ingestion_scope),
        corpus_hash=built.corpus_hash,
        parsed_documents=len(built.documents),
        parsed_chunks=len(built.records),
        warnings=len(built.warnings),
        new=applied["inserted"],
        changed=applied["updated"],
        unchanged=applied["skipped"],
        deleted=applied["deleted"],
        metadata_refreshed=applied["metadata_refreshed"],
        embedding_api_calls=batch.api_calls,
        embedding_tokens=batch.total_tokens,
        vector_size=vector_size,
        upsert_latency_ms=float(applied["upsert_latency_ms"]),
        duration_ms=round((time.perf_counter() - started) * 1000, 3),
        security_findings=len(security_scan.findings),
        security_finding_codes=security_scan.codes,
    )


def write_report(report: IngestionReport, report_dir: Path) -> Path:
    """Atomically write a sanitized owner-readable job report."""
    _validated_job_id(report.job_id)
    report_dir.mkdir(parents=True, exist_ok=True)
    path = report_dir / f"{report.job_id}.json"
    temporary = report_dir / f".{report.job_id}.tmp"
    temporary.write_text(
        json.dumps(report.to_dict(), ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    temporary.chmod(0o600)
    temporary.replace(path)
    path.chmod(0o600)
    return path


def _parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    subparsers = parser.add_subparsers(dest="command", required=True)
    for command in ("ingest", "dry-run"):
        child = subparsers.add_parser(command)
        child.add_argument("--source", required=True)
        child.add_argument("--tenant", default=DEFAULT_TENANT_ID)
        child.add_argument("--classification", default="internal")
        child.add_argument("--acl-group", action="append", default=[])
        child.add_argument("--allow-empty-source", action="store_true")
        child.add_argument("--job-id", default=None)
        child.add_argument("--report-dir", type=Path, default=_DEFAULT_REPORT_DIR)
        child.add_argument("--qdrant-url", default=QDRANT_URL)
        child.add_argument("--collection", default=QDRANT_COLLECTION)
        if command == "ingest":
            embedding_source = child.add_mutually_exclusive_group()
            embedding_source.add_argument(
                "--allow-corpus-embeddings",
                action="store_true",
            )
            embedding_source.add_argument(
                "--reuse-local-corpus-cache",
                action="store_true",
            )
    return parser.parse_args(argv)


def ingestion_failure_code(exc: BaseException) -> str:
    """Map one ingestion failure to a sanitized stable code."""
    if isinstance(exc, CorpusTransferApprovalRequired):
        return "CORPUS_TRANSFER_APPROVAL_REQUIRED"
    if isinstance(exc, PromptInjectionBlocked):
        return "PROMPT_INJECTION_BLOCKED"
    if isinstance(exc, EmbeddingError):
        return "EMBEDDING_FAILED"
    if isinstance(exc, QdrantStoreError):
        return "QDRANT_FAILED"
    if isinstance(exc, (FileNotFoundError, ValueError)):
        return "INVALID_SOURCE_OR_CONFIG"
    return "INGESTION_FAILED"


def main(argv: Sequence[str] | None = None) -> int:
    args = _parse_args(argv)
    job_id = args.job_id or str(uuid.uuid4())
    client = None
    try:
        _validated_job_id(job_id)
        client = build_qdrant_client(
            url=args.qdrant_url,
            api_key=QDRANT_API_KEY,
            timeout_seconds=QDRANT_TIMEOUT_SECONDS,
        )
        if args.command == "dry-run":
            embedder: BatchEmbedder = _DryRunEmbedder()
        elif args.reuse_local_corpus_cache:
            from src.retrievers.base import load_chunks

            embedder = LocalCorpusCacheEmbedder.from_chunks(
                load_chunks(args.source),
                model=EMBEDDING_MODEL,
                cache_dir=EMBEDDING_CACHE_DIR,
            )
        else:
            embedder = OpenAIBatchEmbedder(model=EMBEDDING_MODEL)
        report = run_ingestion(
            source=args.source,
            tenant_id=args.tenant,
            store=QdrantStore(client, args.collection),
            embedder=embedder,
            dry_run=args.command == "dry-run",
            allow_corpus_embeddings=bool(
                getattr(args, "allow_corpus_embeddings", False)
            ),
            classification=args.classification,
            acl_groups=tuple(args.acl_group),
            allow_empty_source=args.allow_empty_source,
            job_id=job_id,
        )
        write_report(report, args.report_dir)
        print(json.dumps(report.to_dict(), ensure_ascii=False, sort_keys=True))
        return 0
    except Exception as exc:
        if os.getenv("AGENTIC_RAG_DEBUG", "").strip().lower() in {"1", "true", "yes"}:
            raise
        print(f"Ingestion failed ({ingestion_failure_code(exc)}).", file=sys.stderr)
        return 1
    finally:
        if client is not None:
            client.close()


if __name__ == "__main__":
    raise SystemExit(main())
