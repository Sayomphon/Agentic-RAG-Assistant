"""Bounded Qdrant collection snapshot backup and guarded restore CLI."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sys
import tempfile
from collections.abc import Callable, Mapping, Sequence
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import BinaryIO, Protocol
from urllib.parse import quote, urlsplit

import httpx

from src.config import (
    QDRANT_API_KEY,
    QDRANT_COLLECTION,
    QDRANT_SNAPSHOT_DIR,
    QDRANT_SNAPSHOT_MAX_BYTES,
    QDRANT_SNAPSHOT_TIMEOUT_SECONDS,
    QDRANT_URL,
)

SNAPSHOT_MANIFEST_SCHEMA = "qdrant-snapshot-manifest-v1"
SNAPSHOT_CONFIG_VERSION = "phase5-v1"
_SAFE_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,254}\Z")
_MANIFEST_FIELDS = frozenset(
    {
        "schema_version",
        "config_version",
        "created_at",
        "collection",
        "remote_snapshot_name",
        "snapshot_file",
        "snapshot_sha256",
        "snapshot_bytes",
    }
)


class SnapshotOperationError(RuntimeError):
    """Content-free snapshot validation or provider failure."""


class SnapshotTransport(Protocol):
    """Injectable Qdrant snapshot operations used by orchestration and tests."""

    def create_snapshot(self, collection: str) -> str:
        """Create a remote collection snapshot and return its safe name."""
        ...

    def list_snapshots(self, collection: str) -> tuple[Mapping[str, object], ...]:
        """Return sanitized remote snapshot metadata."""
        ...

    def download_snapshot(
        self,
        collection: str,
        snapshot_name: str,
        destination: BinaryIO,
        *,
        max_bytes: int,
    ) -> tuple[str, int]:
        """Stream one snapshot and return its hexadecimal hash and byte count."""
        ...

    def collection_exists(self, collection: str) -> bool:
        """Return whether the target collection already exists."""
        ...

    def restore_snapshot(
        self,
        collection: str,
        snapshot: BinaryIO,
        *,
        checksum: str,
    ) -> None:
        """Upload and restore a verified snapshot into a target collection."""
        ...


@dataclass(frozen=True)
class SnapshotManifest:
    """Content-free integrity record stored beside one downloaded snapshot."""

    schema_version: str
    config_version: str
    created_at: str
    collection: str
    remote_snapshot_name: str
    snapshot_file: str
    snapshot_sha256: str
    snapshot_bytes: int


class QdrantHttpSnapshotTransport:
    """Qdrant REST transport with bounded streaming and sanitized failures."""

    def __init__(
        self,
        url: str,
        *,
        api_key: str | None,
        timeout_seconds: float,
        client: httpx.Client | None = None,
        http_transport: httpx.BaseTransport | None = None,
    ) -> None:
        """Initialize a reusable HTTP client without making a request."""
        parsed = urlsplit(url)
        if parsed.scheme not in {"http", "https"} or not parsed.netloc:
            raise ValueError("Qdrant URL must be an absolute HTTP(S) URL.")
        if client is not None and http_transport is not None:
            raise ValueError("Configure only one injected HTTP test boundary.")
        headers = {"api-key": api_key} if api_key else None
        self._client = client or httpx.Client(
            base_url=url.rstrip("/"),
            headers=headers,
            timeout=timeout_seconds,
            follow_redirects=False,
            transport=http_transport,
        )

    def create_snapshot(self, collection: str) -> str:
        """Create one completed snapshot and return its validated name."""
        response = self._request(
            "POST",
            f"/collections/{_url_name(collection)}/snapshots",
            params={"wait": "true"},
        )
        result = _response_result(response)
        if not isinstance(result, Mapping) or not isinstance(result.get("name"), str):
            raise SnapshotOperationError("Qdrant snapshot response is invalid.")
        return _validated_name(result["name"], field="snapshot name")

    def list_snapshots(self, collection: str) -> tuple[Mapping[str, object], ...]:
        """List only bounded non-content snapshot metadata."""
        result = _response_result(
            self._request(
                "GET",
                f"/collections/{_url_name(collection)}/snapshots",
            )
        )
        if not isinstance(result, Sequence) or isinstance(result, (str, bytes)):
            raise SnapshotOperationError("Qdrant snapshot list is invalid.")
        sanitized = []
        for item in result:
            if not isinstance(item, Mapping):
                raise SnapshotOperationError("Qdrant snapshot list is invalid.")
            name = item.get("name")
            size = item.get("size")
            created_at = item.get("creation_time")
            if not isinstance(name, str) or isinstance(size, bool) or not isinstance(
                size,
                int,
            ):
                raise SnapshotOperationError("Qdrant snapshot metadata is invalid.")
            sanitized.append(
                {
                    "name": _validated_name(name, field="snapshot name"),
                    "size": size,
                    "creation_time": created_at if isinstance(created_at, str) else None,
                }
            )
        return tuple(sorted(sanitized, key=lambda item: str(item["name"])))

    def download_snapshot(
        self,
        collection: str,
        snapshot_name: str,
        destination: BinaryIO,
        *,
        max_bytes: int,
    ) -> tuple[str, int]:
        """Stream a remote snapshot through a size and integrity boundary."""
        if max_bytes <= 0:
            raise ValueError("Snapshot size limit must be greater than zero.")
        digest = hashlib.sha256()
        total = 0
        try:
            with self._client.stream(
                "GET",
                f"/collections/{_url_name(collection)}/snapshots/"
                f"{_url_name(snapshot_name)}",
            ) as response:
                if response.status_code != 200:
                    raise SnapshotOperationError("Qdrant snapshot download failed.")
                for chunk in response.iter_bytes(chunk_size=1024 * 1024):
                    total += len(chunk)
                    if total > max_bytes:
                        raise SnapshotOperationError(
                            "Qdrant snapshot exceeds the configured size limit."
                        )
                    digest.update(chunk)
                    destination.write(chunk)
        except SnapshotOperationError:
            raise
        except (httpx.HTTPError, OSError) as exc:
            raise SnapshotOperationError("Qdrant snapshot download failed.") from exc
        if total == 0:
            raise SnapshotOperationError("Qdrant snapshot download was empty.")
        return digest.hexdigest(), total

    def collection_exists(self, collection: str) -> bool:
        """Check target existence without reflecting provider response content."""
        try:
            response = self._client.get(f"/collections/{_url_name(collection)}")
        except httpx.HTTPError as exc:
            raise SnapshotOperationError("Qdrant collection check failed.") from exc
        if response.status_code == 404:
            return False
        if response.status_code != 200:
            raise SnapshotOperationError("Qdrant collection check failed.")
        return True

    def restore_snapshot(
        self,
        collection: str,
        snapshot: BinaryIO,
        *,
        checksum: str,
    ) -> None:
        """Upload a verified snapshot and wait for Qdrant recovery completion."""
        response = self._request(
            "POST",
            f"/collections/{_url_name(collection)}/snapshots/upload",
            params={
                "wait": "true",
                "priority": "snapshot",
                "checksum": checksum,
            },
            files={"snapshot": ("snapshot", snapshot, "application/octet-stream")},
        )
        result = _response_result(response)
        if result is not True:
            raise SnapshotOperationError("Qdrant snapshot restore was not confirmed.")

    def _request(self, method: str, path: str, **kwargs: object) -> httpx.Response:
        """Execute one request and collapse raw provider errors."""
        try:
            response = self._client.request(method, path, **kwargs)
        except httpx.HTTPError as exc:
            raise SnapshotOperationError("Qdrant snapshot operation failed.") from exc
        if not 200 <= response.status_code < 300:
            raise SnapshotOperationError("Qdrant snapshot operation failed.")
        return response


def create_backup(
    transport: SnapshotTransport,
    *,
    collection: str,
    output_dir: Path,
    max_bytes: int,
    clock: Callable[[], datetime] = lambda: datetime.now(timezone.utc),
) -> Path:
    """Create, download and atomically manifest one collection snapshot."""
    collection = _validated_name(collection, field="collection")
    root = output_dir.resolve()
    root.mkdir(parents=True, exist_ok=True, mode=0o700)
    os.chmod(root, 0o700)
    snapshot_name = transport.create_snapshot(collection)
    timestamp = clock()
    if timestamp.tzinfo is None or timestamp.utcoffset() is None:
        raise ValueError("Snapshot clock must return a timezone-aware timestamp.")
    timestamp = timestamp.astimezone(timezone.utc)
    prefix = timestamp.strftime("%Y%m%dT%H%M%SZ")
    snapshot_path = root / f"{collection}-{prefix}.snapshot"
    manifest_path = snapshot_path.with_suffix(".manifest.json")
    if snapshot_path.exists() or manifest_path.exists():
        raise SnapshotOperationError("Snapshot destination already exists.")
    descriptor, temporary_name = tempfile.mkstemp(
        prefix=".snapshot-",
        dir=root,
    )
    temporary_path = Path(temporary_name)
    try:
        with os.fdopen(descriptor, "w+b") as handle:
            digest, byte_count = transport.download_snapshot(
                collection,
                snapshot_name,
                handle,
                max_bytes=max_bytes,
            )
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary_path, snapshot_path)
        os.chmod(snapshot_path, 0o600)
        manifest = SnapshotManifest(
            schema_version=SNAPSHOT_MANIFEST_SCHEMA,
            config_version=SNAPSHOT_CONFIG_VERSION,
            created_at=timestamp.isoformat(),
            collection=collection,
            remote_snapshot_name=snapshot_name,
            snapshot_file=snapshot_path.name,
            snapshot_sha256=f"sha256:{digest}",
            snapshot_bytes=byte_count,
        )
        _write_manifest_atomic(manifest_path, manifest)
        return manifest_path
    except Exception:
        temporary_path.unlink(missing_ok=True)
        if not manifest_path.exists():
            snapshot_path.unlink(missing_ok=True)
        raise


def validate_backup(manifest_path: Path) -> tuple[SnapshotManifest, Path]:
    """Validate manifest schema, path containment, byte count and checksum."""
    if manifest_path.is_symlink():
        raise SnapshotOperationError("Snapshot manifest path is unsafe.")
    manifest_path = manifest_path.resolve(strict=True)
    try:
        raw = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise SnapshotOperationError("Snapshot manifest is unreadable.") from exc
    if not isinstance(raw, dict) or frozenset(raw) != _MANIFEST_FIELDS:
        raise SnapshotOperationError("Snapshot manifest schema is invalid.")
    try:
        manifest = SnapshotManifest(**raw)
        _validate_manifest(manifest)
    except (TypeError, ValueError) as exc:
        raise SnapshotOperationError("Snapshot manifest values are invalid.") from exc
    snapshot_candidate = manifest_path.parent / manifest.snapshot_file
    if snapshot_candidate.is_symlink():
        raise SnapshotOperationError("Snapshot path escapes its manifest directory.")
    snapshot_path = snapshot_candidate.resolve(strict=True)
    if snapshot_path.parent != manifest_path.parent:
        raise SnapshotOperationError("Snapshot path escapes its manifest directory.")
    digest, byte_count = _hash_file(snapshot_path)
    if (
        byte_count != manifest.snapshot_bytes
        or f"sha256:{digest}" != manifest.snapshot_sha256
    ):
        raise SnapshotOperationError("Snapshot integrity verification failed.")
    return manifest, snapshot_path


def restore_backup(
    transport: SnapshotTransport,
    *,
    manifest_path: Path,
    target_collection: str,
    execute: bool = False,
    confirmation: str | None = None,
    allow_existing_target: bool = False,
) -> SnapshotManifest:
    """Validate a backup and optionally restore after explicit target confirmation."""
    target = _validated_name(target_collection, field="target collection")
    manifest, snapshot_path = validate_backup(manifest_path)
    if not execute:
        return manifest
    if confirmation != target:
        raise SnapshotOperationError("Restore target confirmation does not match.")
    if target == manifest.collection:
        raise SnapshotOperationError("Restore must use a separate target collection.")
    if transport.collection_exists(target) and not allow_existing_target:
        raise SnapshotOperationError("Restore target collection already exists.")
    with snapshot_path.open("rb") as snapshot:
        transport.restore_snapshot(
            target,
            snapshot,
            checksum=manifest.snapshot_sha256.removeprefix("sha256:"),
        )
    return manifest


def _validate_manifest(manifest: SnapshotManifest) -> None:
    """Reject incompatible or ambiguous manifest values."""
    if (
        manifest.schema_version != SNAPSHOT_MANIFEST_SCHEMA
        or manifest.config_version != SNAPSHOT_CONFIG_VERSION
    ):
        raise ValueError("Unsupported snapshot manifest version.")
    _validated_name(manifest.collection, field="collection")
    _validated_name(manifest.remote_snapshot_name, field="snapshot name")
    if Path(manifest.snapshot_file).name != manifest.snapshot_file:
        raise ValueError("Snapshot file must be a base name.")
    if not re.fullmatch(r"sha256:[0-9a-f]{64}", manifest.snapshot_sha256):
        raise ValueError("Snapshot checksum is invalid.")
    if isinstance(manifest.snapshot_bytes, bool) or manifest.snapshot_bytes <= 0:
        raise ValueError("Snapshot byte count is invalid.")
    parsed = datetime.fromisoformat(manifest.created_at)
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise ValueError("Snapshot timestamp must include a timezone.")


def _write_manifest_atomic(path: Path, manifest: SnapshotManifest) -> None:
    """Persist one manifest atomically with owner-only permissions."""
    descriptor, temporary_name = tempfile.mkstemp(prefix=".manifest-", dir=path.parent)
    temporary_path = Path(temporary_name)
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
            json.dump(asdict(manifest), handle, indent=2, sort_keys=True)
            handle.write("\n")
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary_path, path)
        os.chmod(path, 0o600)
    except Exception:
        temporary_path.unlink(missing_ok=True)
        raise


def _hash_file(path: Path) -> tuple[str, int]:
    """Return SHA-256 and bytes for one regular non-symlink file."""
    if path.is_symlink() or not path.is_file():
        raise SnapshotOperationError("Snapshot file is unsafe or unavailable.")
    digest = hashlib.sha256()
    byte_count = 0
    try:
        with path.open("rb") as handle:
            for chunk in iter(lambda: handle.read(1024 * 1024), b""):
                byte_count += len(chunk)
                digest.update(chunk)
    except OSError as exc:
        raise SnapshotOperationError("Snapshot file is unreadable.") from exc
    return digest.hexdigest(), byte_count


def _validated_name(value: str, *, field: str) -> str:
    """Return a Qdrant identifier safe for paths, URLs and logs."""
    if not isinstance(value, str) or not _SAFE_NAME.fullmatch(value):
        raise ValueError(f"{field} contains unsupported characters.")
    return value


def _url_name(value: str) -> str:
    """Validate and URL-encode one Qdrant collection or snapshot name."""
    return quote(_validated_name(value, field="Qdrant name"), safe="")


def _response_result(response: httpx.Response) -> object:
    """Extract one successful Qdrant result without reflecting response content."""
    try:
        body = response.json()
    except ValueError as exc:
        raise SnapshotOperationError("Qdrant snapshot response is invalid.") from exc
    if not isinstance(body, Mapping) or "result" not in body:
        raise SnapshotOperationError("Qdrant snapshot response is invalid.")
    return body["result"]


def _build_parser() -> argparse.ArgumentParser:
    """Build the explicit snapshot operation CLI."""
    parser = argparse.ArgumentParser(description=__doc__)
    subparsers = parser.add_subparsers(dest="command", required=True)
    for command in ("create", "list"):
        operation = subparsers.add_parser(command)
        operation.add_argument("--collection", default=QDRANT_COLLECTION)
    create = subparsers.choices["create"]
    create.add_argument("--output-dir", type=Path, default=Path(QDRANT_SNAPSHOT_DIR))
    restore = subparsers.add_parser("restore")
    restore.add_argument("--manifest", type=Path, required=True)
    restore.add_argument("--target-collection", required=True)
    restore.add_argument("--execute-restore", action="store_true")
    restore.add_argument("--confirm-target")
    restore.add_argument("--allow-existing-target", action="store_true")
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    """Run one sanitized snapshot command and return a process exit code."""
    arguments = _build_parser().parse_args(argv)
    transport = QdrantHttpSnapshotTransport(
        QDRANT_URL,
        api_key=QDRANT_API_KEY,
        timeout_seconds=QDRANT_SNAPSHOT_TIMEOUT_SECONDS,
    )
    try:
        if arguments.command == "create":
            manifest = create_backup(
                transport,
                collection=arguments.collection,
                output_dir=arguments.output_dir,
                max_bytes=QDRANT_SNAPSHOT_MAX_BYTES,
            )
            output = {"status": "created", "manifest": manifest.name}
        elif arguments.command == "list":
            output = {
                "status": "ok",
                "snapshots": transport.list_snapshots(arguments.collection),
            }
        else:
            manifest = restore_backup(
                transport,
                manifest_path=arguments.manifest,
                target_collection=arguments.target_collection,
                execute=arguments.execute_restore,
                confirmation=arguments.confirm_target,
                allow_existing_target=arguments.allow_existing_target,
            )
            output = {
                "status": "restored" if arguments.execute_restore else "validated",
                "collection": manifest.collection,
                "target_collection": arguments.target_collection,
            }
    except (OSError, ValueError, SnapshotOperationError):
        print("Snapshot operation failed; inspect configuration and runbook.", file=sys.stderr)
        return 1
    print(json.dumps(output, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
