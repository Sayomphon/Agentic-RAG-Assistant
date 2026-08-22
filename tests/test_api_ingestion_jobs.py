"""Security and lifecycle tests for the Phase 3 ingestion job API."""

from __future__ import annotations

import stat
import tempfile
import threading
import time
import unittest
from dataclasses import replace
from datetime import datetime, timezone
from pathlib import Path

from fastapi.testclient import TestClient

from src.api.app import create_app
from src.api.dependencies import StaticIdentityProvider
from src.api.jobs import (
    IngestionJob,
    IngestionJobManager,
    IngestionJobStore,
    IngestionQueueFull,
    resolve_ingestion_source,
)
from src.api.metrics import RuntimeMetrics
from src.api.settings import ApiSettings
from src.ingestion.pipeline import IngestionReport
from src.security import IdentityContext


def _identity(
    *,
    user_id: str = "employee-001",
    roles: tuple[str, ...] = (),
) -> IdentityContext:
    """Return one trusted ingestion identity."""
    return IdentityContext.from_claims(
        user_id=user_id,
        tenant_id="siam-innovate",
        acl_groups=("employee",),
        allowed_classifications=("public", "internal"),
        roles=roles,
    )


def _settings() -> ApiSettings:
    """Return deterministic protected API settings."""
    return ApiSettings(
        environment="development",
        default_search_mode="enterprise",
        allowed_search_modes=("enterprise",),
        identity_mode="development_fixture",
        max_query_chars=100,
        max_conversation_id_chars=32,
        max_top_k=8,
    )


def _report(job: IngestionJob) -> IngestionReport:
    """Return one successful sanitized ingestion report."""
    return IngestionReport(
        schema_version="enterprise-ingestion-report-v1",
        job_id=job.job_id,
        status="dry_run" if job.dry_run else "succeeded",
        dry_run=job.dry_run,
        tenant_id=job.tenant_id,
        collection="enterprise_kb_v1",
        source_scope_hash="sha256:" + "0" * 64,
        corpus_hash="sha256:" + "1" * 64,
        parsed_documents=1,
        parsed_chunks=2,
        warnings=0,
        new=2,
        changed=0,
        unchanged=0,
        deleted=0,
        metadata_refreshed=0,
        embedding_api_calls=0,
        embedding_tokens=0,
        vector_size=1536,
        upsert_latency_ms=0.0,
        duration_ms=1.0,
    )


class _Worker:
    """Controllable ingestion worker for lifecycle and capacity tests."""

    def __init__(
        self,
        *,
        error: Exception | None = None,
        blocked: bool = False,
    ) -> None:
        self.error = error
        self.started = threading.Event()
        self.release = threading.Event()
        if not blocked:
            self.release.set()

    def __call__(self, job: IngestionJob) -> IngestionReport:
        self.started.set()
        if not self.release.wait(timeout=2.0):
            raise RuntimeError("test worker release timed out")
        if self.error is not None:
            raise self.error
        return _report(job)


class _UnusedQueryService:
    """Fail if an ingestion-only API test accidentally runs the query path."""

    def query(self, command):
        del command
        raise AssertionError("query service must not run in ingestion tests")

    def prepare_retriever(self, mode: str):
        del mode
        raise AssertionError("readiness must not run in ingestion tests")


class _MutableIdentityProvider:
    """Trusted test dependency that can simulate a second authenticated user."""

    def __init__(self, identity: IdentityContext | None) -> None:
        self.identity = identity

    def resolve(self, request=None) -> IdentityContext | None:
        """Return the currently selected trusted identity."""
        del request
        return self.identity

    def ready(self) -> bool:
        """Return whether the mutable provider currently has an identity."""
        return self.identity is not None


def _manager(
    root: Path,
    worker: _Worker,
    *,
    max_pending_jobs: int = 4,
) -> IngestionJobManager:
    """Build an isolated persistent manager beneath one temporary root."""
    return IngestionJobManager(
        source_root=root,
        store=IngestionJobStore(root / "jobs"),
        worker=worker,
        max_workers=1,
        max_pending_jobs=max_pending_jobs,
        metrics=RuntimeMetrics(),
    )


def _wait_terminal(manager: IngestionJobManager, job_id: str) -> IngestionJob:
    """Wait briefly for one deterministic local worker to persist terminal state."""
    deadline = time.monotonic() + 2.0
    while time.monotonic() < deadline:
        job = manager.get(job_id)
        if job is not None and job.status in {
            "succeeded",
            "failed",
            "partially_succeeded",
            "cancelled",
        }:
            return job
        time.sleep(0.005)
    raise AssertionError("ingestion job did not reach a terminal state")


