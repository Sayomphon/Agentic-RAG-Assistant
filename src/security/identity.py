"""Immutable request identity accepted by the protected retrieval boundary."""

from __future__ import annotations

import unicodedata
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime, timezone

_MAX_IDENTITY_VALUE_LENGTH = 128
_ALLOWED_IDENTITY_PUNCTUATION = frozenset("_.@:/+- ")


def normalize_identity_value(value: str, *, field: str) -> str:
    """Normalize one non-secret claim value or raise a content-free error."""
    if not isinstance(value, str):
        raise ValueError(f"{field} must be a string.")
    if any(unicodedata.category(character).startswith("C") for character in value):
        raise ValueError(f"{field} contains unsupported characters.")
    normalized = " ".join(unicodedata.normalize("NFKC", value).split()).casefold()
    if not normalized:
        raise ValueError(f"{field} must not be blank.")
    if len(normalized) > _MAX_IDENTITY_VALUE_LENGTH:
        raise ValueError(f"{field} exceeds the maximum supported length.")
    if any(
        not (
            unicodedata.category(character)[0] in {"L", "M", "N"}
            or character in _ALLOWED_IDENTITY_PUNCTUATION
        )
        for character in normalized
    ):
        raise ValueError(f"{field} contains unsupported characters.")
    return normalized


def normalize_identity_values(
    values: Iterable[str],
    *,
    field: str,
    allow_empty: bool,
) -> tuple[str, ...]:
    """Normalize, deduplicate, and sort a claim collection."""
    if isinstance(values, (str, bytes)):
        raise ValueError(f"{field} must be a collection of strings.")
    try:
        normalized = tuple(
            sorted(
                {
                    normalize_identity_value(value, field=field)
                    for value in values
                }
            )
        )
    except TypeError as exc:
        raise ValueError(f"{field} must be a collection of strings.") from exc
    if not allow_empty and not normalized:
        raise ValueError(f"{field} must not be empty.")
    return normalized


@dataclass(frozen=True)
class IdentityContext:
    """Validated identity produced by a trusted application/authentication layer.

    Phase 2 callers may create this object from a test fixture or trusted
    application configuration. Phase 5 OIDC/JWT claims are cryptographically
    validated and mapped through server-owned allowlists before construction.
    """

    user_id: str
    tenant_id: str
    acl_groups: tuple[str, ...]
    allowed_classifications: tuple[str, ...]
    roles: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        object.__setattr__(
            self,
            "user_id",
            normalize_identity_value(self.user_id, field="user_id"),
        )
        object.__setattr__(
            self,
            "tenant_id",
            normalize_identity_value(self.tenant_id, field="tenant_id"),
        )
        object.__setattr__(
            self,
            "acl_groups",
            normalize_identity_values(
                self.acl_groups,
                field="acl_groups",
                allow_empty=True,
            ),
        )
        object.__setattr__(
            self,
            "allowed_classifications",
            normalize_identity_values(
                self.allowed_classifications,
                field="allowed_classifications",
                allow_empty=False,
            ),
        )
        object.__setattr__(
            self,
            "roles",
            normalize_identity_values(
                self.roles,
                field="roles",
                allow_empty=True,
            ),
        )

    @classmethod
    def from_claims(
        cls,
        *,
        user_id: str,
        tenant_id: str,
        acl_groups: Iterable[str] = (),
        allowed_classifications: Iterable[str],
        roles: Iterable[str] = (),
    ) -> IdentityContext:
        """Build from iterable application claims without retaining mutability."""
        return cls(
            user_id=user_id,
            tenant_id=tenant_id,
            acl_groups=tuple(acl_groups),
            allowed_classifications=tuple(allowed_classifications),
            roles=tuple(roles),
        )


@dataclass(frozen=True)
class RetrievalRequest:
    """One validated protected-retrieval request."""

    query: str
    top_k: int
    identity: IdentityContext
    as_of: datetime

    def __post_init__(self) -> None:
        if not isinstance(self.query, str):
            raise ValueError("query must be a string.")
        if isinstance(self.top_k, bool) or not isinstance(self.top_k, int):
            raise ValueError("top_k must be an integer.")
        if self.top_k <= 0:
            raise ValueError("top_k must be greater than zero.")
        if not isinstance(self.identity, IdentityContext):
            raise ValueError("identity must be a validated IdentityContext.")
        if not isinstance(self.as_of, datetime) or self.as_of.tzinfo is None:
            raise ValueError("as_of must be a timezone-aware datetime.")
        if self.as_of.utcoffset() is None:
            raise ValueError("as_of must be a timezone-aware datetime.")
        object.__setattr__(self, "as_of", self.as_of.astimezone(timezone.utc))


def configured_poc_identity() -> IdentityContext | None:
    """Build the Phase 2 lab identity from trusted process configuration."""
    from src.config import (
        ENTERPRISE_POC_ACL_GROUPS,
        ENTERPRISE_POC_ALLOWED_CLASSIFICATIONS,
        ENTERPRISE_POC_TENANT_ID,
        ENTERPRISE_POC_USER_ID,
    )

    if ENTERPRISE_POC_USER_ID is None:
        return None
    return IdentityContext.from_claims(
        user_id=ENTERPRISE_POC_USER_ID,
        tenant_id=ENTERPRISE_POC_TENANT_ID,
        acl_groups=ENTERPRISE_POC_ACL_GROUPS,
        allowed_classifications=ENTERPRISE_POC_ALLOWED_CLASSIFICATIONS,
    )
