"""Stable identifiers and hashes for idempotent vector ingestion."""

from __future__ import annotations

import hashlib
import json
import uuid
from collections.abc import Iterable

from src.ingestion.parser import normalize_text
from src.ingestion.schemas import ChunkRecord

_POINT_NAMESPACE = uuid.UUID("959cffd4-dc19-5ab7-bad9-799794a50b80")


def _digest(parts: Iterable[object]) -> str:
    canonical = json.dumps(
        list(parts),
        ensure_ascii=False,
        separators=(",", ":"),
    ).encode("utf-8")
    return hashlib.sha256(canonical).hexdigest()


def deterministic_document_id(
    tenant_id: str,
    source_system: str,
    canonical_source_uri: str,
) -> str:
    """Create a stable document ID scoped by tenant and source identity."""
    return f"doc_{_digest((tenant_id, source_system, canonical_source_uri))}"


def deterministic_chunk_id(
    document_id: str,
    section_path: tuple[str, ...],
    logical_chunk_position: int,
) -> str:
    """Create a stable logical chunk ID independent of corpus ordering."""
    if logical_chunk_position < 0:
        raise ValueError("logical_chunk_position must be non-negative.")
    return f"chk_{_digest((document_id, section_path, logical_chunk_position))}"


def content_hash(title: str, body: str) -> str:
    """Hash the normalized content exactly as it will be embedded."""
    normalized = f"[{title.strip()}]\n{normalize_text(body)}"
    return f"sha256:{hashlib.sha256(normalized.encode('utf-8')).hexdigest()}"


def qdrant_point_id(chunk_id: str) -> str:
    """Map the full SHA-256 chunk identity to a deterministic Qdrant UUID."""
    return str(uuid.uuid5(_POINT_NAMESPACE, chunk_id))


def stable_chunk_index(chunk_id: str) -> int:
    """Return a deterministic non-negative 63-bit adapter index."""
    digest = hashlib.sha256(chunk_id.encode("utf-8")).digest()
    return int.from_bytes(digest[:8], "big") & ((1 << 63) - 1)


def corpus_manifest_hash(records: Iterable[ChunkRecord]) -> str:
    """Fingerprint an unordered record collection deterministically."""
    identities = sorted(
        (
            record.tenant_id,
            record.source_uri,
            record.chunk_id,
            record.content_hash,
            record.chunking_version,
            record.embedding_model,
            record.embedding_version,
        )
        for record in records
    )
    return f"sha256:{_digest(identities)}"
