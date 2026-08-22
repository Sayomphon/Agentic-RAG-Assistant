"""Pure authorization policy shared by tests and protected retrieval."""

from __future__ import annotations

from collections.abc import Mapping
from datetime import datetime, timezone
from typing import Any

from src.security.identity import (
    IdentityContext,
    normalize_identity_value,
    normalize_identity_values,
)

AUTHORIZATION_POLICY_VERSION = "enterprise-acl-v1"


def _payload_timestamp(value: object) -> datetime:
    if not isinstance(value, str) or not value.strip():
        raise ValueError("Authorization timestamp is missing or invalid.")
    normalized = value.strip()
    if normalized.endswith("Z"):
        normalized = normalized[:-1] + "+00:00"
    parsed = datetime.fromisoformat(normalized)
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise ValueError("Authorization timestamp must include a timezone.")
    return parsed.astimezone(timezone.utc)


def is_payload_authorized(
    payload: Mapping[str, Any],
    identity: IdentityContext,
    *,
    as_of: datetime,
) -> bool:
    """Return whether one strict Qdrant-style payload is visible to identity.

    Invalid or incomplete payload metadata is denied. The function deliberately
    returns only a boolean so malformed values cannot leak through exception or
    response details at the authorization boundary.
    """
    try:
        if not isinstance(identity, IdentityContext):
            return False
        if as_of.tzinfo is None or as_of.utcoffset() is None:
            return False
        request_time = as_of.astimezone(timezone.utc)
        tenant = normalize_identity_value(payload["tenant_id"], field="tenant_id")
        classification = normalize_identity_value(
            payload["classification"],
            field="classification",
        )
        groups = normalize_identity_values(
            payload["acl_groups"],
            field="acl_groups",
            allow_empty=True,
        )
        if payload["is_deleted"] is not False:
            return False
        if tenant != identity.tenant_id:
            return False
        if classification not in identity.allowed_classifications:
            return False
        if groups and not set(groups).intersection(identity.acl_groups):
            return False
        effective_from = _payload_timestamp(payload["effective_from"])
        if effective_from > request_time:
            return False
        effective_to_value = payload.get("effective_to")
        if effective_to_value is not None:
            effective_to = _payload_timestamp(effective_to_value)
            if effective_to <= request_time:
                return False
        return True
    except (KeyError, TypeError, ValueError):
        return False


def authorization_filter_summary(identity: IdentityContext) -> str:
    """Return aggregate-only filter metadata safe for UI/debug telemetry."""
    if not isinstance(identity, IdentityContext):
        raise ValueError("identity must be a validated IdentityContext.")
    return (
        f"policy={AUTHORIZATION_POLICY_VERSION};tenant=present;active=true;"
        f"effective=true;groups={len(identity.acl_groups)};"
        f"classifications={len(identity.allowed_classifications)}"
    )
