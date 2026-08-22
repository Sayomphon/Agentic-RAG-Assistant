"""HTTP contract and trust-boundary tests for Enterprise Phase 3."""

from __future__ import annotations

import unittest
from unittest.mock import patch

import httpx
from fastapi.testclient import TestClient
from openai import InternalServerError
from opentelemetry.sdk.trace.export.in_memory_span_exporter import (
    InMemorySpanExporter,
)

from src.application import (
    Citation,
    QueryResult,
    RetrievalRuntimeStatus,
    RetrievalSummary,
)
from src.api.app import create_app
from src.api.dependencies import StaticIdentityProvider
from src.api.settings import ApiSettings
from src.observability.tracing import TraceSettings, TracingRuntime
from src.security import IdentityContext


def _settings(*, allowed_modes: tuple[str, ...] = ("enterprise",)) -> ApiSettings:
    """Return deterministic development settings for API contract tests."""
    return ApiSettings(
        environment="development",
        default_search_mode=allowed_modes[0],
        allowed_search_modes=allowed_modes,
        identity_mode="development_fixture",
        max_query_chars=100,
        max_conversation_id_chars=32,
        max_top_k=8,
    )


def _identity() -> IdentityContext:
    """Return one trusted protected-retrieval identity."""
    return IdentityContext.from_claims(
        user_id="employee-001",
        tenant_id="siam-innovate",
        acl_groups=("employee",),
        allowed_classifications=("public", "internal"),
    )


class _Service:
    """Application service double recording commands and readiness calls."""

    def __init__(self, *, error: Exception | None = None) -> None:
        self.commands = []
        self.error = error

    def query(self, command):
        self.commands.append(command)
        if self.error is not None:
            raise self.error
        return QueryResult(
            answer="Manager approval is required. [Remote Work]",
            route="kb_query",
            conversation_id=command.conversation_id,
            citations=(
                Citation(
                    title="Remote Work",
                    document_id="handbook",
                    document_version="2026-08-01",
                    source_uri="knowledge_base.txt",
                ),
            ),
            retrieval=RetrievalSummary(
                mode=command.mode,
                attempts=1,
                fallback=None,
            ),
            snippets=(),
            hits=(),
            search_query=command.query,
            search_attempts=(command.query,),
            state={},
        )

    def prepare_retriever(self, mode: str) -> RetrievalRuntimeStatus:
        return RetrievalRuntimeStatus(
            mode=mode,
            available=True,
            active_source=mode,
            fallback=None,
        )


def _client(
    service: _Service,
    *,
    identity: IdentityContext | None = None,
    settings: ApiSettings | None = None,
) -> TestClient:
    """Build a TestClient over fully injected offline dependencies."""
    app = create_app(
        service=service,  # type: ignore[arg-type]
        identity_provider=StaticIdentityProvider(identity),
        settings=settings or _settings(),
    )
    return TestClient(app, raise_server_exceptions=False)


class ApiSchemaTests(unittest.TestCase):
    """Pin the versioned OpenAPI surface and strict body behavior."""

    def test_openapi_contains_versioned_and_operational_paths(self) -> None:
        with _client(_Service(), identity=_identity()) as client:
            schema = client.get("/openapi.json").json()
        self.assertTrue(
            {
                "/v1/query",
                "/v1/feedback",
                "/v1/ingestion/jobs",
                "/v1/ingestion/jobs/{job_id}",
                "/health/live",
                "/health/ready",
                "/metrics",
            }
            <= set(schema["paths"])
        )
        query_schema = schema["components"]["schemas"]["QueryRequest"]
        self.assertNotIn("identity", query_schema["properties"])
        self.assertNotIn("tenant_id", query_schema["properties"])

    def test_rejects_identity_spoofing_and_unknown_fields(self) -> None:
        service = _Service()
        with _client(service, identity=_identity()) as client:
            response = client.post(
                "/v1/query",
                json={
                    "query": "remote work",
                    "identity": {"tenant_id": "other"},
                    "retrieval": {"mode": "enterprise", "top_k": 2},
                },
            )
        self.assertEqual(response.status_code, 422)
        self.assertEqual(response.json()["error"]["code"], "INVALID_REQUEST")
        self.assertEqual(service.commands, [])

    def test_rejects_blank_oversize_and_disallowed_mode(self) -> None:
        settings = _settings(allowed_modes=("enterprise",))
        with _client(_Service(), identity=_identity(), settings=settings) as client:
            blank = client.post("/v1/query", json={"query": "   "})
            oversized = client.post("/v1/query", json={"query": "x" * 101})
            disallowed = client.post(
                "/v1/query",
                json={
                    "query": "remote work",
                    "retrieval": {"mode": "keyword", "top_k": 2},
                },
            )
        self.assertEqual(blank.status_code, 422)
        self.assertEqual(oversized.status_code, 422)
        self.assertEqual(disallowed.json()["error"]["code"], "RETRIEVAL_MODE_NOT_ALLOWED")


