"""Tests for the embedding retriever's failure boundary.

Every failure is injected at the OpenAI client, so these run offline and
make no network call. What they pin down is the degradation contract: a
provider problem must surface as ``EmbeddingIndexError`` — the one
exception the factory knows how to fall back from — never as a raw
provider error escaping into the pipeline.
"""

from __future__ import annotations

import tempfile
import unittest
from unittest.mock import Mock, patch

import numpy as np
from openai import OpenAIError

from src.config import HYBRID_MIN_COSINE, MIN_COSINE
from src.retrievers import factory
from src.retrievers.base import Chunk
from src.retrievers.dense import (
    EmbeddingIndexError,
    OpenAIEmbeddingRetriever,
    embedding_cache_path,
    has_usable_embedding_cache,
)
from src.retrievers.keyword import BM25Retriever
from src.retrievers.reranker import RerankingRetriever

_CHUNKS = [Chunk(title="T0", text="remote work requires approval", index=0)]


class DenseFailureBoundaryTests(unittest.TestCase):
    """Client construction and index build share one error boundary."""

    @patch("src.retrievers.dense.OpenAI", side_effect=OpenAIError("Missing credentials."))
    def test_client_construction_failure_is_translated(self, _mock_openai: Mock) -> None:
        with self.assertRaises(EmbeddingIndexError) as caught:
            OpenAIEmbeddingRetriever(_CHUNKS, cache_dir="/nonexistent-cache")
        self.assertNotIn("Missing credentials", str(caught.exception))

    @patch("src.retrievers.dense.OpenAI")
    def test_index_build_failure_is_translated(self, mock_openai: Mock) -> None:
        mock_openai.return_value.embeddings.create.side_effect = OpenAIError("API down")
        with self.assertRaises(EmbeddingIndexError) as caught:
            OpenAIEmbeddingRetriever(_CHUNKS, cache_dir="/nonexistent-cache")
        self.assertNotIn("API down", str(caught.exception))

    def test_query_failure_is_counted_before_degradation(self) -> None:
        retriever = object.__new__(OpenAIEmbeddingRetriever)
        retriever._query_failure_count = 0
        retriever._fallback = None
        retriever._embed_query = Mock(side_effect=OpenAIError("API down"))

        with self.assertLogs("src.retrievers.dense", level="WARNING") as logs:
            self.assertEqual(retriever.search("remote work", top_k=1), [])
        self.assertEqual(retriever.query_failure_count, 1)
        self.assertNotIn("API down", "\n".join(logs.output))

    def test_cache_readiness_returns_a_json_safe_python_bool(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            cache_path = embedding_cache_path(
                _CHUNKS,
                cache_dir=directory,
            )
            cache_path.parent.mkdir(parents=True, exist_ok=True)
            np.savez_compressed(
                cache_path,
                embeddings=np.array([[1.0, 0.0]], dtype=np.float32),
            )

            ready = has_usable_embedding_cache(
                _CHUNKS,
                cache_dir=directory,
            )

        self.assertIs(type(ready), bool)
        self.assertTrue(ready)


class FactoryDegradationTests(unittest.TestCase):
    """A missing credential degrades retrieval; it never crashes the run."""

    def setUp(self) -> None:
        # The factory caches one retriever per mode for the process, so a
        # failure injected here must not leak into (or out of) other tests.
        factory._build_retriever.cache_clear()
        self.addCleanup(factory._build_retriever.cache_clear)

    @patch("src.retrievers.dense.OpenAI", side_effect=OpenAIError("Missing credentials."))
    def test_semantic_mode_falls_back_to_keyword(self, _mock_openai: Mock) -> None:
        self.assertIsInstance(factory.get_retriever("semantic"), BM25Retriever)

    @patch("src.retrievers.dense.OpenAI", side_effect=OpenAIError("Missing credentials."))
    def test_hybrid_mode_falls_back_to_a_single_keyword_index(
        self, _mock_openai: Mock
    ) -> None:
        # Plain BM25, not a fusion wrapper around it — so the lexical
        # evidence is counted once, not once per fused side.
        self.assertIsInstance(factory.get_retriever("hybrid"), BM25Retriever)

    @patch("src.retrievers.dense.OpenAIEmbeddingRetriever")
    def test_successful_hybrid_mode_adds_reranking_and_preserves_identity(
        self,
        mock_dense: Mock,
    ) -> None:
        mock_dense.return_value = Mock()

        retriever = factory.get_retriever("hybrid")

        self.assertIsInstance(retriever, RerankingRetriever)
        self.assertEqual(retriever.SOURCE, "hybrid")

    @patch("src.retrievers.dense.OpenAIEmbeddingRetriever")
    def test_semantic_and_hybrid_use_independent_cosine_gates(
        self,
        mock_dense: Mock,
    ) -> None:
        mock_dense.return_value = Mock()

        factory.get_retriever("semantic")
        factory.get_retriever("hybrid")

        semantic_call, hybrid_call = mock_dense.call_args_list
        self.assertEqual(semantic_call.kwargs["min_cosine"], MIN_COSINE)
        self.assertEqual(
            hybrid_call.kwargs["min_cosine"],
            HYBRID_MIN_COSINE,
        )

    def test_explicit_local_aliases_reuse_existing_cached_backends(self) -> None:
        with patch("src.retrievers.dense.OpenAIEmbeddingRetriever") as mock_dense:
            mock_dense.return_value = Mock()
            self.assertIs(
                factory.get_retriever("semantic"),
                factory.get_retriever("semantic_local"),
            )
            self.assertIs(
                factory.get_retriever("hybrid"),
                factory.get_retriever("hybrid_local"),
            )

    @patch("src.ingestion.qdrant_store.build_qdrant_client")
    def test_qdrant_initialization_failure_falls_back_to_keyword(
        self,
        mock_client: Mock,
    ) -> None:
        mock_client.return_value.collection_exists.side_effect = RuntimeError("offline")
        self.assertIsInstance(factory.get_retriever("qdrant"), BM25Retriever)
        mock_client.return_value.close.assert_called_once_with()


if __name__ == "__main__":
    unittest.main()
