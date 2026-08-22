"""Strict, authorization-aware conversion of Qdrant payloads into hits."""

from __future__ import annotations

import math
from collections.abc import Mapping
from datetime import datetime
from typing import Any

from src.retrievers.base import Chunk, EnterpriseScoredChunk, RetrievalMetadata
from src.security.identity import IdentityContext
from src.security.policy import authorization_filter_summary, is_payload_authorized


class EnterprisePayloadError(RuntimeError):
    """Raised when a protected result is unauthorized, incomplete, or corrupt."""


def authorized_payload_to_hit(
    payload: Mapping[str, Any] | None,
    *,
    score: float,
    source: str,
    identity: IdentityContext,
    as_of: datetime,
    config_version: str,
) -> EnterpriseScoredChunk:
    """Validate authorization before reading content into a retrieval hit."""
    if not isinstance(payload, Mapping) or not is_payload_authorized(
        payload,
        identity,
        as_of=as_of,
    ):
        raise EnterprisePayloadError("Protected result payload is not authorized.")
    if not math.isfinite(score):
        raise EnterprisePayloadError("Protected result score is invalid.")

    required_strings = (
        "chunk_id",
        "document_id",
        "document_version",
        "source_uri",
        "source_file",
        "title",
        "content",
    )
    values: dict[str, str] = {}
    for field in required_strings:
        value = payload.get(field)
        if not isinstance(value, str) or not value.strip():
            raise EnterprisePayloadError("Protected result payload is incomplete.")
        values[field] = value.strip()
    stable_index = payload.get("stable_index")
    if (
        isinstance(stable_index, bool)
        or not isinstance(stable_index, int)
        or stable_index < 0
    ):
        raise EnterprisePayloadError("Protected result payload types are invalid.")
    if not source.strip() or not config_version.strip():
        raise EnterprisePayloadError("Protected result provenance is invalid.")

    return EnterpriseScoredChunk(
        chunk=Chunk(
            title=values["title"],
            text=values["content"],
            index=stable_index,
            source_file=values["source_file"],
        ),
        score=float(score),
        source=source,
        metadata=RetrievalMetadata(
            chunk_id=values["chunk_id"],
            document_id=values["document_id"],
            document_version=values["document_version"],
            source_uri=values["source_uri"],
            retrieval_sources=(source,),
            applied_filter=authorization_filter_summary(identity),
            config_version=config_version,
        ),
    )
