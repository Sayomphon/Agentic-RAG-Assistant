"""Opt-in Qdrant server integration; skipped by the default offline suite."""

from __future__ import annotations

import os
import tempfile
import unittest
import uuid
from pathlib import Path

from qdrant_client import QdrantClient

from src.ingestion.embedder import EmbeddingBatch
from src.ingestion.pipeline import run_ingestion
from src.ingestion.qdrant_store import QdrantStore
from src.retrievers.qdrant import QdrantRetriever

_INTEGRATION_URL = os.getenv("QDRANT_INTEGRATION_URL", "").strip()


class _DeterministicEmbedder:
    requires_external_transfer = False

    def embed_texts(self, texts, *, batch_size: int) -> EmbeddingBatch:
        vectors = tuple(
            (float(index + 1), float(len(text)), 1.0, 0.5)
            for index, text in enumerate(texts)
        )
        return EmbeddingBatch(vectors, total_tokens=0, api_calls=0)


@unittest.skipUnless(_INTEGRATION_URL, "QDRANT_INTEGRATION_URL is not set")
class QdrantServerIntegrationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.client = QdrantClient(url=_INTEGRATION_URL)
        cls.collection = f"phase1_verify_{uuid.uuid4().hex}"

    @classmethod
    def tearDownClass(cls) -> None:
        if cls.client.collection_exists(cls.collection):
            cls.client.delete_collection(cls.collection)
        cls.client.close()

    def test_incremental_lifecycle_and_filtered_retrieval(self) -> None:
        store = QdrantStore(self.client, self.collection)
        embedder = _DeterministicEmbedder()
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / "kb.txt"
            source.write_text("--- A ---\none\n--- B ---\ntwo", encoding="utf-8")

            initial = run_ingestion(
                source=source,
                tenant_id="integration-tenant",
                store=store,
                embedder=embedder,
                dry_run=False,
                allow_corpus_embeddings=False,
            )
            unchanged = run_ingestion(
                source=source,
                tenant_id="integration-tenant",
                store=store,
                embedder=embedder,
                dry_run=False,
                allow_corpus_embeddings=False,
            )
            source.write_text("--- A ---\nchanged", encoding="utf-8")
            updated = run_ingestion(
                source=source,
                tenant_id="integration-tenant",
                store=store,
                embedder=embedder,
                dry_run=False,
                allow_corpus_embeddings=False,
            )

        self.assertEqual((initial.new, initial.embedding_api_calls), (2, 0))
        self.assertEqual((unchanged.unchanged, unchanged.embedding_api_calls), (2, 0))
        self.assertEqual((updated.changed, updated.deleted), (1, 1))
        current = store.load_existing(
            tenant_id="integration-tenant",
            ingestion_scope=next(
                item.payload["ingestion_scope"]
                for item in self.client.scroll(
                    self.collection,
                    limit=1,
                    with_payload=True,
                    with_vectors=False,
                )[0]
            ),
        )
        self.assertEqual(len(current), 2)
        self.assertEqual(sum(item.is_deleted for item in current), 1)

        active_record = next(item for item in current if not item.is_deleted)
        point = self.client.retrieve(
            self.collection,
            ids=[active_record.point_id],
            with_payload=False,
            with_vectors=True,
        )[0]
        retriever = QdrantRetriever(
            self.client,
            collection_name=self.collection,
            tenant_id="integration-tenant",
            embedding_model="test",
            min_score=-1.0,
            embed_query=lambda _query: point.vector,
        )
        hits = retriever.search("policy", top_k=5)
        self.assertEqual([hit.title for hit in hits], ["A"])


if __name__ == "__main__":
    unittest.main()
