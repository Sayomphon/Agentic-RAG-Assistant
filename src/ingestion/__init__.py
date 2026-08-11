"""Deterministic, incremental knowledge ingestion for Enterprise Phase 1."""

from src.ingestion.ids import (
    content_hash,
    corpus_manifest_hash,
    deterministic_chunk_id,
    deterministic_document_id,
    qdrant_point_id,
)
from src.ingestion.records import BuildResult, build_chunk_records
from src.ingestion.schemas import ChunkRecord, ParsedDocument, ParsedSection, SourceRecord
from src.ingestion.sources import discover_text_sources

__all__ = [
    "BuildResult",
    "ChunkRecord",
    "ParsedDocument",
    "ParsedSection",
    "SourceRecord",
    "build_chunk_records",
    "content_hash",
    "corpus_manifest_hash",
    "deterministic_chunk_id",
    "deterministic_document_id",
    "discover_text_sources",
    "qdrant_point_id",
]
