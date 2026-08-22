"""OIDC Bearer-token verification and trusted enterprise claim mapping."""

from __future__ import annotations

import hashlib
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import Protocol
from urllib.parse import urlsplit

from src.security.identity import (
    IdentityContext,
    normalize_identity_value,
    normalize_identity_values,
)

_SUPPORTED_ALGORITHMS = frozenset({"RS256", "ES256"})


class OidcAuthenticationError(RuntimeError):
    """Content-free invalid-token or invalid-claim failure."""


class OidcProviderUnavailable(RuntimeError):
    """Content-free JWKS connectivity or availability failure."""


class TokenVerifier(Protocol):
    """Injectable cryptographic access-token verification boundary."""

    def verify(self, token: str) -> Mapping[str, object]:
        """Return verified claims or raise a content-free OIDC error."""
        ...


class Authenticator(Protocol):
    """Request-token authentication boundary used by API adapters."""

    def authenticate(self, token: str) -> IdentityContext:
        """Return a trusted identity or raise a content-free OIDC error."""
        ...


@dataclass(frozen=True)
class OidcSettings:
    """Validated OIDC and server-owned authorization mapping settings."""

    issuer: str
    audience: str
    jwks_url: str
    algorithms: tuple[str, ...]
    user_claim: str
    tenant_claim: str
    groups_claim: str
    roles_claim: str
    tenant_mappings: tuple[tuple[str, str], ...]
    group_mappings: tuple[tuple[str, str], ...]
    role_mappings: tuple[tuple[str, str], ...]
    allowed_classifications: tuple[str, ...]
    authorized_parties: tuple[str, ...] = ()
    clock_skew_seconds: int = 60
    max_token_age_seconds: int = 3_600
    max_token_chars: int = 16_384
    jwks_timeout_seconds: float = 5.0
    jwks_cache_seconds: int = 300

    def __post_init__(self) -> None:
        """Reject ambiguous or unsafe authentication configuration."""
        issuer = urlsplit(self.issuer)
        jwks = urlsplit(self.jwks_url)
        if (
            issuer.scheme != "https"
            or not issuer.netloc
            or issuer.username
            or issuer.password
            or issuer.query
            or issuer.fragment
        ):
            raise ValueError("OIDC issuer must be an HTTPS URL without query or fragment.")
        if (
            jwks.scheme != "https"
            or not jwks.netloc
            or jwks.username
            or jwks.password
            or jwks.fragment
        ):
            raise ValueError("OIDC JWKS URL must use HTTPS and have no fragment.")
        if not self.audience.strip():
            raise ValueError("OIDC audience must not be blank.")
        if not self.algorithms or not set(self.algorithms) <= _SUPPORTED_ALGORITHMS:
            raise ValueError("OIDC algorithms must be an allowlist of RS256 and/or ES256.")
        if len(set(self.algorithms)) != len(self.algorithms):
            raise ValueError("OIDC algorithms must not contain duplicates.")
        claim_names = (
            self.user_claim,
            self.tenant_claim,
            self.groups_claim,
            self.roles_claim,
        )
        if any(not value.strip() or len(value) > 256 for value in claim_names):
            raise ValueError("OIDC claim names must be non-blank and bounded.")
        if not self.tenant_mappings:
            raise ValueError("OIDC tenant mappings must not be empty.")
        if not self.allowed_classifications:
            raise ValueError("OIDC allowed classifications must not be empty.")
        if min(
            self.max_token_age_seconds,
            self.max_token_chars,
            self.jwks_timeout_seconds,
            self.jwks_cache_seconds,
        ) <= 0 or self.clock_skew_seconds < 0:
            raise ValueError("OIDC time, size, and cache limits are invalid.")
        for label, entries in (
            ("tenant_mappings", self.tenant_mappings),
            ("group_mappings", self.group_mappings),
            ("role_mappings", self.role_mappings),
        ):
            sources = [source for source, _target in entries]
            if any(not source or not target for source, target in entries):
                raise ValueError(f"OIDC {label} contains a blank mapping value.")
            if len(sources) != len(set(sources)):
                raise ValueError(f"OIDC {label} contains duplicate sources.")

    @classmethod
    def from_config(cls) -> OidcSettings:
        """Build OIDC settings from the central fail-fast configuration."""
        from src.config import (
            OIDC_ALGORITHMS,
            OIDC_ALLOWED_CLASSIFICATIONS,
            OIDC_AUDIENCE,
            OIDC_AUTHORIZED_PARTIES,
            OIDC_CLOCK_SKEW_SECONDS,
            OIDC_GROUP_MAPPINGS,
            OIDC_GROUPS_CLAIM,
            OIDC_ISSUER,
            OIDC_JWKS_CACHE_SECONDS,
            OIDC_JWKS_TIMEOUT_SECONDS,
            OIDC_JWKS_URL,
            OIDC_MAX_TOKEN_AGE_SECONDS,
            OIDC_MAX_TOKEN_CHARS,
            OIDC_ROLE_MAPPINGS,
            OIDC_ROLES_CLAIM,
            OIDC_TENANT_CLAIM,
            OIDC_TENANT_MAPPINGS,
            OIDC_USER_CLAIM,
        )

        return cls(
            issuer=OIDC_ISSUER,
            audience=OIDC_AUDIENCE,
            jwks_url=OIDC_JWKS_URL,
            algorithms=OIDC_ALGORITHMS,
            user_claim=OIDC_USER_CLAIM,
            tenant_claim=OIDC_TENANT_CLAIM,
            groups_claim=OIDC_GROUPS_CLAIM,
            roles_claim=OIDC_ROLES_CLAIM,
            tenant_mappings=OIDC_TENANT_MAPPINGS,
            group_mappings=OIDC_GROUP_MAPPINGS,
            role_mappings=OIDC_ROLE_MAPPINGS,
            allowed_classifications=OIDC_ALLOWED_CLASSIFICATIONS,
            authorized_parties=OIDC_AUTHORIZED_PARTIES,
            clock_skew_seconds=OIDC_CLOCK_SKEW_SECONDS,
            max_token_age_seconds=OIDC_MAX_TOKEN_AGE_SECONDS,
            max_token_chars=OIDC_MAX_TOKEN_CHARS,
            jwks_timeout_seconds=OIDC_JWKS_TIMEOUT_SECONDS,
            jwks_cache_seconds=OIDC_JWKS_CACHE_SECONDS,
        )


