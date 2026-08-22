"""Dense Qdrant Retriever adapter behind the frozen Retriever protocol."""

from __future__ import annotations

import logging
import math
import re
import time
from collections.abc import Callable, Sequence
from datetime import datetime, timezone
from functools import lru_cache

from qdrant_client import QdrantClient, models

from src.ingestion.embedder import EmbeddingError, OpenAIBatchEmbedder
from src.retrievers.base import Chunk, Retriever, ScoredChunk
from src.retrievers.qdrant_retry import call_qdrant_with_retry

logger = logging.getLogger(__name__)

_HAS_SEARCHABLE_TEXT = re.compile(r"[a-zA-Z0-9\u0e00-\u0e7f]")


class QdrantRetrieverError(RuntimeError):
    """Raised when a Qdrant Retriever cannot initialize safely."""


class QdrantPayloadError(QdrantRetrieverError):
    """Raised when a retrieved point cannot satisfy the Retriever contract."""


class QdrantRetriever:
    """Tenant-scoped dense retrieval over an existing Qdrant collection."""

    SOURCE = "qdrant"

    def __init__(
        self,
        client: QdrantClient,
        *,
        collection_name: str,
        tenant_id: str,
        embedding_model: str,
        min_score: float,
        fallback: Retriever | None = None,
        embed_query: Callable[[str], Sequence[float]] | None = None,
        now: Callable[[], datetime] | None = None,
    ) -> None:
        if not collection_name.strip() or not tenant_id.strip():
            raise ValueError("Qdrant collection and tenant must not be blank.")
        if not math.isfinite(min_score):
            raise ValueError("Qdrant score threshold must be finite.")
        self._client = client
        self._collection_name = collection_name
        self._tenant_id = tenant_id
        self._min_score = min_score
        self._fallback = fallback
        self._query_failure_count = 0
        self._last_query_embedding_ms = 0.0
        self._last_vector_search_ms = 0.0
        self._now = now or (lambda: datetime.now(timezone.utc))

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
                    batch = external.embed_texts([query], batch_size=1)
                    return batch.vectors[0]

                embed_query = _external_embed
            self._embed_query = lru_cache(maxsize=256)(embed_query)
        except QdrantRetrieverError:
            raise
        except Exception as exc:
            raise QdrantRetrieverError(
                "Qdrant Retriever initialization failed."
            ) from exc

    @property
    def query_failure_count(self) -> int:
        return self._query_failure_count

    @property
    def last_query_embedding_ms(self) -> float:
        """Sanitized latency of the latest searchable query embedding."""
        return self._last_query_embedding_ms

    @property
    def last_vector_search_ms(self) -> float:
        """Sanitized latency of the latest Qdrant vector search."""
        return self._last_vector_search_ms

    def search(self, query: str, top_k: int) -> list[ScoredChunk]:
        """Return tenant-scoped active hits, or use the configured fallback."""
        if top_k <= 0 or not _HAS_SEARCHABLE_TEXT.search(query):
            return []
        self._last_query_embedding_ms = 0.0
        self._last_vector_search_ms = 0.0
        try:
            embedding_started = time.perf_counter()
            vector = [float(value) for value in self._embed_query(query)]
            self._last_query_embedding_ms = round(
                (time.perf_counter() - embedding_started) * 1000,
                3,
            )
            if (
                len(vector) != self._vector_size
                or not all(math.isfinite(value) for value in vector)
            ):
                raise QdrantRetrieverError("Query embedding dimension is invalid.")
            search_started = time.perf_counter()
            response = call_qdrant_with_retry(
                lambda: self._client.query_points(
                    collection_name=self._collection_name,
                    query=vector,
                    query_filter=self._active_filter(self._now()),
                    with_payload=True,
                    with_vectors=False,
                    score_threshold=self._min_score,
                    limit=top_k,
                )
            )
            self._last_vector_search_ms = round(
                (time.perf_counter() - search_started) * 1000,
                3,
            )
            hits = [self._to_scored_chunk(point) for point in response.points]
            hits.sort(key=lambda hit: (-hit.score, hit.chunk.index))
            indexes = [hit.chunk.index for hit in hits]
            if len(indexes) != len(set(indexes)):
                raise QdrantPayloadError("Qdrant returned duplicate logical chunks.")
            return hits[:top_k]
        except Exception:
            self._query_failure_count += 1
            logger.warning(
                "Qdrant query failed; falling back to %s.",
                type(self._fallback).__name__ if self._fallback else "no results",
            )
            return self._fallback.search(query, top_k) if self._fallback else []

    def _active_filter(self, as_of: datetime) -> models.Filter:
        if as_of.tzinfo is None:
            as_of = as_of.replace(tzinfo=timezone.utc)
        return models.Filter(
            must=[
                models.FieldCondition(
                    key="tenant_id",
                    match=models.MatchValue(value=self._tenant_id),
                ),
                models.FieldCondition(
                    key="is_deleted",
                    match=models.MatchValue(value=False),
                ),
                models.FieldCondition(
                    key="effective_from",
                    range=models.DatetimeRange(lte=as_of),
                ),
                models.Filter(
                    should=[
                        models.FieldCondition(
                            key="effective_to",
                            range=models.DatetimeRange(gt=as_of),
                        ),
                        models.IsNullCondition(
                            is_null=models.PayloadField(key="effective_to")
                        ),
                    ]
                ),
            ]
        )

    @staticmethod
    def _to_scored_chunk(point: object) -> ScoredChunk:
        payload = getattr(point, "payload", None)
        score = float(getattr(point, "score", float("nan")))
        required = ("title", "content", "stable_index", "source_file")
        if (
            not isinstance(payload, dict)
            or any(field not in payload for field in required)
            or not math.isfinite(score)
        ):
            raise QdrantPayloadError("Qdrant result payload is incomplete.")
        title = payload["title"]
        content = payload["content"]
        source_file = payload["source_file"]
        stable_index = payload["stable_index"]
        if (
            not isinstance(title, str)
            or not title.strip()
            or not isinstance(content, str)
            or not content.strip()
            or not isinstance(source_file, str)
            or not source_file.strip()
            or isinstance(stable_index, bool)
            or not isinstance(stable_index, int)
            or stable_index < 0
        ):
            raise QdrantPayloadError("Qdrant result payload types are invalid.")
        return ScoredChunk(
            chunk=Chunk(
                title=title,
                text=content,
                index=stable_index,
                source_file=source_file,
            ),
            score=score,
            source=QdrantRetriever.SOURCE,
        )
