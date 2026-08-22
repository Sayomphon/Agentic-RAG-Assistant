"""Enterprise Phase 5 Qdrant snapshot integrity and restore-safety tests."""

from __future__ import annotations

import json
import tempfile
import unittest
from collections.abc import Mapping
from datetime import datetime, timezone
from io import BytesIO
from pathlib import Path
from typing import BinaryIO

import httpx

from src.operations.qdrant_snapshots import (
    QdrantHttpSnapshotTransport,
    SnapshotOperationError,
    create_backup,
    restore_backup,
    validate_backup,
)


class _SnapshotTransport:
    """Deterministic snapshot provider double without network or Qdrant."""

    def __init__(self, *, target_exists: bool = False) -> None:
        """Store target state and capture restore calls."""
        self.target_exists = target_exists
        self.restore_calls: list[tuple[str, str, bytes]] = []

    def create_snapshot(self, collection: str) -> str:
        """Return one safe provider snapshot name."""
        del collection
        return "remote-001.snapshot"

    def list_snapshots(
        self,
        collection: str,
    ) -> tuple[Mapping[str, object], ...]:
        """Return no remote snapshots; unused by orchestration tests."""
        del collection
        return ()

    def download_snapshot(
        self,
        collection: str,
        snapshot_name: str,
        destination: BinaryIO,
        *,
        max_bytes: int,
    ) -> tuple[str, int]:
        """Write fixed bytes and return their known integrity values."""
        del collection, snapshot_name
        content = b"bounded-qdrant-snapshot"
        if len(content) > max_bytes:
            raise SnapshotOperationError("Snapshot exceeds limit.")
        destination.write(content)
        return (
            "4ef86b321719bbdfa415498d8b759bfda9597c6c8a4a52154f217226ac44e134",
            len(content),
        )

    def collection_exists(self, collection: str) -> bool:
        """Return configured target existence."""
        del collection
        return self.target_exists

    def restore_snapshot(
        self,
        collection: str,
        snapshot: BinaryIO,
        *,
        checksum: str,
    ) -> None:
        """Capture only the verified target, checksum and bytes."""
        self.restore_calls.append((collection, checksum, snapshot.read()))


