"""Tests for content-free trace-owned feedback collection."""

from __future__ import annotations

import hashlib
import json
import tempfile
import unittest
from pathlib import Path

from fastapi.testclient import TestClient

from src.application import (
    QueryCommand,
    QueryResult,
    RetrievalRuntimeStatus,
    RetrievalSummary,
)
from src.api.app import create_app
from src.api.dependencies import StaticIdentityProvider
from src.api.settings import ApiSettings
from src.evaluation.continuous import EXTENSION_PATH
from src.evaluation.feedback import (
    FeedbackAlreadySubmitted,
    FeedbackStore,
    FeedbackTraceNotOwned,
)
from src.security import IdentityContext


def _principal(value: str) -> str:
    """Return one test principal digest."""
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def _identity(user_id: str = "employee-001") -> IdentityContext:
    """Build one trusted test identity."""
    return IdentityContext.from_claims(
        user_id=user_id,
        tenant_id="siam-innovate",
        acl_groups=("employee",),
        allowed_classifications=("public", "internal"),
    )


def _settings() -> ApiSettings:
    """Build isolated protected API settings."""
    return ApiSettings(
        environment="development",
        default_search_mode="enterprise",
        allowed_search_modes=("enterprise",),
        identity_mode="development_fixture",
        max_query_chars=100,
        max_conversation_id_chars=32,
        max_top_k=8,
    )


class _Service:
    """Provider-free query service used to register feedback ownership."""

    def query(self, command: QueryCommand) -> QueryResult:
        """Return a minimal successful protected query result."""
        return QueryResult(
            answer="Not found.",
            route="kb_query",
            conversation_id=command.conversation_id,
            citations=(),
            retrieval=RetrievalSummary(command.mode, 1, None),
            snippets=(),
            hits=(),
            search_query=command.query,
            search_attempts=(command.query,),
            state={"answer_decision": "NOT_FOUND"},
        )

    def prepare_retriever(self, mode: str) -> RetrievalRuntimeStatus:
        """Return an unused readiness placeholder."""
        raise AssertionError(mode)


class _MutableIdentityProvider:
    """Trusted test adapter whose principal can change between requests."""

    def __init__(self, identity: IdentityContext) -> None:
        self.identity = identity

    def resolve(self) -> IdentityContext:
        """Return the current trusted test identity."""
        return self.identity


