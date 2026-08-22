"""Dense retrieval over OpenAI embeddings with a content-addressed disk cache.

Cost/latency model:
    - The corpus is embedded in ONE batched API call at index-build time,
      then cached to ``.cache/`` keyed by a hash of the chunk contents.
      Unchanged KB -> cache hit -> zero API calls to build the index.
    - Vectors are L2-normalized before caching, so query-time similarity is
      a single matrix–vector dot product (cosine == dot on unit vectors).
    - Query embeddings cost one API call each, memoized with an LRU cache.

Failure model: a build-time API failure raises ``EmbeddingIndexError`` for
the factory to catch (it falls back to keyword mode); a query-time API
failure logs a warning and delegates to the optional ``fallback`` retriever
instead of crashing the pipeline.
"""

from __future__ import annotations

import hashlib
import logging
import re
from functools import lru_cache
from pathlib import Path

import numpy as np
from openai import OpenAI, OpenAIError

from src.config import (
    API_EMBEDDING_TIMEOUT_SECONDS,
    API_PROVIDER_MAX_RETRIES,
    EMBEDDING_CACHE_DIR,
    EMBEDDING_MODEL,
    MIN_COSINE,
    openai_api_key,
)
from src.retrievers.base import Chunk, Retriever, ScoredChunk

logger = logging.getLogger(__name__)

_HAS_SEARCHABLE_TEXT = re.compile(r"[a-zA-Z0-9฀-๿]")  # ASCII or Thai


class EmbeddingIndexError(RuntimeError):
    """Raised when the embedding index cannot be built (no key, API down)."""


def embedding_cache_path(
    chunks: list[Chunk],
    *,
    model: str = EMBEDDING_MODEL,
    cache_dir: str = EMBEDDING_CACHE_DIR,
) -> Path:
    """Return the content-addressed cache path without calling a provider."""
    fingerprint = hashlib.sha256(
        "\x00".join([model, *(chunk.as_snippet() for chunk in chunks)]).encode(
            "utf-8"
        )
    ).hexdigest()[:16]
    return Path(cache_dir) / f"embeddings-{fingerprint}.npz"


def has_usable_embedding_cache(
    chunks: list[Chunk],
    *,
    model: str = EMBEDDING_MODEL,
    cache_dir: str = EMBEDDING_CACHE_DIR,
) -> bool:
    """Return whether a safe, shape-compatible cached matrix exists."""
    path = embedding_cache_path(chunks, model=model, cache_dir=cache_dir)
    if not path.is_file():
        return False
    try:
        with np.load(path, allow_pickle=False) as archive:
            matrix = archive["embeddings"]
    except (OSError, KeyError, ValueError):
        return False
    return bool(
        matrix.ndim == 2
        and matrix.shape[0] == len(chunks)
        and matrix.shape[1] > 0
        and np.isfinite(matrix).all()
    )


def _build_client() -> OpenAI:
    """Construct the OpenAI client inside the index-build error boundary.

    ``OpenAI()`` raises ``OpenAIError`` when no credential is configured.
    Uncaught, that escapes the factory's ``EmbeddingIndexError`` handler
    and crashes a semantic/hybrid run with a provider traceback instead of
    degrading to keyword mode — so the constructor is translated here, the
    same way an index-build failure is.
    """
    try:
        return OpenAI(
            api_key=openai_api_key(),
            timeout=API_EMBEDDING_TIMEOUT_SECONDS,
            max_retries=API_PROVIDER_MAX_RETRIES,
        )
    except OpenAIError as exc:
        raise EmbeddingIndexError(
            "Could not initialize the embeddings client. "
            "Check OPENAI_API_KEY and network access, or set "
            "SEARCH_MODE=keyword."
        ) from exc