class SnapshotBackupTests(unittest.TestCase):
    """Pin atomic backup manifests and checksum verification."""

    def test_create_and_validate_persist_only_content_free_integrity_metadata(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            manifest_path = create_backup(
                _SnapshotTransport(),
                collection="enterprise_kb_v1",
                output_dir=root,
                max_bytes=1_024,
                clock=lambda: datetime(2026, 8, 22, tzinfo=timezone.utc),
            )
            manifest, snapshot_path = validate_backup(manifest_path)
            payload = json.loads(manifest_path.read_text(encoding="utf-8"))
            self.assertEqual(manifest.collection, "enterprise_kb_v1")
            self.assertEqual(manifest.snapshot_bytes, 23)
            self.assertTrue(snapshot_path.is_file())
            self.assertEqual(manifest_path.stat().st_mode & 0o777, 0o600)
            self.assertEqual(snapshot_path.stat().st_mode & 0o777, 0o600)
            self.assertNotIn("snapshot content", payload)
            self.assertNotIn("api_key", payload)

    def test_tampered_snapshot_and_manifest_path_escape_fail_closed(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            manifest_path = create_backup(
                _SnapshotTransport(),
                collection="enterprise_kb_v1",
                output_dir=root,
                max_bytes=1_024,
            )
            manifest, snapshot_path = validate_backup(manifest_path)
            snapshot_path.write_bytes(b"tampered")
            with self.assertRaises(SnapshotOperationError):
                validate_backup(manifest_path)

            payload = json.loads(manifest_path.read_text(encoding="utf-8"))
            payload["snapshot_file"] = "../escape.snapshot"
            manifest_path.write_text(json.dumps(payload), encoding="utf-8")
            with self.assertRaises(SnapshotOperationError):
                validate_backup(manifest_path)
            self.assertEqual(manifest.collection, "enterprise_kb_v1")

    def test_manifest_symlink_is_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            manifest_path = create_backup(
                _SnapshotTransport(),
                collection="enterprise_kb_v1",
                output_dir=root,
                max_bytes=1_024,
            )
            link = root / "linked.manifest.json"
            link.symlink_to(manifest_path)
            with self.assertRaises(SnapshotOperationError):
                validate_backup(link)


class SnapshotHttpTransportTests(unittest.TestCase):
    """Pin API-key propagation, endpoint handling and bounded downloads."""

    def test_http_operations_use_auth_and_sanitized_qdrant_contracts(self) -> None:
        requests: list[httpx.Request] = []

        def handler(request: httpx.Request) -> httpx.Response:
            requests.append(request)
            path = request.url.path
            if request.method == "POST" and path.endswith("/snapshots"):
                return httpx.Response(200, json={"result": {"name": "one.snapshot"}})
            if request.method == "GET" and path.endswith("/snapshots"):
                return httpx.Response(
                    200,
                    json={
                        "result": [
                            {
                                "name": "one.snapshot",
                                "size": 14,
                                "creation_time": "2026-08-22T00:00:00Z",
                            }
                        ]
                    },
                )
            if request.method == "GET" and path.endswith("/one.snapshot"):
                return httpx.Response(200, content=b"snapshot-bytes")
            if request.method == "GET" and path.endswith("/restore-target"):
                return httpx.Response(404)
            if request.method == "POST" and path.endswith("/snapshots/upload"):
                self.assertEqual(request.url.params["checksum"], "0" * 64)
                return httpx.Response(200, json={"result": True})
            return httpx.Response(500)

        transport = QdrantHttpSnapshotTransport(
            "https://qdrant.example.test",
            api_key="test-api-key",
            timeout_seconds=1.0,
            http_transport=httpx.MockTransport(handler),
        )
        self.assertEqual(
            transport.create_snapshot("enterprise_kb_v1"),
            "one.snapshot",
        )
        self.assertEqual(
            transport.list_snapshots("enterprise_kb_v1")[0]["size"],
            14,
        )
        destination = BytesIO()
        digest, byte_count = transport.download_snapshot(
            "enterprise_kb_v1",
            "one.snapshot",
            destination,
            max_bytes=1_024,
        )
        self.assertEqual(byte_count, 14)
        self.assertEqual(len(digest), 64)
        self.assertFalse(transport.collection_exists("restore-target"))
        transport.restore_snapshot(
            "restore-target",
            BytesIO(b"snapshot-bytes"),
            checksum="0" * 64,
        )
        self.assertTrue(requests)
        self.assertTrue(
            all(request.headers["api-key"] == "test-api-key" for request in requests)
        )

    def test_raw_transport_failure_is_not_reflected(self) -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            raise httpx.ConnectError("raw-secret-network-detail", request=request)

        transport = QdrantHttpSnapshotTransport(
            "https://qdrant.example.test",
            api_key=None,
            timeout_seconds=1.0,
            http_transport=httpx.MockTransport(handler),
        )
        with self.assertRaises(SnapshotOperationError) as caught:
            transport.create_snapshot("enterprise_kb_v1")
        self.assertNotIn("raw-secret-network-detail", str(caught.exception))


class SnapshotRestoreTests(unittest.TestCase):
    """Require checksum validation and explicit non-source target decisions."""

    def test_default_restore_only_validates_without_provider_mutation(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            transport = _SnapshotTransport()
            manifest_path = create_backup(
                transport,
                collection="enterprise_kb_v1",
                output_dir=Path(directory),
                max_bytes=1_024,
            )
            manifest = restore_backup(
                transport,
                manifest_path=manifest_path,
                target_collection="enterprise_kb_restore_test",
            )
            self.assertEqual(manifest.collection, "enterprise_kb_v1")
            self.assertEqual(transport.restore_calls, [])

    def test_execute_requires_matching_separate_nonexisting_target(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            transport = _SnapshotTransport()
            manifest_path = create_backup(
                transport,
                collection="enterprise_kb_v1",
                output_dir=Path(directory),
                max_bytes=1_024,
            )
            cases = (
                {"target_collection": "restore", "confirmation": None},
                {
                    "target_collection": "enterprise_kb_v1",
                    "confirmation": "enterprise_kb_v1",
                },
            )
            for kwargs in cases:
                with self.subTest(kwargs=kwargs), self.assertRaises(
                    SnapshotOperationError
                ):
                    restore_backup(
                        transport,
                        manifest_path=manifest_path,
                        execute=True,
                        **kwargs,
                    )
            restore_backup(
                transport,
                manifest_path=manifest_path,
                target_collection="restore",
                execute=True,
                confirmation="restore",
            )
            self.assertEqual(transport.restore_calls[0][0], "restore")
            self.assertEqual(len(transport.restore_calls[0][1]), 64)

    def test_existing_target_requires_a_second_explicit_override(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            transport = _SnapshotTransport(target_exists=True)
            manifest_path = create_backup(
                transport,
                collection="enterprise_kb_v1",
                output_dir=Path(directory),
                max_bytes=1_024,
            )
            with self.assertRaises(SnapshotOperationError):
                restore_backup(
                    transport,
                    manifest_path=manifest_path,
                    target_collection="restore",
                    execute=True,
                    confirmation="restore",
                )
            self.assertEqual(transport.restore_calls, [])


if __name__ == "__main__":
    unittest.main()
