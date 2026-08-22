"""Enterprise Phase 5 OIDC verification and trusted claim-mapping tests."""

from __future__ import annotations

import time
import unittest

import jwt
from cryptography.hazmat.primitives.asymmetric import rsa
from starlette.requests import Request

from src.api.dependencies import OidcIdentityProvider
from src.api.errors import ApiError
from src.security import IdentityContext
from src.security.oidc import (
    OidcAuthenticationError,
    OidcAuthenticator,
    OidcClaimMapper,
    OidcProviderUnavailable,
    OidcSettings,
    PyJwtTokenVerifier,
)


def _settings(**overrides: object) -> OidcSettings:
    """Return deterministic OIDC settings with explicit privilege mappings."""
    values: dict[str, object] = {
        "issuer": "https://identity.example.test/tenant/v2.0",
        "audience": "api://agentic-rag",
        "jwks_url": "https://identity.example.test/keys",
        "algorithms": ("RS256",),
        "user_claim": "sub",
        "tenant_claim": "tid",
        "groups_claim": "groups",
        "roles_claim": "roles",
        "tenant_mappings": (("external-tenant", "siam-innovate"),),
        "group_mappings": (("group-employee", "employee"),),
        "role_mappings": (("role-ingestor", "rag_ingestor"),),
        "allowed_classifications": ("public", "internal"),
        "authorized_parties": ("api://agentic-rag",),
        "clock_skew_seconds": 0,
        "max_token_age_seconds": 3_600,
        "max_token_chars": 4_096,
        "jwks_timeout_seconds": 1.0,
        "jwks_cache_seconds": 60,
    }
    values.update(overrides)
    return OidcSettings(**values)  # type: ignore[arg-type]


class _SignedTokenFactory:
    """Generate ephemeral test tokens without committing a private key."""

    def __init__(self) -> None:
        """Generate one process-local RSA key pair."""
        self.private_key = rsa.generate_private_key(
            public_exponent=65_537,
            key_size=2_048,
        )
        self.public_key = self.private_key.public_key()

    def token(self, **claim_overrides: object) -> str:
        """Return one signed token with required OIDC resource-server claims."""
        now = int(time.time())
        claims: dict[str, object] = {
            "iss": "https://identity.example.test/tenant/v2.0",
            "aud": "api://agentic-rag",
            "sub": "subject-001",
            "iat": now,
            "exp": now + 300,
            "tid": "external-tenant",
            "groups": ["group-employee", "unknown-group"],
            "roles": ["role-ingestor", "unknown-role"],
        }
        claims.update(claim_overrides)
        return jwt.encode(
            claims,
            self.private_key,
            algorithm="RS256",
            headers={"kid": "test-key"},
        )


class OidcSettingsTests(unittest.TestCase):
    """Pin fail-fast security configuration behavior."""

    def test_requires_https_allowlisted_algorithm_and_tenant_mapping(self) -> None:
        for override in (
            {"issuer": "http://identity.example.test"},
            {"issuer": "https://user:password@identity.example.test"},
            {"jwks_url": "file:///tmp/jwks.json"},
            {"algorithms": ("HS256",)},
            {"tenant_mappings": ()},
        ):
            with self.subTest(override=override), self.assertRaises(ValueError):
                _settings(**override)


class PyJwtTokenVerifierTests(unittest.TestCase):
    """Verify cryptographic and temporal token gates."""

    def setUp(self) -> None:
        """Build an ephemeral signer and matching offline verifier."""
        self.factory = _SignedTokenFactory()
        self.verifier = PyJwtTokenVerifier(
            _settings(),
            signing_key_resolver=lambda _token: self.factory.public_key,
        )

    def test_valid_signature_and_required_claims_pass(self) -> None:
        claims = self.verifier.verify(self.factory.token())
        self.assertEqual(claims["sub"], "subject-001")

    def test_signature_issuer_audience_expiry_and_age_fail_closed(self) -> None:
        other_key = rsa.generate_private_key(public_exponent=65_537, key_size=2_048)
        now = int(time.time())
        cases = (
            jwt.encode(
                {
                    "iss": _settings().issuer,
                    "aud": _settings().audience,
                    "sub": "subject-001",
                    "iat": now,
                    "exp": now + 300,
                },
                other_key,
                algorithm="RS256",
                headers={"kid": "other"},
            ),
            self.factory.token(iss="https://wrong.example.test"),
            self.factory.token(aud="api://wrong"),
            self.factory.token(exp=now - 1),
            self.factory.token(iat=now - 3_601),
        )
        for token in cases:
            with self.subTest(token_case=len(token)), self.assertRaises(
                OidcAuthenticationError
            ):
                self.verifier.verify(token)

    def test_algorithm_missing_kid_and_oversized_token_fail_before_key_use(self) -> None:
        now = int(time.time())
        weak = jwt.encode(
            {
                "iss": _settings().issuer,
                "aud": _settings().audience,
                "sub": "subject-001",
                "iat": now,
                "exp": now + 300,
            },
            "test-only-secret-that-is-at-least-32-bytes",
            algorithm="HS256",
            headers={"kid": "weak"},
        )
        missing_kid = jwt.encode(
            {
                "iss": _settings().issuer,
                "aud": _settings().audience,
                "sub": "subject-001",
                "iat": now,
                "exp": now + 300,
            },
            self.factory.private_key,
            algorithm="RS256",
        )
        for token in (weak, missing_kid, "x" * 4_097):
            with self.subTest(token_case=len(token)), self.assertRaises(
                OidcAuthenticationError
            ):
                self.verifier.verify(token)

    def test_jwks_connectivity_failure_is_distinct_and_content_free(self) -> None:
        verifier = PyJwtTokenVerifier(
            _settings(),
            signing_key_resolver=lambda _token: (_ for _ in ()).throw(
                OSError("raw-network-detail")
            ),
        )
        with self.assertRaises(OidcProviderUnavailable) as caught:
            verifier.verify(self.factory.token())
        self.assertNotIn("raw-network-detail", str(caught.exception))

    def test_unknown_signing_key_is_an_invalid_token_not_an_idp_outage(self) -> None:
        verifier = PyJwtTokenVerifier(
            _settings(),
            signing_key_resolver=lambda _token: (_ for _ in ()).throw(
                jwt.PyJWKClientError("raw-unknown-kid")
            ),
        )
        with self.assertRaises(OidcAuthenticationError) as caught:
            verifier.verify(self.factory.token())
        self.assertNotIn("raw-unknown-kid", str(caught.exception))


