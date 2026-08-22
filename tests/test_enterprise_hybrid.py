from __future__ import annotations

import logging
import unittest
from dataclasses import replace
from datetime import datetime, timezone

from qdrant_client import QdrantClient, models

from src.retrievers.base import Chunk, ScoredChunk
from src.retrievers.enterprise import EnterpriseHybridRetriever
from src.retrievers.context import ContextBuilder
from src.security import IdentityContext, RetrievalRequest

AS_OF = datetime(2026, 8, 22, tzinfo=timezone.utc)


def _payload(
    chunk_id: str,
    title: str,
    *,
    stable_index: int,
    tenant_id: str = "tenant-a",
    acl_groups: list[str] | None = None,
) -> dict[str, object]:
    return {
        "chunk_id": chunk_id,
        "document_id": f"document-{chunk_id}",
        "document_version": "version-1",
        "source_uri": "file:///synthetic.txt",
        "source_file": "synthetic.txt",
        "title": title,
        "content": f"{title} remote work approval evidence",
        "stable_index": stable_index,
        "tenant_id": tenant_id,
        "classification": "internal",
        "acl_groups": ["hr"] if acl_groups is None else acl_groups,
        "is_deleted": False,
        "effective_from": "2020-01-01T00:00:00Z",
        "effective_to": None,
    }


class _OrderedKeyword:
    def __init__(self, chunks: list[Chunk]) -> None:
        self.chunks = chunks

    def search(self, _query: str, top_k: int) -> list[ScoredChunk]:
        return [
            ScoredChunk(chunk, float(len(self.chunks) - rank), "bm25")
            for rank, chunk in enumerate(reversed(self.chunks))
        ][:top_k]


class _SpyReranker:
    def __init__(self, *, fail: bool = False) -> None:
        self.fail = fail
        self.candidates: list[ScoredChunk] = []

    def rerank(
        self,
        _query: str,
        candidates: list[ScoredChunk],
        top_k: int,
    ) -> list[ScoredChunk]:
        self.candidates = candidates
        if self.fail:
            raise RuntimeError("synthetic failure")
        return [
            replace(
                hit,
                score=float(len(candidates) - rank),
                retrieval_score=hit.score,
                reranker_score=float(len(candidates) - rank),
            )
            for rank, hit in enumerate(reversed(candidates))
        ][:top_k]