class PyJwtTokenVerifier:
    """Verify signed OIDC tokens with a bounded cached JWKS client."""

    def __init__(
        self,
        settings: OidcSettings,
        *,
        signing_key_resolver: Callable[[str], object] | None = None,
        clock: Callable[[], float] = time.time,
    ) -> None:
        """Initialize a verifier without fetching JWKS until the first token."""
        self._settings = settings
        self._clock = clock
        if signing_key_resolver is None:
            try:
                import jwt
            except ImportError as exc:
                raise RuntimeError(
                    "PyJWT with cryptography support is required for OIDC mode."
                ) from exc
            client = jwt.PyJWKClient(
                settings.jwks_url,
                cache_keys=True,
                cache_jwk_set=True,
                lifespan=settings.jwks_cache_seconds,
                timeout=settings.jwks_timeout_seconds,
            )
            self._signing_key_resolver = (
                lambda token: client.get_signing_key_from_jwt(token).key
            )
        else:
            self._signing_key_resolver = signing_key_resolver

    def verify(self, token: str) -> Mapping[str, object]:
        """Verify signature and required claims without reflecting token content."""
        if (
            not isinstance(token, str)
            or not token
            or len(token) > self._settings.max_token_chars
        ):
            raise OidcAuthenticationError("OIDC token is invalid.")
        try:
            import jwt

            header = jwt.get_unverified_header(token)
            algorithm = header.get("alg")
            if algorithm not in self._settings.algorithms or not header.get("kid"):
                raise OidcAuthenticationError("OIDC token header is invalid.")
            key = self._signing_key_resolver(token)
            claims = jwt.decode(
                token,
                key,
                algorithms=list(self._settings.algorithms),
                audience=self._settings.audience,
                issuer=self._settings.issuer,
                leeway=self._settings.clock_skew_seconds,
                options={
                    "require": ["exp", "iat", "iss", "sub", "aud"],
                    "verify_signature": True,
                    "verify_exp": True,
                    "verify_iat": True,
                    "verify_iss": True,
                    "verify_aud": True,
                },
            )
        except OidcAuthenticationError:
            raise
        except Exception as exc:
            try:
                import jwt

                jwt_errors = (jwt.PyJWTError,)
                jwks_connection_errors = (jwt.PyJWKClientConnectionError,)
            except ImportError:
                jwt_errors = ()
                jwks_connection_errors = ()
            if isinstance(exc, jwks_connection_errors) or isinstance(exc, OSError):
                raise OidcProviderUnavailable(
                    "OIDC signing keys are unavailable."
                ) from exc
            if isinstance(exc, jwt_errors):
                raise OidcAuthenticationError("OIDC token is invalid.") from exc
            raise OidcProviderUnavailable("OIDC verification is unavailable.") from exc
        issued_at = claims.get("iat")
        if isinstance(issued_at, bool) or not isinstance(issued_at, (int, float)):
            raise OidcAuthenticationError("OIDC issued-at claim is invalid.")
        age = self._clock() - float(issued_at)
        if age > self._settings.max_token_age_seconds + self._settings.clock_skew_seconds:
            raise OidcAuthenticationError("OIDC token is too old.")
        self._validate_authorized_party(claims)
        return claims

    def _validate_authorized_party(self, claims: Mapping[str, object]) -> None:
        """Bind multi-audience or explicit authorized-party tokens to this API."""
        audience = claims.get("aud")
        requires_party = isinstance(audience, Sequence) and not isinstance(
            audience,
            (str, bytes),
        ) and len(audience) > 1
        party = claims.get("azp")
        if requires_party and not isinstance(party, str):
            raise OidcAuthenticationError("OIDC authorized party is required.")
        if party is not None and (
            not isinstance(party, str)
            or party not in (
                self._settings.authorized_parties or (self._settings.audience,)
            )
        ):
            raise OidcAuthenticationError("OIDC authorized party is invalid.")