class OidcClaimMapperTests(unittest.TestCase):
    """Verify least-privilege external-to-internal mapping."""

    def test_maps_only_server_allowlisted_claims_and_hashes_subject(self) -> None:
        claims = _SignedTokenFactory()
        verifier = PyJwtTokenVerifier(
            _settings(),
            signing_key_resolver=lambda _token: claims.public_key,
        )
        identity = OidcAuthenticator(
            verifier,
            OidcClaimMapper(_settings()),
        ).authenticate(claims.token())
        self.assertIsInstance(identity, IdentityContext)
        self.assertTrue(identity.user_id.startswith("oidc:"))
        self.assertNotIn("subject-001", identity.user_id)
        self.assertEqual(identity.tenant_id, "siam-innovate")
        self.assertEqual(identity.acl_groups, ("employee",))
        self.assertEqual(identity.roles, ("rag_ingestor",))

    def test_unknown_tenant_and_malformed_privilege_claims_fail_closed(self) -> None:
        mapper = OidcClaimMapper(_settings())
        base = {
            "sub": "subject-001",
            "tid": "external-tenant",
            "groups": [],
            "roles": [],
        }
        for claims in (
            {**base, "tid": "unknown-tenant"},
            {**base, "sub": "   "},
            {**base, "groups": {"unexpected": "mapping"}},
            {**base, "roles": [1]},
        ):
            with self.subTest(claims=tuple(claims)), self.assertRaises(
                OidcAuthenticationError
            ):
                mapper.map(claims)


class _Authenticator:
    """Configurable Bearer adapter double for request-boundary tests."""

    def __init__(
        self,
        identity: IdentityContext | None = None,
        error: Exception | None = None,
    ) -> None:
        """Store one result or safe OIDC exception."""
        self.identity = identity
        self.error = error
        self.tokens: list[str] = []

    def authenticate(self, token: str) -> IdentityContext:
        """Capture the Bearer value and return or raise configured state."""
        self.tokens.append(token)
        if self.error is not None:
            raise self.error
        if self.identity is None:
            raise OidcAuthenticationError("invalid")
        return self.identity


def _request(authorization: str | None = None) -> Request:
    """Build one minimal Starlette HTTP request with an optional auth header."""
    headers = []
    if authorization is not None:
        headers.append((b"authorization", authorization.encode("utf-8")))
    return Request(
        {
            "type": "http",
            "method": "GET",
            "path": "/",
            "headers": headers,
        }
    )


class OidcIdentityProviderTests(unittest.TestCase):
    """Pin request Bearer parsing and content-free API error mapping."""

    def test_valid_bearer_returns_trusted_identity(self) -> None:
        identity = IdentityContext.from_claims(
            user_id="oidc:user",
            tenant_id="siam-innovate",
            allowed_classifications=("internal",),
        )
        authenticator = _Authenticator(identity=identity)
        provider = OidcIdentityProvider(authenticator)
        self.assertIs(provider.resolve(_request("Bearer signed-token")), identity)
        self.assertEqual(authenticator.tokens, ["signed-token"])

    def test_missing_bearer_is_absent_and_malformed_is_401(self) -> None:
        provider = OidcIdentityProvider(_Authenticator())
        self.assertIsNone(provider.resolve(_request()))
        with self.assertRaises(ApiError) as caught:
            provider.resolve(_request("Basic credentials"))
        self.assertEqual(caught.exception.status_code, 401)
        self.assertEqual(caught.exception.headers["WWW-Authenticate"], "Bearer")

    def test_authentication_and_provider_failures_map_to_401_and_503(self) -> None:
        cases = (
            (OidcAuthenticationError("raw-token-detail"), 401),
            (OidcProviderUnavailable("raw-idp-detail"), 503),
        )
        for error, status_code in cases:
            provider = OidcIdentityProvider(_Authenticator(error=error))
            with self.subTest(status_code=status_code), self.assertRaises(
                ApiError
            ) as caught:
                provider.resolve(_request("Bearer signed-token"))
            self.assertEqual(caught.exception.status_code, status_code)
            self.assertNotIn("raw-", str(caught.exception))


if __name__ == "__main__":
    unittest.main()
