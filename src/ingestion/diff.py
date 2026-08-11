"""Pure incremental comparison between desired records and Qdrant state."""

from __future__ import annotations

from collections.abc import Iterable

from src.ingestion.schemas import ChunkRecord, ExistingChunk, IncrementalDiff

_VECTOR_IDENTITY_FIELDS = (
    "content_hash",
    "chunking_version",
    "embedding_model",
    "embedding_version",
)

_METADATA_FIELDS = (
    "document_id",
    "document_version",
    "tenant_id",
    "source_system",
    "source_uri",
    "source_file",
    "ingestion_scope",
    "title",
    "section_path",
    "chunk_index",
    "stable_index",
    "language",
    "classification",
    "acl_groups",
    "effective_from",
    "effective_to",
)


def _record_metadata(record: ChunkRecord) -> dict[str, object]:
    payload = record.payload(ingested_at="ignored")
    return {field: payload[field] for field in _METADATA_FIELDS}


def compute_incremental_diff(
    desired: Iterable[ChunkRecord],
    existing: Iterable[ExistingChunk],
) -> IncrementalDiff:
    """Classify records deterministically without mutating either backend."""
    desired_by_id: dict[str, ChunkRecord] = {}
    for record in desired:
        if record.chunk_id in desired_by_id:
            raise ValueError(f"Duplicate desired chunk ID: {record.chunk_id}")
        desired_by_id[record.chunk_id] = record

    existing_by_id: dict[str, ExistingChunk] = {}
    for record in existing:
        if record.chunk_id in existing_by_id:
            raise ValueError(f"Duplicate existing chunk ID: {record.chunk_id}")
        existing_by_id[record.chunk_id] = record

    new: list[ChunkRecord] = []
    changed: list[ChunkRecord] = []
    unchanged: list[ChunkRecord] = []
    metadata_refresh: list[ChunkRecord] = []

    for chunk_id in sorted(desired_by_id):
        record = desired_by_id[chunk_id]
        current = existing_by_id.get(chunk_id)
        if current is None:
            new.append(record)
            continue
        if current.is_deleted or any(
            getattr(current, field) != getattr(record, field)
            for field in _VECTOR_IDENTITY_FIELDS
        ):
            changed.append(record)
            continue
        unchanged.append(record)
        if any(
            current.payload.get(field) != value
            for field, value in _record_metadata(record).items()
        ):
            metadata_refresh.append(record)

    deleted = [
        record
        for chunk_id, record in sorted(existing_by_id.items())
        if chunk_id not in desired_by_id and not record.is_deleted
    ]
    return IncrementalDiff(
        new=tuple(new),
        changed=tuple(changed),
        unchanged=tuple(unchanged),
        deleted=tuple(deleted),
        metadata_refresh=tuple(metadata_refresh),
    )
