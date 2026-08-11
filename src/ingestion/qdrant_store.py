"""Qdrant collection schema and idempotent Phase 1 storage operations."""

from __future__ import annotations

import math
import time
from collections.abc import Sequence
from datetime import datetime, timezone
from typing import Any, TypedDict

from qdrant_client import QdrantClient, models

from src.ingestion.schemas import ChunkRecord, ExistingChunk, IncrementalDiff


class QdrantStoreError(RuntimeError):
    """Raised when Qdrant state is unavailable, incompatible, or corrupt."""


class ApplyResult(TypedDict):
    """Mutation counts and sanitized storage timing for one apply operation."""

    inserted: int
    updated: int
    skipped: int
    deleted: int
    metadata_refreshed: int
    upsert_latency_ms: float


PAYLOAD_INDEXES: dict[str, models.PayloadSchemaType | models.KeywordIndexParams] = {
    "tenant_id": models.KeywordIndexParams(
        type=models.KeywordIndexType.KEYWORD,
        is_tenant=True,
    ),
    "document_id": models.PayloadSchemaType.KEYWORD,
    "classification": models.PayloadSchemaType.KEYWORD,
    "acl_groups": models.PayloadSchemaType.KEYWORD,
    "language": models.PayloadSchemaType.KEYWORD,
    "effective_from": models.PayloadSchemaType.DATETIME,
    "effective_to": models.PayloadSchemaType.DATETIME,
    "is_deleted": models.PayloadSchemaType.BOOL,
    "content_hash": models.PayloadSchemaType.KEYWORD,
    "source_uri": models.PayloadSchemaType.KEYWORD,
    "ingestion_scope": models.PayloadSchemaType.KEYWORD,
    "chunking_version": models.PayloadSchemaType.KEYWORD,
    "embedding_model": models.PayloadSchemaType.KEYWORD,
    "embedding_version": models.PayloadSchemaType.KEYWORD,
}


def build_qdrant_client(
    *,
    url: str,
    api_key: str | None,
    timeout_seconds: float,
) -> QdrantClient:
    """Create a server client, with explicit local mode for tests/labs."""
    if url == ":memory:":
        return QdrantClient(location=":memory:")
    return QdrantClient(
        url=url,
        api_key=api_key,
        timeout=timeout_seconds,
        check_compatibility=True,
    )


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


