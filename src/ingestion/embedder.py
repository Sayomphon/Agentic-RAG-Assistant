"""Bounded OpenAI batch embeddings for incremental ingestion."""

from __future__ import annotations

import math
import random
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Protocol

import numpy as np
from openai import (
    APIConnectionError,
    APITimeoutError,
    InternalServerError,
    OpenAI,
    OpenAIError,
    RateLimitError,
)

from src.config import (
    API_EMBEDDING_TIMEOUT_SECONDS,
    API_PROVIDER_MAX_RETRIES,
    openai_api_key,
)


class EmbeddingError(RuntimeError):
    """Base sanitized embedding failure."""


class EmbeddingProviderError(EmbeddingError):
    """Raised when the external provider cannot complete a batch."""

    def __init__(self, message: str, *, api_calls: int = 0) -> None:
        super().__init__(message)
        self.api_calls = api_calls


class EmbeddingResponseError(EmbeddingError):
    """Raised when a provider response is incomplete or unsafe to persist."""


class LocalEmbeddingCacheMiss(EmbeddingError):
    """Raised when an exact requested snippet is absent from the local cache."""


@dataclass(frozen=True)
class EmbeddingBatch:
    vectors: tuple[tuple[float, ...], ...]
    total_tokens: int
    api_calls: int

    @property
    def vector_size(self) -> int:
        return len(self.vectors[0]) if self.vectors else 0


class BatchEmbedder(Protocol):
    """Injectable boundary used by the ingestion pipeline and tests."""

    requires_external_transfer: bool

    def embed_texts(
        self,
        texts: Sequence[str],
        *,
        batch_size: int,
    ) -> EmbeddingBatch:
        ...


class LocalCorpusCacheEmbedder:
    """Exact-text adapter over a validated Track A corpus embedding cache."""

    requires_external_transfer = False

    def __init__(self, vectors_by_text: dict[str, tuple[float, ...]]) -> None:
        if not vectors_by_text:
            raise LocalEmbeddingCacheMiss("Local corpus embedding cache is empty.")
        dimensions = {len(vector) for vector in vectors_by_text.values()}
        if len(dimensions) != 1 or 0 in dimensions:
            raise LocalEmbeddingCacheMiss(
                "Local corpus embedding cache has inconsistent dimensions."
            )
        self._vectors_by_text = vectors_by_text

    @classmethod
    def from_chunks(
        cls,
        chunks: Sequence[object],
        *,
        model: str,
        cache_dir: str,
    ) -> "LocalCorpusCacheEmbedder":
        """Load only the content-addressed cache matching model and corpus."""
        from src.retrievers.dense import embedding_cache_path

        path = embedding_cache_path(list(chunks), model=model, cache_dir=cache_dir)
        if not path.is_file():
            raise LocalEmbeddingCacheMiss(
                "No exact local corpus embedding cache is available."
            )
        try:
            with np.load(path, allow_pickle=False) as archive:
                matrix = archive["embeddings"]
        except (OSError, KeyError, ValueError) as exc:
            raise LocalEmbeddingCacheMiss(
                "Local corpus embedding cache is unreadable."
            ) from exc
        if (
            matrix.ndim != 2
            or matrix.shape[0] != len(chunks)
            or matrix.shape[1] <= 0
            or not np.isfinite(matrix).all()
        ):
            raise LocalEmbeddingCacheMiss(
                "Local corpus embedding cache shape is invalid."
            )
        vectors_by_text: dict[str, tuple[float, ...]] = {}
        for chunk, vector in zip(chunks, matrix, strict=True):
            text = chunk.as_snippet()
            values = tuple(float(value) for value in vector)
            prior = vectors_by_text.get(text)
            if prior is not None and prior != values:
                raise LocalEmbeddingCacheMiss(
                    "Duplicate local snippets have inconsistent cached vectors."
                )
            vectors_by_text[text] = values
        return cls(vectors_by_text)

    def embed_texts(
        self,
        texts: Sequence[str],
        *,
        batch_size: int,
    ) -> EmbeddingBatch:
        if batch_size <= 0:
            raise ValueError("batch_size must be greater than zero.")
        try:
            vectors = tuple(self._vectors_by_text[text] for text in texts)
        except KeyError as exc:
            raise LocalEmbeddingCacheMiss(
                "Changed content is absent from the exact local embedding cache."
            ) from exc
        return EmbeddingBatch(vectors, total_tokens=0, api_calls=0)


_RETRYABLE_ERRORS = (
    APIConnectionError,
    APITimeoutError,
    InternalServerError,
    RateLimitError,
)


