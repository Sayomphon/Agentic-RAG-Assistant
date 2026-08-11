from __future__ import annotations

import unittest
from types import SimpleNamespace
import tempfile
from pathlib import Path

import httpx
import numpy as np
from openai import APIConnectionError

from src.ingestion.embedder import (
    EmbeddingResponseError,
    LocalCorpusCacheEmbedder,
    LocalEmbeddingCacheMiss,
    OpenAIBatchEmbedder,
)
from src.retrievers.base import Chunk
from src.retrievers.dense import embedding_cache_path


class _Embeddings:
    def __init__(self, responses) -> None:
        self.responses = list(responses)
        self.calls = 0

    def create(self, **kwargs):
        self.calls += 1
        value = self.responses.pop(0)
        if isinstance(value, BaseException):
            raise value
        return value


def _response(vectors):
    return SimpleNamespace(
        data=[
            SimpleNamespace(index=index, embedding=vector)
            for index, vector in enumerate(vectors)
        ],
        usage=SimpleNamespace(total_tokens=len(vectors) * 3),
    )


class OpenAIBatchEmbedderTests(unittest.TestCase):
    def test_batches_and_aggregates_usage(self) -> None:
        embeddings = _Embeddings([
            _response([[1.0, 0.0], [0.0, 1.0]]),
            _response([[0.5, 0.5]]),
        ])
        embedder = OpenAIBatchEmbedder(
            model="test",
            client=SimpleNamespace(embeddings=embeddings),
        )
        result = embedder.embed_texts(["a", "b", "c"], batch_size=2)
        self.assertEqual(len(result.vectors), 3)
        self.assertEqual(result.vector_size, 2)
        self.assertEqual((result.api_calls, result.total_tokens), (2, 9))

    def test_retry_is_bounded_and_uses_injected_delay(self) -> None:
        request = httpx.Request("POST", "https://api.openai.com/v1/embeddings")
        embeddings = _Embeddings([
            APIConnectionError(request=request),
            _response([[1.0, 0.0]]),
        ])
        delays: list[float] = []
        embedder = OpenAIBatchEmbedder(
            model="test",
            client=SimpleNamespace(embeddings=embeddings),
            max_retries=1,
            sleeper=delays.append,
            jitter=lambda _low, high: high,
        )
        result = embedder.embed_texts(["a"], batch_size=1)
        self.assertEqual(result.api_calls, 2)
        self.assertEqual(delays, [0.5])

    def test_invalid_response_is_rejected_before_storage(self) -> None:
        embeddings = _Embeddings([_response([[1.0], [2.0, 3.0]])])
        embedder = OpenAIBatchEmbedder(
            model="test",
            client=SimpleNamespace(embeddings=embeddings),
        )
        with self.assertRaisesRegex(EmbeddingResponseError, "dimensions"):
            embedder.embed_texts(["a", "b"], batch_size=2)


class LocalCorpusCacheEmbedderTests(unittest.TestCase):
    def test_exact_cache_reuse_returns_vectors_without_api_calls(self) -> None:
        chunks = [Chunk("A", "one", 0), Chunk("B", "two", 1)]
        with tempfile.TemporaryDirectory() as directory:
            path = embedding_cache_path(chunks, model="test", cache_dir=directory)
            path.parent.mkdir(parents=True, exist_ok=True)
            np.savez_compressed(
                path,
                embeddings=np.array([[1.0, 0.0], [0.0, 1.0]], dtype=np.float32),
            )
            embedder = LocalCorpusCacheEmbedder.from_chunks(
                chunks,
                model="test",
                cache_dir=directory,
            )
            result = embedder.embed_texts(
                [chunk.as_snippet() for chunk in chunks],
                batch_size=2,
            )
        self.assertEqual(result.api_calls, 0)
        self.assertEqual(result.total_tokens, 0)
        self.assertEqual(result.vector_size, 2)

    def test_changed_text_fails_closed_on_cache_miss(self) -> None:
        embedder = LocalCorpusCacheEmbedder({"[A]\none": (1.0, 0.0)})
        with self.assertRaisesRegex(LocalEmbeddingCacheMiss, "Changed content"):
            embedder.embed_texts(["[A]\nchanged"], batch_size=1)


if __name__ == "__main__":
    unittest.main()
