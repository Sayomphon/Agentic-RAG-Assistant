"""Fail-closed ACL-aware hybrid retrieval for Enterprise Phase 2."""

from __future__ import annotations

import logging
import math
import re
import threading
import time
from collections.abc import Callable, Sequence
from dataclasses import replace
from functools import lru_cache

from qdrant_client import QdrantClient

from src.ingestion.embedder import OpenAIBatchEmbedder
from src.api.metrics import current_metrics
from src.observability.tracing import current_tracing
from src.retrievers.base import Chunk, EnterpriseScoredChunk, Retriever, ScoredChunk
from src.retrievers.keyword import BM25Retriever
from src.retrievers.qdrant import QdrantRetrieverError
from src.retrievers.qdrant_payload import (
    EnterprisePayloadError,
    authorized_payload_to_hit,
)
from src.retrievers.qdrant_retry import call_qdrant_with_retry
from src.retrievers.reranker import Reranker
from src.security import RetrievalRequest
from src.security.qdrant_filter import build_authorization_filter

logger = logging.getLogger(__name__)

ENTERPRISE_RETRIEVAL_CONFIG_VERSION = "enterprise-hybrid-v1"
_HAS_SEARCHABLE_TEXT = re.compile(r"[a-zA-Z0-9\u0e00-\u0e7f]")


class EnterpriseRetrievalError(RuntimeError):
    """Sanitized protected-retrieval failure."""


class UnavailableEnterpriseRetriever:
    """Fail-closed placeholder when protected infrastructure cannot initialize."""

    SOURCE = "enterprise"
    available = False

    def __init__(self) -> None:
        self._missing_identity_count = 0

    @property
    def missing_identity_count(self) -> int:
        return self._missing_identity_count

    def search(self, query: str, top_k: int) -> list[ScoredChunk]:
        self._missing_identity_count += 1
        return []

    def search_request(self, request: RetrievalRequest) -> list[ScoredChunk]:
        return []


