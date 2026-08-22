"""Trusted identity and authorization primitives for protected retrieval."""

from src.security.identity import (
    IdentityContext,
    RetrievalRequest,
    configured_poc_identity,
)
from src.security.oidc import (
    Authenticator,
    OidcAuthenticationError,
    OidcAuthenticator,
    OidcClaimMapper,
    OidcProviderUnavailable,
    OidcSettings,
    PyJwtTokenVerifier,
)
from src.security.policy import (
    AUTHORIZATION_POLICY_VERSION,
    authorization_filter_summary,
    is_payload_authorized,
)

__all__ = [
    "AUTHORIZATION_POLICY_VERSION",
    "Authenticator",
    "IdentityContext",
    "OidcAuthenticationError",
    "OidcAuthenticator",
    "OidcClaimMapper",
    "OidcProviderUnavailable",
    "OidcSettings",
    "PyJwtTokenVerifier",
    "RetrievalRequest",
    "authorization_filter_summary",
    "configured_poc_identity",
    "is_payload_authorized",
]