class FeedbackStoreTests(unittest.TestCase):
    def test_persisted_record_is_owner_only_and_contains_no_identity(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            store = FeedbackStore(Path(directory), max_records=10, max_age_days=30)
            trace_id = "1" * 32
            principal = _principal("employee-001")
            store.register_trace(
                trace_id,
                principal,
                route="kb_query",
                retrieval_mode="enterprise",
            )
            record = store.submit(
                trace_id=trace_id,
                principal_hash=principal,
                rating="negative",
                reason_code="incomplete",
            )

            path = Path(directory) / f"{record.feedback_id}.json"
            rendered = path.read_text(encoding="utf-8")
            self.assertEqual(path.stat().st_mode & 0o777, 0o600)
            self.assertNotIn("employee-001", rendered)
            self.assertNotIn(principal, rendered)
            self.assertNotIn("tenant", rendered)

            with self.assertRaises(FeedbackAlreadySubmitted):
                store.submit(
                    trace_id=trace_id,
                    principal_hash=principal,
                    rating="negative",
                    reason_code="incomplete",
                )

    def test_unknown_or_cross_principal_trace_fails_closed(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            store = FeedbackStore(Path(directory), max_records=10, max_age_days=30)
            trace_id = "2" * 32
            store.register_trace(
                trace_id,
                _principal("owner"),
                route="kb_query",
                retrieval_mode="enterprise",
            )

            with self.assertRaises(FeedbackTraceNotOwned):
                store.submit(
                    trace_id=trace_id,
                    principal_hash=_principal("other"),
                    rating="positive",
                    reason_code="helpful",
                )

    def test_retention_bounds_files_without_touching_golden_dataset(self) -> None:
        before = hashlib.sha256(EXTENSION_PATH.read_bytes()).hexdigest()
        with tempfile.TemporaryDirectory() as directory:
            store = FeedbackStore(Path(directory), max_records=2, max_age_days=30)
            principal = _principal("owner")
            for value in ("3", "4", "5"):
                trace_id = value * 32
                store.register_trace(
                    trace_id,
                    principal,
                    route="direct",
                    retrieval_mode="keyword",
                )
                store.submit(
                    trace_id=trace_id,
                    principal_hash=principal,
                    rating="positive",
                    reason_code="helpful",
                )
            self.assertEqual(len(list(Path(directory).glob("*.json"))), 2)
        self.assertEqual(hashlib.sha256(EXTENSION_PATH.read_bytes()).hexdigest(), before)


class FeedbackApiTests(unittest.TestCase):
    def test_feedback_is_disabled_by_default(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            app = create_app(
                service=_Service(),  # type: ignore[arg-type]
                identity_provider=StaticIdentityProvider(_identity()),
                settings=_settings(),
                feedback_store=FeedbackStore(
                    Path(directory),
                    max_records=10,
                    max_age_days=30,
                ),
                feedback_enabled=False,
            )
            with TestClient(app, raise_server_exceptions=False) as client:
                response = client.post(
                    "/v1/feedback",
                    json={
                        "trace_id": "1" * 32,
                        "rating": "positive",
                        "reason_code": "helpful",
                    },
                )

        self.assertEqual(response.status_code, 404)
        self.assertEqual(response.json()["error"]["code"], "FEEDBACK_DISABLED")

    def test_submit_requires_owned_trace_and_rejects_free_text(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            feedback = FeedbackStore(
                Path(directory),
                max_records=10,
                max_age_days=30,
            )
            app = create_app(
                service=_Service(),  # type: ignore[arg-type]
                identity_provider=StaticIdentityProvider(_identity()),
                settings=_settings(),
                feedback_store=feedback,
                feedback_enabled=True,
            )
            with TestClient(app, raise_server_exceptions=False) as client:
                query = client.post("/v1/query", json={"query": "policy"})
                trace_id = query.json()["trace_id"]
                accepted = client.post(
                    "/v1/feedback",
                    json={
                        "trace_id": trace_id,
                        "rating": "negative",
                        "reason_code": "incomplete",
                    },
                )
                rejected = client.post(
                    "/v1/feedback",
                    json={
                        "trace_id": trace_id,
                        "rating": "negative",
                        "reason_code": "incomplete",
                        "comment": "raw answer text",
                    },
                )

            self.assertEqual(accepted.status_code, 201)
            self.assertEqual(accepted.json()["trace_id"], trace_id)
            self.assertEqual(accepted.json()["route"], "kb_query")
            self.assertEqual(accepted.json()["retrieval_mode"], "enterprise")
            self.assertEqual(rejected.status_code, 422)
            persisted = "".join(
                path.read_text(encoding="utf-8")
                for path in Path(directory).glob("*.json")
            )
            self.assertNotIn("raw answer text", persisted)

    def test_cross_principal_submission_is_hidden(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            provider = _MutableIdentityProvider(_identity("employee-001"))
            feedback = FeedbackStore(
                Path(directory),
                max_records=10,
                max_age_days=30,
            )
            app = create_app(
                service=_Service(),  # type: ignore[arg-type]
                identity_provider=provider,
                settings=_settings(),
                feedback_store=feedback,
                feedback_enabled=True,
            )
            with TestClient(app, raise_server_exceptions=False) as client:
                query = client.post("/v1/query", json={"query": "policy"})
                provider.identity = _identity("employee-002")
                hidden = client.post(
                    "/v1/feedback",
                    json={
                        "trace_id": query.json()["trace_id"],
                        "rating": "positive",
                        "reason_code": "helpful",
                    },
                )

            self.assertEqual(hidden.status_code, 404)
            self.assertEqual(hidden.json()["error"]["code"], "FEEDBACK_TRACE_NOT_FOUND")


if __name__ == "__main__":
    unittest.main()