class ApiQueryTests(unittest.TestCase):
    """Verify trusted identity injection and content-safe responses."""

    def test_query_uses_trusted_identity_and_returns_context_headers(self) -> None:
        service = _Service()
        identity = _identity()
        trace_id = "1" * 32
        traceparent = f"00-{trace_id}-{'2' * 16}-01"
        with _client(service, identity=identity) as client:
            response = client.post(
                "/v1/query",
                headers={"traceparent": traceparent, "X-Request-ID": "spoofed"},
                json={
                    "query": "remote work",
                    "conversation_id": "conv-001",
                    "retrieval": {"mode": "enterprise", "top_k": 2},
                },
            )
        body = response.json()
        self.assertEqual(response.status_code, 200)
        self.assertIs(service.commands[0].identity, identity)
        self.assertEqual(body["trace_id"], trace_id)
        self.assertEqual(response.headers["X-Trace-ID"], trace_id)
        self.assertTrue(body["request_id"].startswith("req-"))
        self.assertNotEqual(body["request_id"], "spoofed")
        self.assertNotIn("snippets", body)
        self.assertEqual(body["citations"][0]["document_id"], "handbook")

    def test_missing_trusted_identity_fails_closed(self) -> None:
        service = _Service()
        with _client(service) as client:
            response = client.post("/v1/query", json={"query": "remote work"})
        self.assertEqual(response.status_code, 401)
        self.assertEqual(response.json()["error"]["code"], "AUTHENTICATION_REQUIRED")
        self.assertEqual(service.commands, [])

    def test_provider_error_body_is_sanitized(self) -> None:
        request = httpx.Request("POST", "https://api.openai.com/v1/responses")
        provider_response = httpx.Response(500, request=request)
        error = InternalServerError(
            "raw secret-prompt-echo",
            response=provider_response,
            body={"error": {"message": "raw secret-prompt-echo"}},
        )
        with _client(_Service(error=error), identity=_identity()) as client:
            response = client.post("/v1/query", json={"query": "remote work"})
        rendered = response.text
        self.assertEqual(response.status_code, 503)
        self.assertNotIn("secret-prompt-echo", rendered)
        self.assertNotIn("traceback", rendered.lower())
        self.assertEqual(response.json()["error"]["code"], "PROVIDER_UNAVAILABLE")
        self.assertTrue(response.headers["X-Request-ID"].startswith("req-"))
        self.assertRegex(response.headers["X-Trace-ID"], r"^[0-9a-f]{32}$")

    def test_invalid_traceparent_is_replaced_by_server_context(self) -> None:
        invalid_trace_id = "3" * 32
        traceparent = f"ff-{invalid_trace_id}-{'0' * 16}-01"
        with _client(_Service(), identity=_identity()) as client:
            response = client.post(
                "/v1/query",
                headers={"traceparent": traceparent},
                json={"query": "remote work"},
            )
        generated = response.headers["X-Trace-ID"]
        self.assertEqual(response.status_code, 200)
        self.assertRegex(generated, r"^[0-9a-f]{32}$")
        self.assertNotEqual(generated, invalid_trace_id)

    def test_enabled_tracing_preserves_w3c_parent_across_worker(self) -> None:
        exporter = InMemorySpanExporter()
        tracing = TracingRuntime(
            TraceSettings(
                enabled=True,
                service_name="agentic-rag-test",
                service_version="test-v1",
                environment="test",
                endpoint="http://127.0.0.1:4317",
                insecure=True,
                sample_ratio=1.0,
                max_attribute_chars=128,
            ),
            exporter=exporter,
            synchronous_export=True,
        )
        trace_id = "1" * 32
        parent_span_id = "2" * 16
        app = create_app(
            service=_Service(),  # type: ignore[arg-type]
            identity_provider=StaticIdentityProvider(_identity()),
            settings=_settings(),
            tracing_runtime=tracing,
        )
        with TestClient(app, raise_server_exceptions=False) as client:
            response = client.post(
                "/v1/query",
                headers={"traceparent": f"00-{trace_id}-{parent_span_id}-01"},
                json={"query": "remote work"},
            )

        spans = {span.name: span for span in exporter.get_finished_spans()}
        self.assertEqual(response.headers["X-Trace-ID"], trace_id)
        self.assertEqual(
            spans["http.request"].parent.span_id,
            int(parent_span_id, 16),
        )
        self.assertEqual(
            spans["rag.query"].parent.span_id,
            spans["http.request"].context.span_id,
        )
        self.assertNotIn("remote work", str(spans))