class QdrantStore:
    """Small storage adapter with deterministic, testable side effects."""

    def __init__(self, client: QdrantClient, collection_name: str) -> None:
        if not collection_name.strip():
            raise ValueError("Qdrant collection name must not be blank.")
        self.client = client
        self.collection_name = collection_name

    def collection_exists(self) -> bool:
        try:
            return bool(self.client.collection_exists(self.collection_name))
        except Exception as exc:
            raise QdrantStoreError("Qdrant collection state is unavailable.") from exc

    def ensure_collection(self, vector_size: int) -> bool:
        """Create a missing collection or validate an existing one.

        Returns ``True`` only when a collection was created. An incompatible
        collection is never recreated automatically because that would destroy
        data and invalidate rollback.
        """
        if vector_size <= 0:
            raise ValueError("vector_size must be greater than zero.")
        try:
            if not self.client.collection_exists(self.collection_name):
                self.client.create_collection(
                    collection_name=self.collection_name,
                    vectors_config=models.VectorParams(
                        size=vector_size,
                        distance=models.Distance.COSINE,
                    ),
                )
                self._ensure_payload_indexes()
                return True
            self._validate_collection(vector_size)
            self._ensure_payload_indexes()
            return False
        except QdrantStoreError:
            raise
        except Exception as exc:
            raise QdrantStoreError("Qdrant collection initialization failed.") from exc

    def _validate_collection(self, vector_size: int) -> None:
        info = self.client.get_collection(self.collection_name)
        vectors = info.config.params.vectors
        if isinstance(vectors, dict) or vectors is None:
            raise QdrantStoreError(
                "Qdrant collection must use one unnamed dense vector."
            )
        if vectors.size != vector_size:
            raise QdrantStoreError(
                f"Qdrant vector dimension mismatch: collection={vectors.size}, "
                f"embedding={vector_size}. Create a versioned collection."
            )
        if vectors.distance != models.Distance.COSINE:
            raise QdrantStoreError("Qdrant collection distance must be Cosine.")

    def _ensure_payload_indexes(self) -> None:
        info = self.client.get_collection(self.collection_name)
        existing = set(info.payload_schema)
        for field_name, schema in PAYLOAD_INDEXES.items():
            if field_name in existing:
                continue
            self.client.create_payload_index(
                collection_name=self.collection_name,
                field_name=field_name,
                field_schema=schema,
                wait=True,
            )

    def load_existing(
        self,
        *,
        tenant_id: str,
        ingestion_scope: str,
        page_size: int = 256,
    ) -> tuple[ExistingChunk, ...]:
        """Read all current records in one trusted tenant/source scope."""
        if page_size <= 0:
            raise ValueError("page_size must be greater than zero.")
        query_filter = models.Filter(
            must=[
                models.FieldCondition(
                    key="tenant_id",
                    match=models.MatchValue(value=tenant_id),
                ),
                models.FieldCondition(
                    key="ingestion_scope",
                    match=models.MatchValue(value=ingestion_scope),
                ),
            ]
        )
        records: list[ExistingChunk] = []
        offset: int | str | Any | None = None
        try:
            while True:
                page, next_offset = self.client.scroll(
                    collection_name=self.collection_name,
                    scroll_filter=query_filter,
                    limit=page_size,
                    offset=offset,
                    with_payload=True,
                    with_vectors=False,
                )
                records.extend(self._existing_chunk(item.id, item.payload) for item in page)
                if next_offset is None:
                    break
                offset = next_offset
        except QdrantStoreError:
            raise
        except Exception as exc:
            raise QdrantStoreError("Could not read current Qdrant ingestion state.") from exc
        return tuple(sorted(records, key=lambda record: record.chunk_id))

    @staticmethod
    def _existing_chunk(point_id: object, payload: dict[str, Any] | None) -> ExistingChunk:
        if not isinstance(payload, dict):
            raise QdrantStoreError("Qdrant point is missing its payload.")
        required = (
            "chunk_id",
            "content_hash",
            "chunking_version",
            "embedding_model",
            "embedding_version",
            "is_deleted",
        )
        if any(field not in payload for field in required):
            raise QdrantStoreError("Qdrant point payload is incomplete.")
        if not isinstance(payload["is_deleted"], bool):
            raise QdrantStoreError("Qdrant point lifecycle flag is invalid.")
        for field in required[:-1]:
            value = payload[field]
            if not isinstance(value, str) or not value.strip():
                raise QdrantStoreError("Qdrant point payload types are invalid.")
        return ExistingChunk(
            point_id=str(point_id),
            chunk_id=payload["chunk_id"],
            content_hash=payload["content_hash"],
            chunking_version=payload["chunking_version"],
            embedding_model=payload["embedding_model"],
            embedding_version=payload["embedding_version"],
            is_deleted=payload["is_deleted"],
            payload=dict(payload),
        )

    def apply(
        self,
        diff: IncrementalDiff,
        vectors: Sequence[Sequence[float]],
        *,
        vector_size: int,
        batch_size: int,
        delete_mode: str,
        timestamp: str | None = None,
    ) -> ApplyResult:
        """Apply one precomputed diff; safe to retry after partial failure."""
        if delete_mode not in {"tombstone", "hard"}:
            raise ValueError("delete_mode must be 'tombstone' or 'hard'.")
        if batch_size <= 0:
            raise ValueError("batch_size must be greater than zero.")
        records = diff.requires_embedding
        if len(records) != len(vectors):
            raise ValueError("Embedding count does not match new/changed records.")
        for vector in vectors:
            if len(vector) != vector_size:
                raise ValueError(
                    f"Embedding vector dimension mismatch: expected {vector_size}, "
                    f"received {len(vector)}."
                )
            if not vector or not all(math.isfinite(float(value)) for value in vector):
                raise ValueError("Embedding vectors must be finite and non-empty.")
        now = timestamp or utc_now()
        self.ensure_collection(vector_size)
        upsert_started = time.perf_counter()
        self._upsert(records, vectors, batch_size=batch_size, ingested_at=now)
        upsert_latency_ms = (
            round((time.perf_counter() - upsert_started) * 1000, 3)
            if records
            else 0.0
        )
        self._refresh_metadata(diff.metadata_refresh, ingested_at=now)
        self._remove(diff.deleted, mode=delete_mode, timestamp=now)
        return {
            "inserted": len(diff.new),
            "updated": len(diff.changed),
            "skipped": len(diff.unchanged),
            "deleted": len(diff.deleted),
            "metadata_refreshed": len(diff.metadata_refresh),
            "upsert_latency_ms": upsert_latency_ms,
        }

    def vector_size(self) -> int:
        """Return the current unnamed vector dimension."""
        try:
            info = self.client.get_collection(self.collection_name)
            vectors = info.config.params.vectors
        except Exception as exc:
            raise QdrantStoreError("Could not read Qdrant vector configuration.") from exc
        if isinstance(vectors, dict) or vectors is None:
            raise QdrantStoreError(
                "Qdrant collection must use one unnamed dense vector."
            )
        return int(vectors.size)

    def _upsert(
        self,
        records: Sequence[ChunkRecord],
        vectors: Sequence[Sequence[float]],
        *,
        batch_size: int,
        ingested_at: str,
    ) -> None:
        for start in range(0, len(records), batch_size):
            points: list[models.PointStruct] = []
            for record, vector in zip(
                records[start : start + batch_size],
                vectors[start : start + batch_size],
                strict=True,
            ):
                clean_vector = [float(value) for value in vector]
                points.append(
                    models.PointStruct(
                        id=record.point_id,
                        vector=clean_vector,
                        payload=record.payload(ingested_at=ingested_at),
                    )
                )
            if points:
                self.client.upsert(
                    collection_name=self.collection_name,
                    points=points,
                    wait=True,
                )

    def _refresh_metadata(
        self,
        records: Sequence[ChunkRecord],
        *,
        ingested_at: str,
    ) -> None:
        for record in records:
            payload = record.payload(ingested_at=ingested_at)
            payload.pop("content")
            self.client.set_payload(
                collection_name=self.collection_name,
                payload=payload,
                points=[record.point_id],
                wait=True,
            )

    def _remove(
        self,
        records: Sequence[ExistingChunk],
        *,
        mode: str,
        timestamp: str,
    ) -> None:
        point_ids = [record.point_id for record in records]
        if not point_ids:
            return
        if mode == "hard":
            self.client.delete(
                collection_name=self.collection_name,
                points_selector=point_ids,
                wait=True,
            )
            return
        self.client.set_payload(
            collection_name=self.collection_name,
            payload={"is_deleted": True, "deleted_at": timestamp},
            points=point_ids,
            wait=True,
        )
