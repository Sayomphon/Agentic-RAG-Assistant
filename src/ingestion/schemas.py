"""Typed records shared by source discovery, parsing, and vector ingestion."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any


@dataclass(frozen=True)
class SourceRecord:
    """One canonical local knowledge source discovered for an ingestion run."""

    path: Path
    source_uri: str
    source_file: str
    source_system: str
    ingestion_scope: str


@dataclass(frozen=True)
class ParsedSection:
    """One normalized section from a source document."""

    title: str
    body: str
    source_file: str
    source_uri: str
    section_path: tuple[str, ...]
    logical_order: int
    path_occurrence: int


@dataclass(frozen=True)
class ParsedDocument:
    """A parsed source plus content identity and non-sensitive warnings."""

    source: SourceRecord
    content_hash: str
    document_version: str
    sections: tuple[ParsedSection, ...]
    warnings: tuple[str, ...] = ()


@dataclass(frozen=True)
class ChunkRecord:
    """Rich, storage-ready chunk metadata before its vector is attached."""

    point_id: str
    chunk_id: str
    document_id: str
    document_version: str
    tenant_id: str
    source_system: str
    source_uri: str
    source_file: str
    ingestion_scope: str
    title: str
    section_path: tuple[str, ...]
    chunk_index: int
    stable_index: int
    content: str
    language: str
    classification: str
    acl_groups: tuple[str, ...]
    effective_from: str
    effective_to: str | None
    content_hash: str
    chunking_version: str
    embedding_model: str
    embedding_version: str

    def __post_init__(self) -> None:
        required = {
            "point_id": self.point_id,
            "chunk_id": self.chunk_id,
            "document_id": self.document_id,
            "document_version": self.document_version,
            "tenant_id": self.tenant_id,
            "source_system": self.source_system,
            "source_uri": self.source_uri,
            "source_file": self.source_file,
            "ingestion_scope": self.ingestion_scope,
            "title": self.title,
            "content": self.content,
            "language": self.language,
            "classification": self.classification,
            "effective_from": self.effective_from,
            "content_hash": self.content_hash,
            "chunking_version": self.chunking_version,
            "embedding_model": self.embedding_model,
            "embedding_version": self.embedding_version,
        }
        missing = [name for name, value in required.items() if not value.strip()]
        if missing:
            raise ValueError(
                "ChunkRecord requires non-empty values for: " + ", ".join(missing)
            )
        if self.chunk_index < 0 or self.stable_index < 0:
            raise ValueError("Chunk indexes must be non-negative.")
        if not self.section_path or any(not part.strip() for part in self.section_path):
            raise ValueError("section_path must contain non-empty values.")

    def embedding_text(self) -> str:
        """Return the exact content sent to the embedding provider."""
        return f"[{self.title}]\n{self.content}"

    def payload(
        self,
        *,
        ingested_at: str,
        is_deleted: bool = False,
        deleted_at: str | None = None,
    ) -> dict[str, Any]:
        """Build a validated Qdrant payload without ranking metadata."""
        return {
            "chunk_id": self.chunk_id,
            "tenant_id": self.tenant_id,
            "document_id": self.document_id,
            "document_version": self.document_version,
            "source_system": self.source_system,
            "source_uri": self.source_uri,
            "source_file": self.source_file,
            "ingestion_scope": self.ingestion_scope,
            "title": self.title,
            "section_path": list(self.section_path),
            "chunk_index": self.chunk_index,
            "stable_index": self.stable_index,
            "content": self.content,
            "language": self.language,
            "classification": self.classification,
            "acl_groups": list(self.acl_groups),
            "effective_from": self.effective_from,
            "effective_to": self.effective_to,
            "content_hash": self.content_hash,
            "chunking_version": self.chunking_version,
            "embedding_model": self.embedding_model,
            "embedding_version": self.embedding_version,
            "is_deleted": is_deleted,
            "ingested_at": ingested_at,
            "deleted_at": deleted_at,
        }


@dataclass(frozen=True)
class ExistingChunk:
    """Minimal current Qdrant state required for an incremental comparison."""

    point_id: str
    chunk_id: str
    content_hash: str
    chunking_version: str
    embedding_model: str
    embedding_version: str
    is_deleted: bool
    payload: dict[str, Any]


@dataclass(frozen=True)
class IncrementalDiff:
    """Deterministic new/changed/unchanged/deleted classification."""

    new: tuple[ChunkRecord, ...]
    changed: tuple[ChunkRecord, ...]
    unchanged: tuple[ChunkRecord, ...]
    deleted: tuple[ExistingChunk, ...]
    metadata_refresh: tuple[ChunkRecord, ...] = ()

    @property
    def requires_embedding(self) -> tuple[ChunkRecord, ...]:
        return self.new + self.changed

    def counts(self) -> dict[str, int]:
        return {
            "new": len(self.new),
            "changed": len(self.changed),
            "unchanged": len(self.unchanged),
            "deleted": len(self.deleted),
        }