class OidcClaimMapper:
    """Map verified external claims into the immutable internal identity."""

    def __init__(self, settings: OidcSettings) -> None:
        """Normalize server-owned mappings once at startup."""
        self._settings = settings
        self._tenant_mapping = self._normalized_mapping(
            settings.tenant_mappings,
            field="tenant_mappings",
        )
        self._group_mapping = self._normalized_mapping(
            settings.group_mappings,
            field="group_mappings",
        )
        self._role_mapping = self._normalized_mapping(
            settings.role_mappings,
            field="role_mappings",
        )

    @staticmethod
    def _normalized_mapping(
        entries: tuple[tuple[str, str], ...],
        *,
        field: str,
    ) -> dict[str, str]:
        """Return a collision-free normalized external-to-internal mapping."""
        mapped: dict[str, str] = {}
        for source, target in entries:
            normalized_source = normalize_identity_value(source, field=field)
            normalized_target = normalize_identity_value(target, field=field)
            if normalized_source in mapped:
                raise ValueError(f"{field} contains a normalized source collision.")
            mapped[normalized_source] = normalized_target
        return mapped

    @staticmethod
    def _claim_values(value: object, *, field: str) -> tuple[str, ...]:
        """Accept one string or a bounded string collection from verified claims."""
        if value is None:
            return ()
        if isinstance(value, str):
            values = (value,)
        elif isinstance(value, Sequence) and not isinstance(value, (str, bytes)):
            values = tuple(value)
        else:
            raise OidcAuthenticationError(f"OIDC {field} claim is invalid.")
        if len(values) > 512 or any(not isinstance(item, str) for item in values):
            raise OidcAuthenticationError(f"OIDC {field} claim is invalid.")
        try:
            return normalize_identity_values(
                values,
                field=field,
                allow_empty=True,
            )
        except ValueError as exc:
            raise OidcAuthenticationError(f"OIDC {field} claim is invalid.") from exc

    def map(self, claims: Mapping[str, object]) -> IdentityContext:
        """Create one trusted identity exclusively from verified token claims."""
        subject = claims.get(self._settings.user_claim)
        tenant = claims.get(self._settings.tenant_claim)
        if (
            not isinstance(subject, str)
            or not subject.strip()
            or subject != subject.strip()
            or len(subject) > 512
            or not isinstance(tenant, str)
        ):
            raise OidcAuthenticationError("OIDC identity claims are incomplete.")
        try:
            normalized_tenant = normalize_identity_value(tenant, field="tenant_claim")
        except ValueError as exc:
            raise OidcAuthenticationError("OIDC tenant claim is invalid.") from exc
        mapped_tenant = self._tenant_mapping.get(normalized_tenant)
        if mapped_tenant is None:
            raise OidcAuthenticationError("OIDC tenant is not authorized.")
        groups = self._mapped_values(
            claims.get(self._settings.groups_claim),
            self._group_mapping,
            field="groups_claim",
        )
        roles = self._mapped_values(
            claims.get(self._settings.roles_claim),
            self._role_mapping,
            field="roles_claim",
        )
        # Store a stable pseudonymous subject so rate/job state never retains a
        # raw IdP identifier while remaining deterministic within one issuer.
        user_digest = hashlib.sha256(
            f"{self._settings.issuer}\x00{subject}".encode("utf-8")
        ).hexdigest()
        try:
            return IdentityContext.from_claims(
                user_id=f"oidc:{user_digest}",
                tenant_id=mapped_tenant,
                acl_groups=groups,
                allowed_classifications=self._settings.allowed_classifications,
                roles=roles,
            )
        except ValueError as exc:
            raise OidcAuthenticationError("OIDC claims could not be mapped.") from exc

    def _mapped_values(
        self,
        value: object,
        mapping: Mapping[str, str],
        *,
        field: str,
    ) -> tuple[str, ...]:
        """Map known claims and discard unknown privileges by default."""
        values = self._claim_values(value, field=field)
        return tuple(sorted({mapping[item] for item in values if item in mapping}))


class OidcAuthenticator:
    """Compose cryptographic verification and authorization claim mapping."""

    def __init__(self, verifier: TokenVerifier, mapper: OidcClaimMapper) -> None:
        """Store injectable authentication components."""
        self._verifier = verifier
        self._mapper = mapper

    def authenticate(self, token: str) -> IdentityContext:
        """Return a trusted identity after verification and mapping."""
        return self._mapper.map(self._verifier.verify(token))


def build_oidc_authenticator() -> OidcAuthenticator:
    """Build the configured lazy-JWKS OIDC authentication boundary."""
    settings = OidcSettings.from_config()
    return OidcAuthenticator(PyJwtTokenVerifier(settings), OidcClaimMapper(settings))