class SourceBoundaryTests(unittest.TestCase):
    """Reject local file disclosure and source-root escape attempts."""

    def test_accepts_only_existing_text_sources_below_root(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "knowledge.txt"
            source.write_text("--- Policy ---\nBody", encoding="utf-8")
            self.assertEqual(
                resolve_ingestion_source("knowledge.txt", root),
                source.resolve(),
            )
            for unsafe in (".", "../knowledge.txt", ".env", "/etc/passwd"):
                with self.subTest(source=unsafe), self.assertRaises(
                    (ValueError, FileNotFoundError)
                ):
                    resolve_ingestion_source(unsafe, root)

    def test_rejects_symlink_escape(self) -> None:
        with tempfile.TemporaryDirectory() as directory, tempfile.TemporaryDirectory() as outside:
            root = Path(directory)
            target = Path(outside) / "outside.txt"
            target.write_text("secret", encoding="utf-8")
            link = root / "linked.txt"
            link.symlink_to(target)
            with self.assertRaises(ValueError):
                resolve_ingestion_source(link.name, root)


class IngestionJobManagerTests(unittest.TestCase):
    """Verify persistence, bounded queue, recovery and failure sanitation."""

    def test_lifecycle_persists_owner_readable_sanitized_state(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "knowledge.txt").write_text("--- Policy ---\nBody", encoding="utf-8")
            manager = _manager(root, _Worker())
            try:
                submitted = manager.submit(
                    source="knowledge.txt",
                    tenant_id="siam-innovate",
                    submitted_by="employee-001",
                    dry_run=True,
                )
                completed = _wait_terminal(manager, submitted.job_id)
                persisted = root / "jobs" / f"{submitted.job_id}.json"
                content = persisted.read_text(encoding="utf-8")
                self.assertEqual(completed.status, "succeeded")
                self.assertEqual(completed.counts["parsed_chunks"], 2)
                self.assertEqual(stat.S_IMODE((root / "jobs").stat().st_mode), 0o700)
                self.assertEqual(stat.S_IMODE(persisted.stat().st_mode), 0o600)
                self.assertNotIn(str(root.resolve()), content)
                self.assertNotIn("source_path", content)
            finally:
                manager.close()

    def test_failure_never_persists_raw_exception(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "knowledge.txt").write_text("--- Policy ---\nBody", encoding="utf-8")
            manager = _manager(
                root,
                _Worker(error=RuntimeError("secret-document-body")),
            )
            try:
                job = manager.submit(
                    source="knowledge.txt",
                    tenant_id="siam-innovate",
                    submitted_by="employee-001",
                    dry_run=True,
                )
                completed = _wait_terminal(manager, job.job_id)
                content = (root / "jobs" / f"{job.job_id}.json").read_text(
                    encoding="utf-8"
                )
                self.assertEqual(completed.status, "failed")
                self.assertEqual(completed.error_code, "INGESTION_FAILED")
                self.assertNotIn("secret-document-body", content)
            finally:
                manager.close()

    def test_queue_is_bounded_before_second_job_is_persisted(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "knowledge.txt").write_text("--- Policy ---\nBody", encoding="utf-8")
            worker = _Worker(blocked=True)
            manager = _manager(root, worker, max_pending_jobs=1)
            try:
                first = manager.submit(
                    source="knowledge.txt",
                    tenant_id="siam-innovate",
                    submitted_by="employee-001",
                    dry_run=True,
                )
                self.assertTrue(worker.started.wait(timeout=1.0))
                with self.assertRaises(IngestionQueueFull):
                    manager.submit(
                        source="knowledge.txt",
                        tenant_id="siam-innovate",
                        submitted_by="employee-001",
                        dry_run=True,
                    )
                self.assertEqual(len(manager.store.list_job_ids()), 1)
                worker.release.set()
                self.assertEqual(_wait_terminal(manager, first.job_id).status, "succeeded")
            finally:
                worker.release.set()
                manager.close()

    def test_recovery_marks_interrupted_state_failed(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "knowledge.txt"
            source.write_text("--- Policy ---\nBody", encoding="utf-8")
            manager = _manager(root, _Worker())
            job = IngestionJob(
                job_id="a" * 32,
                source="knowledge.txt",
                source_path=source,
                tenant_id="siam-innovate",
                submitted_by="employee-001",
                dry_run=True,
                status="running",
                submitted_at=datetime(2026, 8, 22, tzinfo=timezone.utc),
            )
            manager.store.save(job)
            try:
                self.assertEqual(manager.recover_interrupted(), 1)
                recovered = manager.get(job.job_id)
                self.assertEqual(recovered.status, "failed")  # type: ignore[union-attr]
                self.assertEqual(
                    recovered.error_code,  # type: ignore[union-attr]
                    "WORKER_INTERRUPTED",
                )
            finally:
                manager.close()


class IngestionApiTests(unittest.TestCase):
    """Pin trusted identity, strict body and submit/status endpoint behavior."""

    def test_ingestion_requires_a_server_mapped_role(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "knowledge.txt").write_text(
                "--- Policy ---\nBody",
                encoding="utf-8",
            )
            manager = _manager(root, _Worker())
            settings = replace(
                _settings(),
                ingestion_required_roles=("rag_ingestor",),
            )
            provider = _MutableIdentityProvider(_identity())
            app = create_app(
                service=_UnusedQueryService(),  # type: ignore[arg-type]
                identity_provider=provider,
                settings=settings,
                ingestion_jobs=manager,
            )
            with TestClient(app, raise_server_exceptions=False) as client:
                denied = client.post(
                    "/v1/ingestion/jobs",
                    json={"source": "knowledge.txt", "dry_run": True},
                )
                self.assertEqual(denied.status_code, 403)
                self.assertEqual(
                    denied.json()["error"]["code"],
                    "AUTHORIZATION_DENIED",
                )
                self.assertEqual(manager.store.list_job_ids(), ())
                provider.identity = _identity(roles=("rag_ingestor",))
                allowed = client.post(
                    "/v1/ingestion/jobs",
                    json={"source": "knowledge.txt", "dry_run": True},
                )
                self.assertEqual(allowed.status_code, 202)
                _wait_terminal(manager, allowed.json()["job_id"])

    def test_submit_and_get_use_trusted_tenant(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "knowledge.txt").write_text("--- Policy ---\nBody", encoding="utf-8")
            manager = _manager(root, _Worker())
            app = create_app(
                service=_UnusedQueryService(),  # type: ignore[arg-type]
                identity_provider=StaticIdentityProvider(_identity()),
                settings=_settings(),
                ingestion_jobs=manager,
            )
            with TestClient(app, raise_server_exceptions=False) as client:
                submitted = client.post(
                    "/v1/ingestion/jobs",
                    json={"source": "knowledge.txt", "dry_run": True},
                )
                self.assertEqual(submitted.status_code, 202)
                job_id = submitted.json()["job_id"]
                _wait_terminal(manager, job_id)
                status_response = client.get(f"/v1/ingestion/jobs/{job_id}")
            self.assertEqual(status_response.status_code, 200)
            self.assertEqual(status_response.json()["tenant_id"], "siam-innovate")
            self.assertEqual(status_response.json()["submitted_by"], "employee-001")

    def test_body_cannot_override_tenant_acl_or_transfer_policy(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "knowledge.txt").write_text("--- Policy ---\nBody", encoding="utf-8")
            manager = _manager(root, _Worker())
            app = create_app(
                service=_UnusedQueryService(),  # type: ignore[arg-type]
                identity_provider=StaticIdentityProvider(_identity()),
                settings=_settings(),
                ingestion_jobs=manager,
            )
            with TestClient(app, raise_server_exceptions=False) as client:
                response = client.post(
                    "/v1/ingestion/jobs",
                    json={
                        "source": "knowledge.txt",
                        "tenant_id": "other-tenant",
                        "acl_groups": ["admin"],
                        "allow_corpus_embeddings": True,
                    },
                )
            self.assertEqual(response.status_code, 422)
            self.assertEqual(response.json()["error"]["code"], "INVALID_REQUEST")
            self.assertEqual(manager.store.list_job_ids(), ())

    def test_status_is_hidden_from_a_different_authenticated_user(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "knowledge.txt").write_text("--- Policy ---\nBody", encoding="utf-8")
            manager = _manager(root, _Worker())
            provider = _MutableIdentityProvider(_identity())
            app = create_app(
                service=_UnusedQueryService(),  # type: ignore[arg-type]
                identity_provider=provider,
                settings=_settings(),
                ingestion_jobs=manager,
            )
            with TestClient(app, raise_server_exceptions=False) as client:
                submitted = client.post(
                    "/v1/ingestion/jobs",
                    json={"source": "knowledge.txt", "dry_run": True},
                )
                job_id = submitted.json()["job_id"]
                _wait_terminal(manager, job_id)
                provider.identity = _identity(user_id="employee-002")
                hidden = client.get(f"/v1/ingestion/jobs/{job_id}")
            self.assertEqual(hidden.status_code, 404)
            self.assertEqual(hidden.json()["error"]["code"], "INGESTION_JOB_NOT_FOUND")


if __name__ == "__main__":
    unittest.main()
