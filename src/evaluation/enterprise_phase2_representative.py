"""Real-model project-corpus benchmark for Enterprise Phase 2.

This runner complements the deterministic synthetic security suite. It uses
the frozen 40-case Thai/English dataset, a server-backed Qdrant collection,
the protected ``EnterpriseHybridRetriever`` path, OpenAI query embeddings,
and the pinned local Primary reranker. Corpus content and ACL claims remain
local; only evaluation queries cross the provider boundary, and only after an
explicit command-line approval flag.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable, Sequence

from qdrant_client import QdrantClient

from src.config import (
    DEFAULT_TENANT_ID,
    EMBEDDING_MODEL,
    ENTERPRISE_DENSE_MIN_SCORE,
    ENTERPRISE_DENSE_CANDIDATE_K,
    ENTERPRISE_FUSION_CANDIDATE_K,
    ENTERPRISE_LEXICAL_CANDIDATE_K,
    ENTERPRISE_LEXICAL_MAX_CHUNKS,
    ENTERPRISE_LEXICAL_PAGE_SIZE,
    ENTERPRISE_MAX_TOP_K,
    ENTERPRISE_RERANK_CANDIDATE_K,
    KB_PATH,
    QDRANT_API_KEY,
    QDRANT_COLLECTION,
    QDRANT_TIMEOUT_SECONDS,
    QDRANT_URL,
    RETRIEVAL_PROFILE,
    RERANKER_BATCH_SIZE,
    RERANKER_CACHE_DIR,
    RERANKER_MAX_CANDIDATES,
    RERANKER_MAX_LENGTH,
    RERANKER_MIN_SCORE,
    RERANKER_MODEL,
    RERANKER_MODEL_REVISION,
    RERANKER_TIMEOUT_SECONDS,
    RRF_K,
    TOP_K,
)
from src.evaluation.baseline_dataset import (
    DATASET_PATH,
    DATASET_VERSION,
    BaselineCase,
    file_sha256,
    load_baseline_cases,
    validate_baseline_cases,
)
from src.evaluation.baseline_support import (
    corpus_snapshot,
    environment_snapshot,
    mode_metrics,
)
from src.evaluation.run_eval import CaseResult
from src.ingestion.embedder import OpenAIBatchEmbedder
from src.ingestion.qdrant_store import build_qdrant_client
from src.ingestion.records import BuildResult, build_chunk_records
from src.retrievers.base import ScoredChunk, load_chunks
from src.retrievers.context import ContextBuilder
from src.retrievers.enterprise import (
    ENTERPRISE_RETRIEVAL_CONFIG_VERSION,
    EnterpriseHybridRetriever,
)
from src.retrievers.reranker import CascadingReranker, LocalCrossEncoderReranker
from src.security import IdentityContext, RetrievalRequest
from src.security.qdrant_filter import build_authorization_filter

_SCHEMA_VERSION = "enterprise-phase2-project-corpus-v1"
_SECURITY_ARTIFACT = (
    Path(__file__).resolve().parents[2]
    / "artifacts"
    / "evaluation"
    / "enterprise_phase2_security_v1.json"
)
_AS_OF = datetime(2026, 8, 22, tzinfo=timezone.utc)
# Frozen Track A A5 is the measured non-regression floor on this exact
# dataset/corpus/model identity (August 2026). Production acceptance still
# requires representative anonymized enterprise queries.
_THAI_RECALL_THRESHOLD = 0.70
_ENGLISH_RECALL_THRESHOLD = 1.00


class QueryEmbeddingApprovalRequired(PermissionError):
    """Raised before a benchmark can send evaluation queries externally."""


class RepresentativeBenchmarkError(RuntimeError):
    """Sanitized benchmark precondition or execution failure."""


@dataclass(frozen=True)
class _ModeEvaluation:
    """In-memory case results plus content-free component measurements."""

    cases: tuple[CaseResult, ...]
    citation_header_validity: float
    component_latencies_ms: dict[str, tuple[float, ...]]


class _MeasuredQueryEmbedder:
    """One-query adapter retaining aggregate usage but no query text."""

    def __init__(self, embedder: OpenAIBatchEmbedder) -> None:
        self._embedder = embedder
        self.api_calls = 0
        self.total_tokens = 0

    def __call__(self, query: str) -> Sequence[float]:
        batch = self._embedder.embed_texts([query], batch_size=1)
        self.api_calls += batch.api_calls
        self.total_tokens += batch.total_tokens
        if len(batch.vectors) != 1:
            raise RepresentativeBenchmarkError(
                "Query embedding response count is invalid."
            )
        return batch.vectors[0]


def _sha256_text(value: str) -> str:
    """Return a non-reversible identifier for a local configuration value."""
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def _environment_identity() -> dict[str, object]:
    """Return a compact reproducibility identity without host/user details."""
    snapshot = environment_snapshot()
    return {
        "python_version": snapshot["python_version"],
        "python_implementation": snapshot["python_implementation"],
        "operating_system": snapshot["operating_system"],
        "operating_system_release": snapshot["operating_system_release"],
        "machine": snapshot["machine"],
        "requirements_sha256": file_sha256(
            Path(__file__).resolve().parents[2] / "requirements.txt"
        ),
    }


def _percentile(values: Sequence[float], quantile: float) -> float:
    """Return a deterministic nearest-rank percentile for aggregate latency."""
    if not values:
        return 0.0
    ordered = sorted(values)
    position = min(len(ordered) - 1, max(0, int(quantile * len(ordered) - 1)))
    return round(ordered[position], 3)


def _latency_summary(values: Sequence[float]) -> dict[str, float]:
    """Return aggregate latency without retaining a case or query identity."""
    if not values:
        return {"p50_ms": 0.0, "p95_ms": 0.0}
    return {
        "p50_ms": _percentile(values, 0.50),
        "p95_ms": _percentile(values, 0.95),
    }


def _language_recall(
    cases: Sequence[BaselineCase],
    results: Sequence[CaseResult],
    language: str,
) -> float:
    """Compute answerable recall for one declared dataset language."""
    language_by_id = {case["id"]: case["language"] for case in cases}
    selected = [
        result
        for result in results
        if result.expected and language_by_id[result.case_id] == language
    ]
    return round(
        sum(result.recall for result in selected) / len(selected)
        if selected
        else 0.0,
        6,
    )


def _evaluate_mode(
    cases: Sequence[BaselineCase],
    *,
    identity: IdentityContext,
    search: Callable[[RetrievalRequest], list[ScoredChunk]],
    top_k: int,
    retriever: EnterpriseHybridRetriever,
    include_components: bool,
) -> _ModeEvaluation:
    """Evaluate one authorized search surface without persisting case data."""
    results: list[CaseResult] = []
    citation_checks: list[bool] = []
    component_latencies: dict[str, list[float]] = {
        "lexical": [],
        "query_embedding": [],
        "vector_search": [],
        "reranker": [],
        "end_to_end": [],
    }
    context_builder = ContextBuilder()
    for case in cases:
        request = RetrievalRequest(case["query"], top_k, identity, _AS_OF)
        started = time.perf_counter()
        hits = search(request)
        elapsed_ms = (time.perf_counter() - started) * 1000
        results.append(
            CaseResult(
                case_id=case["id"],
                category=case["category"],
                expected=tuple(case["expected_titles"]),
                retrieved=tuple(hit.title for hit in hits),
                latency_ms=elapsed_ms,
            )
        )
        context = context_builder.build(hits)
        citation_checks.append(
            all(snippet.startswith("[") and "]\n" in snippet for snippet in context.snippets)
        )
        component_latencies["lexical"].append(retriever.last_lexical_ms)
        component_latencies["end_to_end"].append(elapsed_ms)
        if include_components:
            component_latencies["query_embedding"].append(
                retriever.last_query_embedding_ms
            )
            component_latencies["vector_search"].append(
                retriever.last_vector_search_ms
            )
            component_latencies["reranker"].append(retriever.last_reranker_ms)

    return _ModeEvaluation(
        cases=tuple(results),
        citation_header_validity=round(
            sum(citation_checks) / len(citation_checks) if citation_checks else 0.0,
            6,
        ),
        component_latencies_ms={
            name: tuple(values)
            for name, values in component_latencies.items()
            if values
        },
    )


def _load_security_evidence(path: Path = _SECURITY_ARTIFACT) -> dict[str, object]:
    """Load and validate the aggregate deterministic security evidence."""
    payload = json.loads(path.read_text(encoding="utf-8"))
    gates = payload.get("security_gates")
    if not isinstance(gates, dict) or not gates:
        raise RepresentativeBenchmarkError("Phase 2 security evidence is invalid.")
    if not all(bool(value) for value in gates.values()):
        raise RepresentativeBenchmarkError("Phase 2 security gates are not passing.")
    return {
        "artifact_sha256": file_sha256(path),
        "dataset_sha256": payload.get("dataset_sha256"),
        "gates_passed": True,
    }


def _validate_collection_corpus(
    client: QdrantClient,
    *,
    collection_name: str,
    identity: IdentityContext,
    built: BuildResult,
) -> dict[str, int]:
    """Verify authorized Qdrant identities without loading document content."""
    if not client.collection_exists(collection_name):
        raise RepresentativeBenchmarkError(
            "Benchmark collection does not exist; run Phase 1 ingestion first."
        )
    expected = {
        record.chunk_id: record.content_hash
        for record in built.records
    }
    actual: dict[str, str] = {}
    offset: object | None = None
    query_filter = build_authorization_filter(identity, as_of=_AS_OF)
    while True:
        page, next_offset = client.scroll(
            collection_name=collection_name,
            scroll_filter=query_filter,
            limit=256,
            offset=offset,
            with_payload=["chunk_id", "content_hash"],
            with_vectors=False,
        )
        for point in page:
            payload = point.payload
            if not isinstance(payload, dict):
                raise RepresentativeBenchmarkError(
                    "Benchmark collection payload is incomplete."
                )
            chunk_id = payload.get("chunk_id")
            content_hash = payload.get("content_hash")
            if (
                not isinstance(chunk_id, str)
                or not isinstance(content_hash, str)
                or chunk_id in actual
            ):
                raise RepresentativeBenchmarkError(
                    "Benchmark collection identity is invalid."
                )
            actual[chunk_id] = content_hash
        if next_offset is None:
            break
        offset = next_offset
    if actual != expected:
        raise RepresentativeBenchmarkError(
            "Benchmark collection does not match the current corpus identity."
        )
    info = client.get_collection(collection_name)
    vectors = info.config.params.vectors
    if isinstance(vectors, dict) or vectors is None:
        raise RepresentativeBenchmarkError(
            "Benchmark collection vector configuration is invalid."
        )
    return {
        "authorized_active_chunks": len(actual),
        "vector_size": int(vectors.size),
    }


def evaluate_representative(
    cases: Sequence[BaselineCase],
    *,
    retriever: EnterpriseHybridRetriever,
    identity: IdentityContext,
    query_embedder: _MeasuredQueryEmbedder,
    dataset_sha256: str,
    corpus: dict[str, object],
    corpus_manifest_hash: str,
    collection_summary: dict[str, int],
    security_evidence: dict[str, object],
    top_k: int,
) -> dict[str, object]:
    """Run the controlled comparison and return aggregate-only evidence."""
    before_failures = retriever.query_failure_count
    lexical = _evaluate_mode(
        cases,
        identity=identity,
        search=retriever.search_lexical_request,
        top_k=top_k,
        retriever=retriever,
        include_components=False,
    )
    before_reranker_fallback = retriever.reranker_fallback_count
    hybrid = _evaluate_mode(
        cases,
        identity=identity,
        search=retriever.search_request,
        top_k=top_k,
        retriever=retriever,
        include_components=True,
    )
    query_failure_count = retriever.query_failure_count - before_failures
    reranker_fallback_count = (
        retriever.reranker_fallback_count - before_reranker_fallback
    )

    lexical_metrics = mode_metrics(list(lexical.cases))
    hybrid_metrics = mode_metrics(list(hybrid.cases))
    lexical_metrics["citation_header_validity"] = lexical.citation_header_validity
    hybrid_metrics["citation_header_validity"] = hybrid.citation_header_validity
    hybrid_metrics["english_recall"] = _language_recall(cases, hybrid.cases, "en")
    hybrid_metrics["thai_recall"] = _language_recall(cases, hybrid.cases, "th")
    hybrid_metrics["mixed_recall"] = _language_recall(cases, hybrid.cases, "mixed")
    hybrid_metrics["query_failure_count"] = query_failure_count
    hybrid_metrics["reranker_fallback_rate"] = round(
        reranker_fallback_count / len(cases) if cases else 0.0,
        6,
    )

    quality_gate = {
        "primary_metric": "recall_at_k",
        "improved_over_authorized_lexical": (
            hybrid_metrics["recall_at_k"] > lexical_metrics["recall_at_k"]
        ),
        "mrr_non_regressive": hybrid_metrics["mrr"] >= lexical_metrics["mrr"],
        "not_found_non_regressive": (
            hybrid_metrics["not_found_discipline"]
            >= lexical_metrics["not_found_discipline"]
        ),
        "english_recall_at_least_1_00": (
            hybrid_metrics["english_recall"] >= _ENGLISH_RECALL_THRESHOLD
        ),
        "thai_recall_at_least_0_70": (
            hybrid_metrics["thai_recall"] >= _THAI_RECALL_THRESHOLD
        ),
        "citation_header_validity_1_00": (
            hybrid_metrics["citation_header_validity"] == 1.0
        ),
        "query_failures_zero": query_failure_count == 0,
        "reranker_fallbacks_zero": reranker_fallback_count == 0,
    }
    passed = bool(security_evidence["gates_passed"]) and all(
        bool(value)
        for key, value in quality_gate.items()
        if key != "primary_metric"
    )
    return {
        "schema_version": _SCHEMA_VERSION,
        "evaluation_type": "project_corpus_real_embedding_primary_reranker",
        "dataset": {
            "version": DATASET_VERSION,
            "sha256": dataset_sha256,
            "case_count": len(cases),
        },
        "corpus": {
            "sha256": corpus["sha256"],
            "manifest_hash": corpus_manifest_hash,
            "section_count": corpus["section_count"],
        },
        "collection": collection_summary,
        "runtime_identity": {
            "retrieval_profile": RETRIEVAL_PROFILE,
            "retrieval_config_version": ENTERPRISE_RETRIEVAL_CONFIG_VERSION,
            "embedding_model": EMBEDDING_MODEL,
            "reranker_model": RERANKER_MODEL,
            "reranker_revision": RERANKER_MODEL_REVISION,
            "reranker_max_length": RERANKER_MAX_LENGTH,
            "reranker_min_score": RERANKER_MIN_SCORE,
            "lexical_candidate_k": ENTERPRISE_LEXICAL_CANDIDATE_K,
            "dense_candidate_k": ENTERPRISE_DENSE_CANDIDATE_K,
            "fusion_candidate_k": ENTERPRISE_FUSION_CANDIDATE_K,
            "rerank_candidate_k": ENTERPRISE_RERANK_CANDIDATE_K,
            "dense_min_score": ENTERPRISE_DENSE_MIN_SCORE,
            "rrf_k": RRF_K,
            "top_k": top_k,
        },
        "environment": _environment_identity(),
        "data_boundary": {
            "query_embedding_api_calls": query_embedder.api_calls,
            "query_embedding_tokens": query_embedder.total_tokens,
            "corpus_embedding_api_calls": 0,
            "knowledge_snippets_sent_external": False,
            "raw_queries_stored": False,
            "document_bodies_stored": False,
            "identity_claims_stored": False,
        },
        "authorized_lexical_baseline": lexical_metrics,
        "enterprise_hybrid_primary_reranker": hybrid_metrics,
        "component_latency": {
            name: _latency_summary(values)
            for name, values in hybrid.component_latencies_ms.items()
        },
        "security_evidence": security_evidence,
        "quality_gate": quality_gate,
        "engineering_gate_passed": passed,
        "business_acceptance_status": (
            "pending_anonymized_representative_enterprise_queries"
        ),
    }


def write_aggregate_report(report: dict[str, object], path: Path) -> Path:
    """Atomically write one owner-readable aggregate report without overwrite."""
    if path.exists():
        raise FileExistsError("Aggregate benchmark output already exists.")
    if path.is_symlink():
        raise ValueError("Aggregate benchmark output must not be a symbolic link.")
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(f"{path.suffix}.tmp")
    temporary.write_text(
        json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    temporary.chmod(0o600)
    temporary.replace(path)
    path.chmod(0o600)
    return path


def _parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    """Parse the guarded benchmark command-line interface."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--allow-query-embeddings", action="store_true")
    parser.add_argument("--qdrant-url", default=QDRANT_URL)
    parser.add_argument("--collection", default=QDRANT_COLLECTION)
    parser.add_argument("--tenant", default=DEFAULT_TENANT_ID)
    parser.add_argument("--classification", default="internal")
    parser.add_argument("--acl-group", action="append", default=[])
    parser.add_argument("--top-k", type=int, default=TOP_K)
    parser.add_argument("--output", type=Path, default=None)
    return parser.parse_args(argv)