class OpenAIBatchEmbedder:
    """Batch OpenAI embeddings with bounded retry and response validation."""

    requires_external_transfer = True

    def __init__(
        self,
        *,
        model: str,
        client: OpenAI | None = None,
        max_retries: int = API_PROVIDER_MAX_RETRIES,
        base_delay_seconds: float = 0.5,
        max_delay_seconds: float = 4.0,
        sleeper: Callable[[float], None] = time.sleep,
        jitter: Callable[[float, float], float] = random.uniform,
    ) -> None:
        if not model.strip():
            raise ValueError("Embedding model must not be blank.")
        if max_retries < 0:
            raise ValueError("max_retries must be non-negative.")
        if base_delay_seconds < 0 or max_delay_seconds < 0:
            raise ValueError("Embedding retry delays must be non-negative.")
        self.model = model
        # This adapter owns retry telemetry and backoff, so SDK retries are
        # disabled to prevent multiplicative attempts hidden inside one call.
        self._client = client or OpenAI(
            api_key=openai_api_key(),
            timeout=API_EMBEDDING_TIMEOUT_SECONDS,
            max_retries=0,
        )
        self._max_retries = max_retries
        self._base_delay = base_delay_seconds
        self._max_delay = max_delay_seconds
        self._sleep = sleeper
        self._jitter = jitter

    def embed_texts(
        self,
        texts: Sequence[str],
        *,
        batch_size: int,
    ) -> EmbeddingBatch:
        if batch_size <= 0:
            raise ValueError("batch_size must be greater than zero.")
        if any(not text.strip() for text in texts):
            raise ValueError("Embedding input must not contain blank text.")
        if not texts:
            return EmbeddingBatch((), 0, 0)

        vectors: list[tuple[float, ...]] = []
        total_tokens = 0
        api_calls = 0
        expected_dimension: int | None = None
        for start in range(0, len(texts), batch_size):
            batch = list(texts[start : start + batch_size])
            response, calls = self._request_batch(batch)
            api_calls += calls
            ordered = self._validated_vectors(response, expected_count=len(batch))
            if expected_dimension is None:
                expected_dimension = len(ordered[0])
            if any(len(vector) != expected_dimension for vector in ordered):
                raise EmbeddingResponseError(
                    "Embedding response contains inconsistent vector dimensions."
                )
            vectors.extend(ordered)
            usage = getattr(response, "usage", None)
            total_tokens += int(getattr(usage, "total_tokens", 0) or 0)
        return EmbeddingBatch(tuple(vectors), total_tokens, api_calls)

    def _request_batch(self, batch: list[str]) -> tuple[object, int]:
        calls = 0
        for attempt in range(self._max_retries + 1):
            calls += 1
            try:
                return (
                    self._client.embeddings.create(model=self.model, input=batch),
                    calls,
                )
            except _RETRYABLE_ERRORS as exc:
                if attempt >= self._max_retries:
                    raise EmbeddingProviderError(
                        "Embedding provider remained unavailable after bounded retries.",
                        api_calls=calls,
                    ) from exc
                ceiling = min(
                    self._max_delay,
                    self._base_delay * (2**attempt),
                )
                self._sleep(self._jitter(0.0, ceiling))
            except OpenAIError as exc:
                raise EmbeddingProviderError(
                    "Embedding provider rejected the request.",
                    api_calls=calls,
                ) from exc
        raise AssertionError("unreachable")

    @staticmethod
    def _validated_vectors(
        response: object,
        *,
        expected_count: int,
    ) -> tuple[tuple[float, ...], ...]:
        data = getattr(response, "data", None)
        if not isinstance(data, list) or len(data) != expected_count:
            raise EmbeddingResponseError(
                "Embedding response count does not match the request."
            )
        indexed: dict[int, tuple[float, ...]] = {}
        for position, item in enumerate(data):
            index = int(getattr(item, "index", position))
            raw_vector = getattr(item, "embedding", None)
            if index in indexed or not isinstance(raw_vector, list) or not raw_vector:
                raise EmbeddingResponseError("Embedding response contains invalid items.")
            vector = tuple(float(value) for value in raw_vector)
            if not all(math.isfinite(value) for value in vector):
                raise EmbeddingResponseError(
                    "Embedding response contains non-finite values."
                )
            indexed[index] = vector
        if set(indexed) != set(range(expected_count)):
            raise EmbeddingResponseError("Embedding response indexes are invalid.")
        return tuple(indexed[index] for index in range(expected_count))