class ApiHealthTests(unittest.TestCase):
    """Verify liveness and readiness without live provider calls."""

    def test_liveness_is_provider_free(self) -> None:
        with _client(_Service()) as client:
            response = client.get("/health/live")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["status"], "ok")
        self.assertEqual(response.headers["Cache-Control"], "no-store")
        self.assertEqual(response.headers["X-Content-Type-Options"], "nosniff")
        self.assertEqual(response.headers["X-Frame-Options"], "DENY")
        self.assertEqual(response.headers["Referrer-Policy"], "no-referrer")

    def test_untrusted_host_is_rejected_with_correlation_headers(self) -> None:
        with _client(_Service()) as client:
            response = client.get(
                "/health/live",
                headers={"Host": "attacker.example.test"},
            )
        self.assertEqual(response.status_code, 400)
        self.assertTrue(response.headers["X-Request-ID"].startswith("req-"))
        self.assertEqual(response.headers["X-Content-Type-Options"], "nosniff")

    def test_production_responses_require_https_for_future_requests(self) -> None:
        settings = ApiSettings(
            environment="production",
            default_search_mode="keyword",
            allowed_search_modes=("keyword",),
            identity_mode="disabled",
            max_query_chars=100,
            max_conversation_id_chars=32,
            max_top_k=8,
            trusted_hosts=("testserver",),
        )
        with _client(_Service(), settings=settings) as client:
            response = client.get("/health/live")
        self.assertEqual(response.status_code, 200)
        self.assertIn("max-age=31536000", response.headers["Strict-Transport-Security"])
        self.assertIn("default-src 'none'", response.headers["Content-Security-Policy"])

    def test_readiness_requires_key_identity_and_retriever(self) -> None:
        with patch.dict("os.environ", {"OPENAI_API_KEY": "test-placeholder"}):
            with _client(_Service(), identity=_identity()) as client:
                response = client.get("/health/ready")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["checks"]["retrieval"], "ready")

    def test_readiness_failure_is_structured(self) -> None:
        with patch.dict("os.environ", {}, clear=True):
            with _client(_Service()) as client:
                response = client.get("/health/ready")
        self.assertEqual(response.status_code, 503)
        self.assertEqual(response.json()["error"]["code"], "SERVICE_NOT_READY")

    def test_development_fixture_is_rejected_outside_development(self) -> None:
        with self.assertRaises(ValueError):
            ApiSettings(
                environment="production",
                default_search_mode="enterprise",
                allowed_search_modes=("enterprise",),
                identity_mode="development_fixture",
                max_query_chars=100,
                max_conversation_id_chars=32,
                max_top_k=8,
            )

    def test_protected_production_runtime_requires_oidc(self) -> None:
        with self.assertRaises(ValueError):
            ApiSettings(
                environment="production",
                default_search_mode="enterprise",
                allowed_search_modes=("enterprise",),
                identity_mode="disabled",
                max_query_chars=100,
                max_conversation_id_chars=32,
                max_top_k=8,
            )

    def test_production_rejects_an_unbounded_host_allowlist(self) -> None:
        with self.assertRaises(ValueError):
            ApiSettings(
                environment="production",
                default_search_mode="keyword",
                allowed_search_modes=("keyword",),
                identity_mode="disabled",
                max_query_chars=100,
                max_conversation_id_chars=32,
                max_top_k=8,
                trusted_hosts=("*",),
            )


if __name__ == "__main__":
    unittest.main()