def _build_primary_reranker() -> CascadingReranker:
    """Build the pinned Primary from local files only for controlled evidence."""
    primary = LocalCrossEncoderReranker(
        model_name=RERANKER_MODEL,
        model_revision=RERANKER_MODEL_REVISION,
        cache_dir=RERANKER_CACHE_DIR,
        batch_size=RERANKER_BATCH_SIZE,
        timeout_seconds=RERANKER_TIMEOUT_SECONDS,
        max_candidates=RERANKER_MAX_CANDIDATES,
        max_length=RERANKER_MAX_LENGTH,
        local_files_only=True,
    )
    reranker = CascadingReranker(primary, None)
    reranker.warmup()
    return reranker


def run_benchmark(args: argparse.Namespace) -> dict[str, object]:
    """Validate identities, build real adapters, and execute the benchmark."""
    if not args.allow_query_embeddings:
        raise QueryEmbeddingApprovalRequired(
            "Query embeddings require explicit external-transfer approval."
        )
    if args.top_k <= 0 or args.top_k > ENTERPRISE_MAX_TOP_K:
        raise ValueError(
            f"top_k must be between 1 and {ENTERPRISE_MAX_TOP_K}."
        )
    groups = tuple(args.acl_group) or ("employee",)
    identity = IdentityContext.from_claims(
        user_id="phase2-benchmark-user",
        tenant_id=args.tenant,
        acl_groups=groups,
        allowed_classifications=(args.classification,),
    )
    cases = load_baseline_cases()
    chunks = load_chunks(KB_PATH)
    validate_baseline_cases(cases, valid_titles={chunk.title for chunk in chunks})
    built = build_chunk_records(
        KB_PATH,
        tenant_id=identity.tenant_id,
        classification=args.classification,
        acl_groups=identity.acl_groups,
    )
    client = build_qdrant_client(
        url=args.qdrant_url,
        api_key=QDRANT_API_KEY,
        timeout_seconds=QDRANT_TIMEOUT_SECONDS,
    )
    try:
        collection_summary = _validate_collection_corpus(
            client,
            collection_name=args.collection,
            identity=identity,
            built=built,
        )
        measured_embedder = _MeasuredQueryEmbedder(
            OpenAIBatchEmbedder(model=EMBEDDING_MODEL)
        )
        reranker = _build_primary_reranker()
        retriever = EnterpriseHybridRetriever(
            client,
            collection_name=args.collection,
            embedding_model=EMBEDDING_MODEL,
            min_dense_score=ENTERPRISE_DENSE_MIN_SCORE,
            lexical_candidate_k=ENTERPRISE_LEXICAL_CANDIDATE_K,
            dense_candidate_k=ENTERPRISE_DENSE_CANDIDATE_K,
            fusion_candidate_k=ENTERPRISE_FUSION_CANDIDATE_K,
            rerank_candidate_k=ENTERPRISE_RERANK_CANDIDATE_K,
            rrf_k=RRF_K,
            lexical_page_size=ENTERPRISE_LEXICAL_PAGE_SIZE,
            lexical_max_chunks=ENTERPRISE_LEXICAL_MAX_CHUNKS,
            reranker=reranker,
            min_reranker_score=RERANKER_MIN_SCORE,
            embed_query=measured_embedder,
        )
        report = evaluate_representative(
            cases,
            retriever=retriever,
            identity=identity,
            query_embedder=measured_embedder,
            dataset_sha256=file_sha256(DATASET_PATH),
            corpus=corpus_snapshot(),
            corpus_manifest_hash=built.corpus_hash,
            collection_summary={
                **collection_summary,
                "collection_id_sha256": _sha256_text(args.collection),
            },
            security_evidence=_load_security_evidence(),
            top_k=args.top_k,
        )
    finally:
        client.close()
    if args.output is not None:
        write_aggregate_report(report, args.output)
    return report


def main(argv: Sequence[str] | None = None) -> int:
    """Run the CLI with sanitized failures and a blocking quality exit code."""
    args = _parse_args(argv)
    try:
        report = run_benchmark(args)
    except Exception as exc:
        if os.getenv("AGENTIC_RAG_DEBUG", "").strip().lower() in {
            "1",
            "true",
            "yes",
        }:
            raise
        code = (
            "QUERY_EMBEDDING_APPROVAL_REQUIRED"
            if isinstance(exc, QueryEmbeddingApprovalRequired)
            else "REPRESENTATIVE_BENCHMARK_FAILED"
        )
        print(f"Phase 2 benchmark failed ({code}).", file=sys.stderr)
        return 2 if isinstance(exc, QueryEmbeddingApprovalRequired) else 1
    print(json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True))
    return 0 if report["engineering_gate_passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
