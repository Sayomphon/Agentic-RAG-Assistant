"""Retriever selection: one place that maps a search mode to an instance.

Build-once guarantee: every mode is built at most once per process (an
``lru_cache`` per mode), and all modes share the SAME chunk list and one
BM25 index — hybrid never builds the lexical side twice.

Laziness guarantee: ``src.retrievers.dense`` is imported inside the factory
branch, so keyword-only processes never import the OpenAI client, read the
embedding cache, or touch the network.

Failure policy: if the embedding index cannot be built (missing key, API
outage) the factory logs a clear warning and returns the keyword retriever
instead — retrieval degrades, the pipeline never crashes.
"""

from __future__ import annotations

import logging
from functools import lru_cache

from src.config import (
    HYBRID_MIN_COSINE,
    MIN_COSINE,
    RERANKER_ENABLED,
    SEARCH_MODE,
)
from src.retrievers.base import Chunk, Retriever, load_chunks
from src.retrievers.keyword import BM25Retriever

logger = logging.getLogger(__name__)

_MODE_ALIASES = {
    "semantic_local": "semantic",
    "hybrid_local": "hybrid",
}
_KNOWN_MODES = (
    "keyword",
    "semantic",
    "semantic_local",
    "hybrid",
    "hybrid_local",
    "qdrant",
    "enterprise",
)


def get_retriever(mode: str | None = None) -> Retriever:
    """Return the cached retriever for ``mode``.

    Args:
        mode: ``"keyword"``, ``"semantic"``, or ``"hybrid"``. ``None`` (the
            default) keeps the original behaviour and uses the process-wide
            ``config.SEARCH_MODE`` — existing callers are unaffected. An
            explicit mode lets per-request callers (e.g. the Streamlit UI)
            switch strategies live without re-importing config.

    Returns:
        The retriever instance for ``mode``, built at most once per process.

    Raises:
        ValueError: If ``mode`` names an unknown implementation.
    """
    selected = mode if mode is not None else SEARCH_MODE
    if selected not in _KNOWN_MODES:
        raise ValueError(
            f"Unknown search mode {selected!r}; expected one of "
            f"{_KNOWN_MODES}. (Add new modes here — the tool and agents "
            "need no changes.)"
        )
    return _build_retriever(_MODE_ALIASES.get(selected, selected))


@lru_cache(maxsize=1)
def _shared_chunks() -> tuple[Chunk, ...]:
    """One chunk list per process, shared by every index."""
    return tuple(load_chunks())


@lru_cache(maxsize=1)
def _keyword_retriever() -> BM25Retriever:
    """One shared BM25 index: cheap to build and serving three roles —
    the keyword mode itself, the lexical side of hybrid, and the fallback
    when the embeddings API is unavailable."""
    return BM25Retriever(list(_shared_chunks()))