class OpenAIEmbeddingRetriever:
    """Semantic retriever: cosine similarity over ``text-embedding-3-small``.

    Complements BM25 on vocabulary-mismatch queries ("quit my job" vs the
    handbook's "resignation") but, unlike BM25, cosine similarity is never
    zero — so ``min_cosine`` is the relevance gate that keeps unanswerable
    queries returning [] instead of the least-unrelated chunk.
    """

    SOURCE = "dense"

    def __init__(
        self,
        chunks: list[Chunk],
        min_cosine: float = MIN_COSINE,
        model: str = EMBEDDING_MODEL,
        cache_dir: str = EMBEDDING_CACHE_DIR,
        fallback: Retriever | None = None,
    ) -> None:
        """Build (or load from disk cache) the embedding index.

        Args:
            chunks: Corpus to index.
            min_cosine: Cosine similarity a chunk must reach to be returned.
            model: OpenAI embedding model name.
            cache_dir: Directory for the ``.npz`` vector cache (git-ignored).
            fallback: Retriever used when a query-time API call fails.
                Leave ``None`` inside ``HybridRetriever`` — there the BM25
                side already covers the failure, and a fallback would count
                the same BM25 evidence twice during fusion.

        Raises:
            EmbeddingIndexError: If the client cannot be constructed (no
                credential configured), or if no cache exists and the API
                call fails.
        """
        self._chunks = chunks
        self._min_cosine = min_cosine
        self._model = model
        self._fallback = fallback
        self._query_failure_count = 0
        # One client per retriever: reuses the HTTPS connection across
        # query embeddings — a fresh client per call would pay the TLS
        # handshake (~hundreds of ms) on every single query.
        self._client = _build_client()
        self.last_index_tokens: int | None = None  # filled on a cache miss

        # Content-addressed cache key: any change to the KB text (or the
        # embedding model) changes the hash, forcing an automatic rebuild.
        self._cache_path = embedding_cache_path(
            chunks,
            model=model,
            cache_dir=cache_dir,
        )

        self._matrix = self._load_or_build_index()
        # Bound per-instance so the memo dies with the retriever, and the
        # cache key is simply the query string.
        self._embed_query = lru_cache(maxsize=256)(self._embed_query_uncached)

    @property
    def query_failure_count(self) -> int:
        """Number of query embedding calls that degraded after provider errors."""
        return self._query_failure_count

    def _load_or_build_index(self) -> np.ndarray:
        """Return the (n_chunks, dim) unit-normalized embedding matrix."""
        if self._cache_path.is_file():
            try:
                with np.load(self._cache_path, allow_pickle=False) as archive:
                    matrix = archive["embeddings"]
                if (
                    matrix.ndim == 2
                    and matrix.shape[0] == len(self._chunks)
                    and matrix.shape[1] > 0
                    and np.isfinite(matrix).all()
                ):
                    logger.info("Embedding cache hit: %s", self._cache_path)
                    return matrix
            except (OSError, KeyError, ValueError):
                pass
            # A hash collision this shape mismatch implies is practically
            # impossible; corruption or a legacy format is more likely.
            logger.warning("Embedding cache is invalid; rebuilding index.")

        texts = [chunk.as_snippet() for chunk in self._chunks]
        try:
            # ONE batched call for the whole corpus — never per chunk.
            response = self._client.embeddings.create(model=self._model, input=texts)
        except OpenAIError as exc:
            raise EmbeddingIndexError(
                f"Could not build the embedding index with model "
                f"'{self._model}'. Check OPENAI_API_KEY and network "
                "access, or set SEARCH_MODE=keyword."
            ) from exc

        matrix = np.array([item.embedding for item in response.data], dtype=np.float32)
        # Normalize once at build time so search is a plain dot product.
        matrix /= np.linalg.norm(matrix, axis=1, keepdims=True)
        self.last_index_tokens = response.usage.total_tokens

        self._cache_path.parent.mkdir(parents=True, exist_ok=True)
        np.savez_compressed(self._cache_path, embeddings=matrix)
        logger.info(
            "Embedded %d chunks in one call (%s tokens); cached to %s",
            len(texts),
            self.last_index_tokens,
            self._cache_path,
        )
        return matrix

    def _embed_query_uncached(self, query: str) -> np.ndarray:
        response = self._client.embeddings.create(model=self._model, input=[query])
        vector = np.array(response.data[0].embedding, dtype=np.float32)
        return vector / np.linalg.norm(vector)

    def search(self, query: str, top_k: int) -> list[ScoredChunk]:
        """Return up to ``top_k`` chunks with cosine >= ``min_cosine``.

        Empty or symbol-only queries return [] without an API call. On a
        query-time API failure the configured ``fallback`` answers instead
        (its hits keep their own ``source`` label, making the degradation
        visible to evaluation); without a fallback the failure yields [].
        """
        if top_k <= 0 or not _HAS_SEARCHABLE_TEXT.search(query):
            return []
        try:
            query_vector = self._embed_query(query)
        except OpenAIError:
            self._query_failure_count += 1
            logger.warning(
                "Query embedding failed; falling back to %s.",
                type(self._fallback).__name__ if self._fallback else "no results",
            )
            return self._fallback.search(query, top_k) if self._fallback else []

        similarities = self._matrix @ query_vector  # cosine, via unit vectors
        order = np.argsort(similarities)[::-1][:top_k]
        return [
            ScoredChunk(
                chunk=self._chunks[i],
                score=float(similarities[i]),
                source=self.SOURCE,
            )
            for i in order
            if similarities[i] >= self._min_cosine
        ]
