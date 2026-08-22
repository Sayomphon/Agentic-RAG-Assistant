"""Build rich, deterministic chunk records from parsed local sources."""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

from src.ingestion.ids import (
    content_hash,
    corpus_manifest_hash,
    deterministic_chunk_id,
    deterministic_document_id,
    qdrant_point_id,
    stable_chunk_index,
)
from src.ingestion.parser import parse_source
from src.ingestion.schemas import ChunkRecord, ParsedDocument
from src.ingestion.sources import discover_text_sources
from src.security.identity import normalize_identity_value, normalize_identity_values

_HAS_THAI = re.compile(r"[\u0e00-\u0e7f]")
_HAS_LATIN = re.compile(r"[A-Za-z]")


@dataclass(frozen=True)
class BuildResult:
    """Deterministic record build result before any external side effect."""

    records: tuple[ChunkRecord, ...]
    documents: tuple[ParsedDocument, ...]
    warnings: tuple[str, ...]
    corpus_hash: str
    ingestion_scope: str


def detect_language(text: str) -> str:
    """Return a small deterministic language label for Phase 1 metadata."""
    has_thai = bool(_HAS_THAI.search(text))
    has_latin = bool(_HAS_LATIN.search(text))
    if has_thai and has_latin:
        return "mixed"
    if has_thai:
        return "th"
    if has_latin:
        return "en"
    return "unknown"


def _normalized_groups(groups: tuple[str, ...]) -> tuple[str, ...]:
    return normalize_identity_values(groups, field="acl_groups", allow_empty=True)


def build_chunk_records(
    source: str | Path,
    *,
    tenant_id: str,
    classification: str = "internal",
    acl_groups: tuple[str, ...] = (),
    effective_from: str = "1970-01-01T00:00:00Z",
    effective_to: str | None = None,
    chunking_version: str = "section-v1",
    embedding_model: str = "text-embedding-3-small",
    embedding_version: str = "v1",
    project_root: Path | None = None,
    allow_empty_source: bool = False,
) -> BuildResult:
    """Create storage-ready records without calling Qdrant or OpenAI."""
    required = {
        "tenant_id": tenant_id,
        "classification": classification,
        "effective_from": effective_from,
        "chunking_version": chunking_version,
        "embedding_model": embedding_model,
        "embedding_version": embedding_version,
    }
    missing = [name for name, value in required.items() if not value.strip()]
    if missing:
        raise ValueError("Required ingestion settings are blank: " + ", ".join(missing))

    normalized_tenant = normalize_identity_value(tenant_id, field="tenant_id")
    normalized_classification = normalize_identity_value(
        classification,
        field="classification",
    )
    sources = discover_text_sources(
        source,
        project_root=project_root,
        allow_empty=allow_empty_source,
    )
    if not sources:
        requested = Path(source).expanduser().resolve(strict=True)
        root = (project_root or Path.cwd()).expanduser().resolve()
        try:
            scope = requested.relative_to(root).as_posix()
        except ValueError:
            scope = requested.as_uri()
        return BuildResult((), (), (), corpus_manifest_hash(()), scope)

    documents = tuple(parse_source(item) for item in sources)
    groups = _normalized_groups(acl_groups)
    records: list[ChunkRecord] = []
    warnings: list[str] = []
    for document in documents:
        document_id = deterministic_document_id(
            normalized_tenant,
            document.source.source_system,
            document.source.source_uri,
        )
        warnings.extend(
            f"{document.source.source_file}:{warning}"
            for warning in document.warnings
        )
        for section in document.sections:
            chunk_id = deterministic_chunk_id(
                document_id,
                section.section_path,
                section.path_occurrence,
            )
            records.append(
                ChunkRecord(
                    point_id=qdrant_point_id(chunk_id),
                    chunk_id=chunk_id,
                    document_id=document_id,
                    document_version=document.document_version,
                    tenant_id=normalized_tenant,
                    source_system=document.source.source_system,
                    source_uri=document.source.source_uri,
                    source_file=document.source.source_file,
                    ingestion_scope=document.source.ingestion_scope,
                    title=section.title,
                    section_path=section.section_path,
                    chunk_index=len(records),
                    stable_index=stable_chunk_index(chunk_id),
                    content=section.body,
                    language=detect_language(f"{section.title}\n{section.body}"),
                    classification=normalized_classification,
                    acl_groups=groups,
                    effective_from=effective_from.strip(),
                    effective_to=effective_to.strip() if effective_to else None,
                    content_hash=content_hash(section.title, section.body),
                    chunking_version=chunking_version.strip(),
                    embedding_model=embedding_model.strip(),
                    embedding_version=embedding_version.strip(),
                )
            )

    built = tuple(records)
    return BuildResult(
        records=built,
        documents=documents,
        warnings=tuple(warnings),
        corpus_hash=corpus_manifest_hash(built),
        ingestion_scope=sources[0].ingestion_scope,
    )
