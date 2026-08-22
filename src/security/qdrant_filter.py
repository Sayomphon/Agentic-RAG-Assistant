"""Qdrant filter construction for the Phase 2 authorization policy."""

from __future__ import annotations

from datetime import datetime, timezone

from qdrant_client import models

from src.security.identity import IdentityContext


def build_authorization_filter(
    identity: IdentityContext,
    *,
    as_of: datetime,
) -> models.Filter:
    """Build a pre-retrieval filter exclusively from validated trusted state."""
    if not isinstance(identity, IdentityContext):
        raise ValueError("identity must be a validated IdentityContext.")
    if not isinstance(as_of, datetime) or as_of.tzinfo is None:
        raise ValueError("as_of must be a timezone-aware datetime.")
    if as_of.utcoffset() is None:
        raise ValueError("as_of must be a timezone-aware datetime.")
    request_time = as_of.astimezone(timezone.utc)

    acl_visibility: list[models.Condition] = [
        models.IsEmptyCondition(
            is_empty=models.PayloadField(key="acl_groups")
        )
    ]
    if identity.acl_groups:
        acl_visibility.append(
            models.FieldCondition(
                key="acl_groups",
                match=models.MatchAny(any=list(identity.acl_groups)),
            )
        )

    return models.Filter(
        must=[
            models.FieldCondition(
                key="tenant_id",
                match=models.MatchValue(value=identity.tenant_id),
            ),
            models.FieldCondition(
                key="is_deleted",
                match=models.MatchValue(value=False),
            ),
            models.FieldCondition(
                key="classification",
                match=models.MatchAny(any=list(identity.allowed_classifications)),
            ),
            # IsEmpty also matches a missing field. Requiring a values-count
            # condition distinguishes a deliberately public [] from malformed
            # legacy payloads that omitted ACL metadata.
            models.FieldCondition(
                key="acl_groups",
                values_count=models.ValuesCount(gte=0),
            ),
            models.Filter(should=acl_visibility),
            models.FieldCondition(
                key="effective_from",
                range=models.DatetimeRange(lte=request_time),
            ),
            models.Filter(
                should=[
                    models.FieldCondition(
                        key="effective_to",
                        range=models.DatetimeRange(gt=request_time),
                    ),
                    models.IsNullCondition(
                        is_null=models.PayloadField(key="effective_to")
                    ),
                ]
            ),
        ]
    )