class EnterpriseHybridRetriever:
    """Authorized BM25 + Qdrant dense retrieval with deterministic RRF.

    The class implements the legacy ``search`` surface only to fail closed when
    no identity is present. Protected callers must use ``search_request``.
    """

    SOURCE = "enterprise"
    available = True

    def __init__(
        self,
        client: QdrantClient,
        *,
        collection_name: str,
        embedding_model: str,
        min_dense_score: float,
        lexical_candidate_k: int = 30,
        dense_candidate_k: int = 30,
        fusion_candidate_k: int = 40,
        rerank_candidate_k: int = 20,
        rrf_k: int = 60,
        lexical_page_size: int = 256,
        lexical_max_chunks: int = 10_000,
        reranker: Reranker | None = None,
        min_reranker_score: float | None = None,
        secondary_min_reranker_score: float | None = None,
        keyword_factory: Callable[[list[Chunk]], Retriever] | None = None,
        embed_query: Callable[[str], Sequence[float]] | None = None,
        config_version: str = ENTERPRISE_RETRIEVAL_CONFIG_VERSION,
    ) -> None:
        if not collection_name.strip() or not embedding_model.strip():
            raise ValueError("Enterprise collection and embedding model must not be blank.")
        if not math.isfinite(min_dense_score):
            raise ValueError("Enterprise dense score threshold must be finite.")
        positive_values = {
            "lexical_candidate_k": lexical_candidate_k,
            "dense_candidate_k": dense_candidate_k,
            "fusion_candidate_k": fusion_candidate_k,
            "rerank_candidate_k": rerank_candidate_k,
            "rrf_k": rrf_k,
            "lexical_page_size": lexical_page_size,
            "lexical_max_chunks": lexical_max_chunks,
        }
        invalid = [
            name
            for name, value in positive_values.items()
            if isinstance(value, bool) or not isinstance(value, int) or value <= 0
        ]
        if invalid:
            raise ValueError(
                "Enterprise retrieval limits must be positive integers: "
                + ", ".join(invalid)
            )
        if lexical_max_chunks < lexical_page_size:
            raise ValueError("lexical_max_chunks must be at least lexical_page_size.")
        if not config_version.strip():
            raise ValueError("Enterprise config version must not be blank.")
        for name, value in (
            ("min_reranker_score", min_reranker_score),
            ("secondary_min_reranker_score", secondary_min_reranker_score),
        ):
            if value is not None and not math.isfinite(value):
                raise ValueError(f"{name} must be finite or disabled.")

        self._client = client
        self._collection_name = collection_name
        self._min_dense_score = min_dense_score
        self._lexical_candidate_k = lexical_candidate_k
        self._dense_candidate_k = dense_candidate_k
        self._fusion_candidate_k = fusion_candidate_k
        self._rerank_candidate_k = rerank_candidate_k
        self._rrf_k = rrf_k
        self._lexical_page_size = lexical_page_size
        self._lexical_max_chunks = lexical_max_chunks
        self._reranker = reranker
        self._min_reranker_score = min_reranker_score
        self._secondary_min_reranker_score = secondary_min_reranker_score
        self._keyword_factory = keyword_factory or BM25Retriever
        self._config_version = config_version.strip()
        self._metrics_lock = threading.Lock()
        self._request_state = threading.local()
        self._query_failure_count = 0
        self._missing_identity_count = 0
        self._reranker_fallback_count = 0

        try:
            if not call_qdrant_with_retry(
                lambda: client.collection_exists(collection_name)
            ):
                raise QdrantRetrieverError(
                    f"Qdrant collection '{collection_name}' does not exist; run ingestion first."
                )
            info = call_qdrant_with_retry(lambda: client.get_collection(collection_name))
            vectors = info.config.params.vectors
            if isinstance(vectors, dict) or vectors is None:
                raise QdrantRetrieverError(
                    "Qdrant collection must use one unnamed dense vector."
                )
            self._vector_size = int(vectors.size)
            if embed_query is None:
                external = OpenAIBatchEmbedder(model=embedding_model)

                def _external_embed(query: str) -> Sequence[float]:
                    return external.embed_texts([query], batch_size=1).vectors[0]

                embed_query = _external_embed
            self._embed_query = lru_cache(maxsize=256)(embed_query)
        except QdrantRetrieverError:
            raise
        except Exception as exc:
            raise QdrantRetrieverError(
                "Enterprise Retriever initialization failed."
            ) from exc

    @property
    def query_failure_count(self) -> int:
        with self._metrics_lock:
            return self._query_failure_count

    @property
    def missing_identity_count(self) -> int:
        with self._metrics_lock:
            return self._missing_identity_count

    @property
    def reranker_fallback_count(self) -> int:
        with self._metrics_lock:
            return self._reranker_fallback_count

    @property
    def last_lexical_ms(self) -> float:
        return float(getattr(self._request_state, "lexical_ms", 0.0))

    @property
    def last_query_embedding_ms(self) -> float:
        return float(getattr(self._request_state, "embedding_ms", 0.0))

    @property
    def last_vector_search_ms(self) -> float:
        return float(getattr(self._request_state, "vector_ms", 0.0))

    @property
    def last_reranker_ms(self) -> float:
        return float(getattr(self._request_state, "reranker_ms", 0.0))

    def _reset_request_telemetry(self) -> None:
        self._request_state.lexical_ms = 0.0
        self._request_state.embedding_ms = 0.0
        self._request_state.vector_ms = 0.0
        self._request_state.reranker_ms = 0.0
        self._request_state.reranker_fallback = False

    def search(self, query: str, top_k: int) -> list[ScoredChunk]:
        """Fail closed because the legacy surface carries no trusted identity."""
        with self._metrics_lock:
            self._missing_identity_count += 1
        return []

    def search_request(self, request: RetrievalRequest) -> list[ScoredChunk]:
        """Return authorized, fused, optionally reranked evidence."""
        tracing = current_tracing()
        metrics = current_metrics()
        with tracing.span(
            "rag.retrieval.enterprise",
            attributes={
                "rag.authorized": isinstance(request, RetrievalRequest),
                "rag.config_version": self._config_version,
            },
        ) as retrieval_span:
            self._reset_request_telemetry()
            if not isinstance(request, RetrievalRequest):
                with self._metrics_lock:
                    self._missing_identity_count += 1
                tracing.set_attributes(
                    retrieval_span,
                    {"rag.status": "failed_closed", "rag.reason_code": "identity"},
                )
                return []
            if not _HAS_SEARCHABLE_TEXT.search(request.query):
                tracing.set_attributes(
                    retrieval_span,
                    {"rag.status": "not_found", "rag.result_count": 0},
                )
                return []

            try:
                query_filter = build_authorization_filter(
                    request.identity,
                    as_of=request.as_of,
                )
                with tracing.span("rag.retrieval.lexical") as lexical_span:
                    lexical = self._lexical_candidates(request, query_filter)
                    tracing.set_attributes(
                        lexical_span,
                        {
                            "rag.result_count": len(lexical),
                            "rag.duration_ms": self.last_lexical_ms,
                        },
                    )
                    if metrics is not None:
                        metrics.observe_retrieval_component(
                            component="lexical",
                            mode="enterprise",
                            duration_ms=self.last_lexical_ms,
                        )
                dense = self._dense_candidates(request, query_filter)
                fusion_started = time.perf_counter()
                with tracing.span(
                    "rag.fusion.rrf",
                    attributes={"rag.candidate_count": len(lexical) + len(dense)},
                ) as fusion_span:
                    fused = self._fuse_rrf(lexical, dense)[
                        : self._fusion_candidate_k
                    ]
                    tracing.set_attributes(
                        fusion_span,
                        {"rag.result_count": len(fused)},
                    )
                if metrics is not None:
                    metrics.observe_retrieval_component(
                        component="fusion",
                        mode="enterprise",
                        duration_ms=(time.perf_counter() - fusion_started) * 1000,
                    )
                if not fused:
                    tracing.set_attributes(
                        retrieval_span,
                        {"rag.status": "not_found", "rag.result_count": 0},
                    )
                    return []
                with tracing.span(
                    "rag.reranker",
                    attributes={"rag.candidate_count": len(fused)},
                ) as reranker_span:
                    results = self._rerank_or_fallback(request, fused)
                    tracing.set_attributes(
                        reranker_span,
                        {
                            "rag.result_count": len(results),
                            "rag.duration_ms": self.last_reranker_ms,
                        },
                    )
                if metrics is not None:
                    metrics.observe_retrieval_component(
                        component="reranker",
                        mode="enterprise",
                        duration_ms=self.last_reranker_ms,
                    )
                    metrics.increment_labeled(
                        "reranker_events_total",
                        {
                            "outcome": "fallback"
                            if self._request_state.reranker_fallback
                            else "succeeded"
                        },
                    )
                tracing.set_attributes(
                    retrieval_span,
                    {
                        "rag.status": "found" if results else "not_found",
                        "rag.result_count": len(results),
                    },
                )
                return results
            except Exception:
                with self._metrics_lock:
                    self._query_failure_count += 1
                tracing.set_attributes(
                    retrieval_span,
                    {"rag.status": "failed_closed", "rag.reason_code": "backend"},
                )
                logger.warning("Enterprise retrieval failed closed.")
                return []

    def search_lexical_request(self, request: RetrievalRequest) -> list[ScoredChunk]:
        """Return the authorized lexical baseline used by controlled evaluation."""
        self._reset_request_telemetry()
        if not isinstance(request, RetrievalRequest):
            with self._metrics_lock:
                self._missing_identity_count += 1
            return []
        if not _HAS_SEARCHABLE_TEXT.search(request.query):
            return []
        try:
            query_filter = build_authorization_filter(
                request.identity,
                as_of=request.as_of,
            )
            tracing = current_tracing()
            with tracing.span("rag.retrieval.lexical") as span:
                results = self._lexical_candidates(request, query_filter)[
                    : request.top_k
                ]
                tracing.set_attributes(
                    span,
                    {
                        "rag.result_count": len(results),
                        "rag.duration_ms": self.last_lexical_ms,
                    },
                )
                return results
        except Exception:
            with self._metrics_lock:
                self._query_failure_count += 1
            logger.warning("Enterprise lexical baseline failed closed.")
            return []

    def _lexical_candidates(
        self,
        request: RetrievalRequest,
        query_filter: object,
    ) -> list[EnterpriseScoredChunk]:
        started = time.perf_counter()
        records: list[EnterpriseScoredChunk] = []
        offset: object | None = None
        while True:
            remaining = self._lexical_max_chunks - len(records)
            if remaining <= 0:
                raise EnterpriseRetrievalError(
                    "Authorized lexical corpus exceeds the configured bound."
                )
            page, next_offset = call_qdrant_with_retry(
                lambda: self._client.scroll(
                    collection_name=self._collection_name,
                    scroll_filter=query_filter,
                    limit=min(self._lexical_page_size, remaining),
                    offset=offset,
                    with_payload=True,
                    with_vectors=False,
                )
            )
            records.extend(
                authorized_payload_to_hit(
                    record.payload,
                    score=0.0,
                    source="bm25",
                    identity=request.identity,
                    as_of=request.as_of,
                    config_version=self._config_version,
                )
                for record in page
            )
            if next_offset is None:
                break
            if len(records) >= self._lexical_max_chunks:
                raise EnterpriseRetrievalError(
                    "Authorized lexical corpus exceeds the configured bound."
                )
            offset = next_offset

        if not records:
            self._request_state.lexical_ms = round(
                (time.perf_counter() - started) * 1000,
                3,
            )
            return []
        by_chunk_object = {id(hit.chunk): hit for hit in records}
        lexical = self._keyword_factory([hit.chunk for hit in records]).search(
            request.query,
            self._lexical_candidate_k,
        )
        hits: list[EnterpriseScoredChunk] = []
        for rank, hit in enumerate(lexical, start=1):
            original = by_chunk_object.get(id(hit.chunk))
            if original is None or original.metadata is None:
                raise EnterprisePayloadError(
                    "Lexical retriever returned an unknown protected chunk."
                )
            hits.append(
                replace(
                    original,
                    score=hit.score,
                    metadata=replace(
                        original.metadata,
                        bm25_rank=rank,
                        bm25_score=hit.score,
                    ),
                )
            )
        self._request_state.lexical_ms = round(
            (time.perf_counter() - started) * 1000,
            3,
        )
        return hits

    def _dense_candidates(
        self,
        request: RetrievalRequest,
        query_filter: object,
    ) -> list[EnterpriseScoredChunk]:
        tracing = current_tracing()
        with tracing.span("rag.embedding.query") as embedding_span:
            embedding_started = time.perf_counter()
            vector = [float(value) for value in self._embed_query(request.query)]
            self._request_state.embedding_ms = round(
                (time.perf_counter() - embedding_started) * 1000,
                3,
            )
            tracing.set_attributes(
                embedding_span,
                {"rag.duration_ms": self.last_query_embedding_ms},
            )
            metrics = current_metrics()
            if metrics is not None:
                metrics.observe_retrieval_component(
                    component="embedding",
                    mode="enterprise",
                    duration_ms=self.last_query_embedding_ms,
                )
        if (
            len(vector) != self._vector_size
            or not all(math.isfinite(value) for value in vector)
        ):
            raise EnterpriseRetrievalError("Query embedding dimension is invalid.")

        with tracing.span(
            "rag.vector_search",
            attributes={"rag.candidate_count": self._dense_candidate_k},
        ) as vector_span:
            search_started = time.perf_counter()
            response = call_qdrant_with_retry(
                lambda: self._client.query_points(
                    collection_name=self._collection_name,
                    query=vector,
                    query_filter=query_filter,
                    with_payload=True,
                    with_vectors=False,
                    score_threshold=self._min_dense_score,
                    limit=self._dense_candidate_k,
                )
            )
            self._request_state.vector_ms = round(
                (time.perf_counter() - search_started) * 1000,
                3,
            )
            tracing.set_attributes(
                vector_span,
                {
                    "rag.duration_ms": self.last_vector_search_ms,
                    "rag.result_count": len(response.points),
                },
            )
            if metrics is not None:
                metrics.observe_retrieval_component(
                    component="vector",
                    mode="enterprise",
                    duration_ms=self.last_vector_search_ms,
                )
        hits: list[EnterpriseScoredChunk] = []
        for rank, point in enumerate(response.points, start=1):
            hit = authorized_payload_to_hit(
                point.payload,
                score=float(point.score),
                source="dense",
                identity=request.identity,
                as_of=request.as_of,
                config_version=self._config_version,
            )
            if hit.metadata is None:
                raise EnterprisePayloadError("Dense result metadata is missing.")
            hits.append(
                replace(
                    hit,
                    metadata=replace(
                        hit.metadata,
                        dense_rank=rank,
                        dense_score=hit.score,
                    ),
                )
            )
        return hits

    def _fuse_rrf(
        self,
        lexical: list[EnterpriseScoredChunk],
        dense: list[EnterpriseScoredChunk],
    ) -> list[EnterpriseScoredChunk]:
        scores: dict[str, float] = {}
        merged: dict[str, EnterpriseScoredChunk] = {}
        for hits in (lexical, dense):
            for rank, hit in enumerate(hits, start=1):
                if hit.metadata is None:
                    raise EnterprisePayloadError("Fusion metadata is missing.")
                chunk_id = hit.metadata.chunk_id
                scores[chunk_id] = scores.get(chunk_id, 0.0) + 1.0 / (
                    self._rrf_k + rank
                )
                existing = merged.get(chunk_id)
                if existing is None:
                    merged[chunk_id] = hit
                    continue
                if (
                    existing.chunk.title != hit.chunk.title
                    or existing.chunk.text != hit.chunk.text
                    or existing.metadata is None
                    or existing.metadata.document_version
                    != hit.metadata.document_version
                ):
                    raise EnterprisePayloadError(
                        "Stable chunk identity maps to conflicting payloads."
                    )
                merged[chunk_id] = replace(
                    existing,
                    metadata=replace(
                        existing.metadata,
                        dense_rank=hit.metadata.dense_rank
                        if hit.metadata.dense_rank is not None
                        else existing.metadata.dense_rank,
                        dense_score=hit.metadata.dense_score
                        if hit.metadata.dense_score is not None
                        else existing.metadata.dense_score,
                    ),
                )

        fused: list[EnterpriseScoredChunk] = []
        for chunk_id, hit in merged.items():
            if hit.metadata is None:
                raise EnterprisePayloadError("Fusion metadata is missing.")
            sources = tuple(
                source
                for source, rank in (
                    ("bm25", hit.metadata.bm25_rank),
                    ("dense", hit.metadata.dense_rank),
                )
                if rank is not None
            )
            fusion_score = scores[chunk_id]
            fused.append(
                replace(
                    hit,
                    score=fusion_score,
                    source="+".join(sources),
                    metadata=replace(
                        hit.metadata,
                        retrieval_sources=sources,
                        fusion_score=fusion_score,
                    ),
                )
            )
        fused.sort(
            key=lambda hit: (
                -hit.score,
                hit.metadata.chunk_id if hit.metadata else "",
            )
        )
        return fused

    def _rerank_or_fallback(
        self,
        request: RetrievalRequest,
        fused: list[EnterpriseScoredChunk],
    ) -> list[ScoredChunk]:
        bounded = fused[: self._rerank_candidate_k]
        if self._reranker is None:
            return bounded[: request.top_k]
        started = time.perf_counter()
        try:
            reranked = self._reranker.rerank(
                request.query,
                list(bounded),
                request.top_k,
            )
            if (
                not isinstance(reranked, list)
                or len(reranked) > request.top_k
                or any(
                    not isinstance(hit, EnterpriseScoredChunk)
                    or hit.metadata is None
                    or hit.reranker_score is None
                    or not math.isfinite(hit.reranker_score)
                    for hit in reranked
                )
            ):
                raise EnterpriseRetrievalError("Reranker output is invalid.")
            scores = [hit.score for hit in reranked]
            chunk_ids = [hit.metadata.chunk_id for hit in reranked]
            if (
                scores != sorted(scores, reverse=True)
                or len(chunk_ids) != len(set(chunk_ids))
            ):
                raise EnterpriseRetrievalError("Reranker output is invalid.")
            threshold = self._min_reranker_score
            if getattr(self._reranker, "active_reranker_role", "") == "secondary":
                threshold = self._secondary_min_reranker_score
            if threshold is None:
                return reranked
            return [
                hit
                for hit in reranked
                if hit.reranker_score is not None
                and hit.reranker_score >= threshold
            ]
        except Exception:
            with self._metrics_lock:
                self._reranker_fallback_count += 1
            self._request_state.reranker_fallback = True
            logger.warning("Enterprise reranker unavailable; using authorized fusion order.")
            return bounded[: request.top_k]
        finally:
            self._request_state.reranker_ms = round(
                (time.perf_counter() - started) * 1000,
                3,
            )