class EnterpriseHybridRetrieverTests(unittest.TestCase):
    def setUp(self) -> None:
        self.client = QdrantClient(":memory:")
        self.client.create_collection(
            "protected",
            vectors_config=models.VectorParams(size=2, distance=models.Distance.COSINE),
        )
        self.client.upsert(
            "protected",
            points=[
                models.PointStruct(
                    id=1,
                    vector=[1.0, 0.0],
                    payload=_payload("chunk-a", "Allowed A", stable_index=7),
                ),
                models.PointStruct(
                    id=2,
                    vector=[0.9, 0.1],
                    payload=_payload("chunk-b", "Allowed B", stable_index=7),
                ),
                models.PointStruct(
                    id=3,
                    vector=[1.0, 0.0],
                    payload=_payload(
                        "chunk-secret",
                        "NEVER_REACH_RERANKER",
                        stable_index=9,
                        tenant_id="tenant-b",
                    ),
                ),
            ],
        )
        self.identity = IdentityContext(
            user_id="employee-1",
            tenant_id="tenant-a",
            acl_groups=("hr",),
            allowed_classifications=("internal",),
        )

    def tearDown(self) -> None:
        self.client.close()

    def _retriever(self, **overrides: object) -> EnterpriseHybridRetriever:
        settings: dict[str, object] = {
            "collection_name": "protected",
            "embedding_model": "test",
            "min_dense_score": -1.0,
            "lexical_candidate_k": 30,
            "dense_candidate_k": 30,
            "fusion_candidate_k": 40,
            "rerank_candidate_k": 20,
            "lexical_page_size": 2,
            "lexical_max_chunks": 10,
            "keyword_factory": _OrderedKeyword,
            "embed_query": lambda _query: [1.0, 0.0],
        }
        settings.update(overrides)
        return EnterpriseHybridRetriever(self.client, **settings)  # type: ignore[arg-type]

    def _request(self, top_k: int = 6) -> RetrievalRequest:
        return RetrievalRequest("remote work approval", top_k, self.identity, AS_OF)

    def test_unauthorized_text_never_reaches_candidates_or_reranker(self) -> None:
        reranker = _SpyReranker()
        hits = self._retriever(reranker=reranker).search_request(self._request())
        candidate_text = " ".join(hit.text for hit in reranker.candidates)
        result_text = " ".join(hit.text for hit in hits)
        self.assertNotIn("NEVER_REACH_RERANKER", candidate_text)
        self.assertNotIn("NEVER_REACH_RERANKER", result_text)
        self.assertEqual({hit.metadata.chunk_id for hit in hits}, {"chunk-a", "chunk-b"})
        generator_context = ContextBuilder().build(hits)
        self.assertNotIn("NEVER_REACH_RERANKER", " ".join(generator_context.snippets))

    def test_fusion_uses_chunk_id_and_preserves_ranks_raw_scores_and_version(self) -> None:
        hits = self._retriever().search_request(self._request())
        self.assertEqual(len(hits), 2)
        self.assertEqual({hit.chunk.index for hit in hits}, {7})
        for hit in hits:
            self.assertEqual(hit.source, "bm25+dense")
            self.assertIsNotNone(hit.metadata.bm25_rank)
            self.assertIsNotNone(hit.metadata.dense_rank)
            self.assertIsNotNone(hit.metadata.bm25_score)
            self.assertIsNotNone(hit.metadata.dense_score)
            self.assertEqual(hit.metadata.fusion_score, hit.score)
            self.assertEqual(hit.metadata.document_version, "version-1")

    def test_repeated_requests_have_deterministic_order_and_metadata(self) -> None:
        retriever = self._retriever()
        first = retriever.search_request(self._request())
        second = retriever.search_request(self._request())
        self.assertEqual(first, second)

    def test_reranker_failure_falls_back_only_to_authorized_fusion_order(self) -> None:
        reranker = _SpyReranker(fail=True)
        retriever = self._retriever(reranker=reranker)
        with self.assertLogs("src.retrievers.enterprise", logging.WARNING) as captured:
            hits = retriever.search_request(self._request(top_k=1))
        self.assertEqual(len(hits), 1)
        self.assertEqual(retriever.reranker_fallback_count, 1)
        self.assertNotIn("synthetic failure", " ".join(captured.output))
        self.assertNotIn("NEVER_REACH_RERANKER", hits[0].text)

    def test_reranker_answerability_threshold_removes_low_score_evidence(self) -> None:
        reranker = _SpyReranker()
        retriever = self._retriever(
            reranker=reranker,
            min_reranker_score=3.0,
        )
        self.assertEqual(retriever.search_request(self._request()), [])

    def test_missing_identity_and_embedding_failure_return_no_evidence(self) -> None:
        retriever = self._retriever()
        self.assertEqual(retriever.search("remote work", 5), [])
        self.assertEqual(retriever.missing_identity_count, 1)

        failing = self._retriever(
            embed_query=lambda _query: (_ for _ in ()).throw(RuntimeError("secret"))
        )
        with self.assertLogs("src.retrievers.enterprise", logging.WARNING) as captured:
            self.assertEqual(failing.search_request(self._request()), [])
        self.assertEqual(failing.query_failure_count, 1)
        self.assertNotIn("secret", " ".join(captured.output))

    def test_authorized_lexical_bound_fails_closed(self) -> None:
        retriever = self._retriever(lexical_page_size=1, lexical_max_chunks=1)
        with self.assertLogs("src.retrievers.enterprise", logging.WARNING):
            self.assertEqual(retriever.search_request(self._request()), [])
        self.assertEqual(retriever.query_failure_count, 1)


if __name__ == "__main__":
    unittest.main()