@lru_cache(maxsize=None)
def _build_retriever(mode: str) -> Retriever:
    """Build the retriever for one explicit mode (cached per mode).

    The ``lru_cache`` makes each mode a lazy singleton: the file read,
    chunking, tokenization, and index builds all happen exactly once per
    process and mode.
    """
    if mode == "enterprise":
        return _build_enterprise_retriever()

    keyword = _keyword_retriever()
    if mode == "keyword":
        return keyword

    if mode == "qdrant":
        from src.config import (
            DEFAULT_TENANT_ID,
            EMBEDDING_MODEL,
            QDRANT_API_KEY,
            QDRANT_COLLECTION,
            QDRANT_MIN_SCORE,
            QDRANT_TIMEOUT_SECONDS,
            QDRANT_URL,
        )
        from src.ingestion.qdrant_store import build_qdrant_client
        from src.retrievers.qdrant import QdrantRetriever

        client = None
        try:
            client = build_qdrant_client(
                url=QDRANT_URL,
                api_key=QDRANT_API_KEY,
                timeout_seconds=QDRANT_TIMEOUT_SECONDS,
            )
            return QdrantRetriever(
                client,
                collection_name=QDRANT_COLLECTION,
                tenant_id=DEFAULT_TENANT_ID,
                embedding_model=EMBEDDING_MODEL,
                min_score=QDRANT_MIN_SCORE,
                fallback=keyword,
            )
        except Exception:
            if client is not None:
                client.close()
            logger.warning("Qdrant mode unavailable; falling back to keyword mode.")
            return keyword

    from src.retrievers.dense import EmbeddingIndexError, OpenAIEmbeddingRetriever
    from src.retrievers.hybrid import HybridRetriever

    try:
        dense = OpenAIEmbeddingRetriever(
            list(_shared_chunks()),
            min_cosine=(
                MIN_COSINE if mode == "semantic" else HYBRID_MIN_COSINE
            ),
            # In hybrid, BM25 already runs alongside dense — a dense-side
            # fallback would just duplicate its evidence during fusion.
            fallback=keyword if mode == "semantic" else None,
        )
    except EmbeddingIndexError as exc:
        logger.warning("%s Falling back to keyword mode.", exc)
        return keyword

    if mode == "semantic":
        return dense
    hybrid = HybridRetriever(keyword, dense)
    if not RERANKER_ENABLED:
        return hybrid

    from src.retrievers.reranker import (
        RerankingRetriever,
        build_cascading_reranker,
    )

    return RerankingRetriever(hybrid, build_cascading_reranker())


def _build_enterprise_retriever() -> Retriever:
    """Build protected retrieval without loading the unfiltered local corpus."""
    from src.config import (
        EMBEDDING_MODEL,
        ENTERPRISE_DENSE_MIN_SCORE,
        ENTERPRISE_DENSE_CANDIDATE_K,
        ENTERPRISE_FUSION_CANDIDATE_K,
        ENTERPRISE_LEXICAL_CANDIDATE_K,
        ENTERPRISE_LEXICAL_MAX_CHUNKS,
        ENTERPRISE_LEXICAL_PAGE_SIZE,
        ENTERPRISE_RERANK_CANDIDATE_K,
        QDRANT_API_KEY,
        QDRANT_COLLECTION,
        QDRANT_TIMEOUT_SECONDS,
        QDRANT_URL,
        RERANKER_ENABLED,
        RERANKER_FALLBACK_MIN_SCORE,
        RERANKER_MIN_SCORE,
        RRF_K,
    )
    from src.ingestion.qdrant_store import build_qdrant_client
    from src.retrievers.enterprise import (
        EnterpriseHybridRetriever,
        UnavailableEnterpriseRetriever,
    )

    client = None
    try:
        client = build_qdrant_client(
            url=QDRANT_URL,
            api_key=QDRANT_API_KEY,
            timeout_seconds=QDRANT_TIMEOUT_SECONDS,
        )
        reranker = None
        if RERANKER_ENABLED:
            from src.retrievers.reranker import build_cascading_reranker

            reranker = build_cascading_reranker()
        return EnterpriseHybridRetriever(
            client,
            collection_name=QDRANT_COLLECTION,
            embedding_model=EMBEDDING_MODEL,
            min_dense_score=ENTERPRISE_DENSE_MIN_SCORE,
            lexical_candidate_k=ENTERPRISE_LEXICAL_CANDIDATE_K,
            dense_candidate_k=ENTERPRISE_DENSE_CANDIDATE_K,
            fusion_candidate_k=ENTERPRISE_FUSION_CANDIDATE_K,
            rerank_candidate_k=ENTERPRISE_RERANK_CANDIDATE_K,
            rrf_k=RRF_K,
            lexical_page_size=ENTERPRISE_LEXICAL_PAGE_SIZE,
            lexical_max_chunks=ENTERPRISE_LEXICAL_MAX_CHUNKS,
            reranker=reranker,
            min_reranker_score=RERANKER_MIN_SCORE,
            secondary_min_reranker_score=RERANKER_FALLBACK_MIN_SCORE,
        )
    except Exception:
        if client is not None:
            try:
                client.close()
            except Exception:
                pass
        logger.warning("Enterprise mode unavailable; protected retrieval failed closed.")
        return UnavailableEnterpriseRetriever()
