from __future__ import annotations

import unittest
from datetime import datetime, timezone

from qdrant_client import QdrantClient, models

from src.retrievers.base import Chunk, ScoredChunk
from src.retrievers.qdrant import QdrantRetriever, QdrantRetrieverError


class _Fallback:
    def __init__(self) -> None:
        self.calls = []

    def search(self, query: str, top_k: int) -> list[ScoredChunk]:
        self.calls.append((query, top_k))
        return [ScoredChunk(Chunk("Fallback", "safe", 999), 1.0, "bm25")][:top_k]


def _payload(
    *,
    title: str,
    tenant: str = "tenant-a",
    deleted: bool = False,
    effective_from: str = "2020-01-01T00:00:00Z",
    effective_to: str | None = None,
    stable_index: int = 1,
) -> dict[str, object]:
    return {
        "title": title,
        "content": f"{title} evidence",
        "source_file": "kb.txt",
        "stable_index": stable_index,
        "tenant_id": tenant,
        "is_deleted": deleted,
        "effective_from": effective_from,
        "effective_to": effective_to,
    }


class QdrantRetrieverTests(unittest.TestCase):
    def setUp(self) -> None:
        self.client = QdrantClient(":memory:")
        self.client.create_collection(
            "test",
            vectors_config=models.VectorParams(size=2, distance=models.Distance.COSINE),
        )
        self.client.upsert(
            "test",
            points=[
                models.PointStruct(id=1, vector=[1.0, 0.0], payload=_payload(title="Active", stable_index=1)),
                models.PointStruct(id=2, vector=[0.9, 0.1], payload=_payload(title="Other tenant", tenant="tenant-b", stable_index=2)),
                models.PointStruct(id=3, vector=[0.8, 0.2], payload=_payload(title="Deleted", deleted=True, stable_index=3)),
                models.PointStruct(id=4, vector=[0.7, 0.3], payload=_payload(title="Expired", effective_to="2025-01-01T00:00:00Z", stable_index=4)),
                models.PointStruct(id=5, vector=[0.6, 0.4], payload=_payload(title="Future", effective_from="2030-01-01T00:00:00Z", stable_index=5)),
            ],
        )

    def tearDown(self) -> None:
        self.client.close()

    def _retriever(self, **kwargs) -> QdrantRetriever:
        return QdrantRetriever(
            self.client,
            collection_name="test",
            tenant_id="tenant-a",
            embedding_model="test",
            min_score=-1.0,
            embed_query=lambda _query: [1.0, 0.0],
            now=lambda: datetime(2026, 8, 11, tzinfo=timezone.utc),
            **kwargs,
        )

    def test_backend_filter_enforces_tenant_lifecycle_and_effective_time(self) -> None:
        retriever = self._retriever()
        hits = retriever.search("policy", top_k=10)
        self.assertEqual([hit.title for hit in hits], ["Active"])
        self.assertEqual(hits[0].source, "qdrant")
        self.assertEqual(hits[0].source_file, "kb.txt")
        self.assertGreaterEqual(retriever.last_query_embedding_ms, 0.0)
        self.assertGreaterEqual(retriever.last_vector_search_ms, 0.0)

    def test_boundary_inputs_do_not_call_embedding_or_backend(self) -> None:
        calls: list[str] = []
        retriever = QdrantRetriever(
            self.client,
            collection_name="test",
            tenant_id="tenant-a",
            embedding_model="test",
            min_score=-1.0,
            embed_query=lambda query: calls.append(query) or [1.0, 0.0],
        )
        for query, top_k in (("", 2), ("?!", 2), ("valid", 0), ("valid", -1)):
            self.assertEqual(retriever.search(query, top_k), [])
        self.assertEqual(calls, [])

    def test_query_or_payload_failure_uses_fallback_and_counts(self) -> None:
        fallback = _Fallback()
        retriever = self._retriever(fallback=fallback)
        retriever._embed_query = lambda _query: [1.0]
        hits = retriever.search("policy", 1)
        self.assertEqual(hits[0].source, "bm25")
        self.assertEqual(retriever.query_failure_count, 1)
        self.assertEqual(fallback.calls, [("policy", 1)])

    def test_missing_collection_fails_initialization(self) -> None:
        with self.assertRaisesRegex(QdrantRetrieverError, "does not exist"):
            QdrantRetriever(
                self.client,
                collection_name="missing",
                tenant_id="tenant-a",
                embedding_model="test",
                min_score=0.0,
                embed_query=lambda _query: [1.0, 0.0],
            )


if __name__ == "__main__":
    unittest.main()
