"""Fail-closed validation for Enterprise production release readiness."""

from __future__ import annotations

import argparse
import json
import re
import sys
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlsplit

READINESS_SCHEMA_VERSION = "enterprise-phase5-readiness-v1"
DEFAULT_READINESS_PATH = Path("docs/operations/PHASE5_RELEASE_READINESS.json")
DEFAULT_DEPLOYMENT_ROOT = Path("deploy/kubernetes/base")

_MAX_RECORD_BYTES = 256 * 1024
_MAX_DEPLOYMENT_FILE_BYTES = 2 * 1024 * 1024
_SAFE_RELEASE_CANDIDATE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,127}\Z")
_ALLOWED_CHECK_STATUSES = frozenset(
    {
        "passed",
        "implemented_local",
        "pending_environment",
        "pending_owner",
        "pending_owner_and_environment",
        "deferred",
        "failed",
    }
)
_REQUIRED_CHECK_IDS = frozenset(
    {
        "code-tests",
        "oidc-live",
        "tls-network",
        "secret-manager-rotation",
        "backup-restore-rpo-rto",
        "pdpa-ropa-retention",
        "sbom-vulnerability-local",
        "image-scan-sign-attest",
        "phase4-observability-code",
        "phase4-live-stack",
        "representative-load-failure",
    }
)
_PLACEHOLDER_PATTERNS = (
    ("EXAMPLE_DOMAIN", re.compile(r"\bexample\.invalid\b", re.IGNORECASE)),
    ("EXAMPLE_IMAGE", re.compile(r"\bghcr\.io/example/", re.IGNORECASE)),
    ("ZERO_IMAGE_DIGEST", re.compile(r"@sha256:0{64}\b")),
)


class ReadinessValidationError(ValueError):
    """Content-free malformed readiness or deployment evidence failure."""


class ProductionReleaseBlocked(RuntimeError):
    """Raised when validated evidence does not permit a production release."""


@dataclass(frozen=True)
class ReadinessCheck:
    """One owner-bound production release gate."""

    check_id: str
    status: str
    owner: str
    evidence: tuple[str, ...] = ()


@dataclass(frozen=True)
class ReleaseReadiness:
    """Validated machine-readable production release decision."""

    schema_version: str
    release_candidate: str
    overall_status: str
    checks: tuple[ReadinessCheck, ...]
    production_release_allowed: bool

    @property
    def blocking_check_count(self) -> int:
        """Return how many required checks are not backed by passing evidence."""
        return sum(check.status != "passed" for check in self.checks)


@dataclass(frozen=True)
class DeploymentFinding:
    """Content-free unresolved placeholder finding."""

    path: str
    code: str


def load_release_readiness(path: Path) -> ReleaseReadiness:
    """Load and strictly validate one release-readiness record.

    Args:
        path: JSON record path. Symbolic links and oversized files are rejected.

    Returns:
        Immutable validated release-readiness state.

    Raises:
        ReadinessValidationError: If the record is missing, malformed or inconsistent.
    """
    try:
        if path.is_symlink() or not path.is_file():
            raise ReadinessValidationError("Release-readiness record is unavailable.")
        if path.stat().st_size > _MAX_RECORD_BYTES:
            raise ReadinessValidationError("Release-readiness record is too large.")
        raw = json.loads(
            path.read_text(encoding="utf-8"),
            object_pairs_hook=_reject_duplicate_keys,
        )
    except ReadinessValidationError:
        raise
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ReadinessValidationError(
            "Release-readiness record is unreadable."
        ) from exc
    if not isinstance(raw, Mapping) or frozenset(raw) != {
        "schema_version",
        "release_candidate",
        "overall_status",
        "checks",
        "production_release_allowed",
    }:
        raise ReadinessValidationError("Release-readiness schema is invalid.")
    schema_version = raw["schema_version"]
    release_candidate = raw["release_candidate"]
    overall_status = raw["overall_status"]
    release_allowed = raw["production_release_allowed"]
    if schema_version != READINESS_SCHEMA_VERSION:
        raise ReadinessValidationError("Release-readiness version is unsupported.")
    if not isinstance(release_candidate, str) or not _SAFE_RELEASE_CANDIDATE.fullmatch(
        release_candidate
    ):
        raise ReadinessValidationError("Release-candidate identity is invalid.")
    if overall_status not in {"ready", "environment_gates_pending", "blocked"}:
        raise ReadinessValidationError("Release-readiness overall status is invalid.")
    if not isinstance(release_allowed, bool):
        raise ReadinessValidationError("Production release decision must be Boolean.")
    checks = _load_checks(raw["checks"])
    expected_status = _derived_overall_status(checks)
    expected_release_allowed = expected_status == "ready"
    if overall_status != expected_status or release_allowed != expected_release_allowed:
        raise ReadinessValidationError(
            "Production release decision is inconsistent with required checks."
        )
    return ReleaseReadiness(
        schema_version=schema_version,
        release_candidate=release_candidate,
        overall_status=overall_status,
        checks=checks,
        production_release_allowed=release_allowed,
    )


def scan_deployment_placeholders(root: Path) -> tuple[DeploymentFinding, ...]:
    """Scan bounded deployment text files for unresolved production placeholders.

    Args:
        root: Deployment directory that must be a real, non-symlink directory.

    Returns:
        Stable content-free finding codes and relative paths.

    Raises:
        ReadinessValidationError: If the deployment tree cannot be inspected safely.
    """
    try:
        if root.is_symlink() or not root.is_dir():
            raise ReadinessValidationError(
                "Deployment evidence directory is unavailable."
            )
        resolved_root = root.resolve(strict=True)
        candidates = sorted(
            path
            for path in resolved_root.rglob("*")
            if path.suffix.casefold() in {".json", ".yaml", ".yml"}
        )
        findings: list[DeploymentFinding] = []
        for path in candidates:
            if path.is_symlink() or not path.is_file():
                raise ReadinessValidationError("Deployment evidence path is unsafe.")
            if path.stat().st_size > _MAX_DEPLOYMENT_FILE_BYTES:
                raise ReadinessValidationError("Deployment evidence file is too large.")
            text = path.read_text(encoding="utf-8")
            relative_path = path.relative_to(resolved_root).as_posix()
            findings.extend(
                DeploymentFinding(path=relative_path, code=code)
                for code, pattern in _PLACEHOLDER_PATTERNS
                if pattern.search(text)
            )
    except ReadinessValidationError:
        raise
    except (OSError, UnicodeDecodeError) as exc:
        raise ReadinessValidationError(
            "Deployment evidence could not be inspected."
        ) from exc
    return tuple(sorted(findings, key=lambda finding: (finding.path, finding.code)))


def require_production_ready(
    readiness: ReleaseReadiness,
    *,
    deployment_root: Path,
) -> None:
    """Require passing evidence and a placeholder-free production deployment.

    Args:
        readiness: Strictly validated release-readiness decision.
        deployment_root: Rendered or environment-specific deployment evidence.

    Raises:
        ProductionReleaseBlocked: If any required gate or placeholder remains.
        ReadinessValidationError: If deployment evidence cannot be inspected safely.
    """
    if not readiness.production_release_allowed or readiness.blocking_check_count:
        raise ProductionReleaseBlocked("Production release gates are incomplete.")
    if scan_deployment_placeholders(deployment_root):
        raise ProductionReleaseBlocked(
            "Production deployment contains unresolved placeholders."
        )


def _reject_duplicate_keys(pairs: list[tuple[str, object]]) -> dict[str, object]:
    """Build one JSON object while rejecting ambiguous duplicate keys."""
    result: dict[str, object] = {}
    for key, value in pairs:
        if key in result:
            raise ReadinessValidationError("Release-readiness JSON has duplicate keys.")
        result[key] = value
    return result


def _load_checks(value: object) -> tuple[ReadinessCheck, ...]:
    """Validate the exact required check set and owner/evidence bounds."""
    if not isinstance(value, list):
        raise ReadinessValidationError("Release-readiness checks must be a list.")
    checks: list[ReadinessCheck] = []
    for item in value:
        if not isinstance(item, Mapping) or not frozenset(item) <= {
            "id",
            "status",
            "owner",
            "evidence",
        } or not {"id", "status", "owner"} <= frozenset(item):
            raise ReadinessValidationError("Release-readiness check schema is invalid.")
        check_id = item["id"]
        status = item["status"]
        owner = item["owner"]
        if not isinstance(check_id, str) or check_id not in _REQUIRED_CHECK_IDS:
            raise ReadinessValidationError("Release-readiness check ID is unknown.")
        if not isinstance(status, str) or status not in _ALLOWED_CHECK_STATUSES:
            raise ReadinessValidationError("Release-readiness check status is invalid.")
        if not isinstance(owner, str) or not _bounded_text(owner, maximum=256):
            raise ReadinessValidationError("Release-readiness check owner is invalid.")
        evidence = _load_evidence(item.get("evidence", []))
        if status == "passed" and not evidence:
            raise ReadinessValidationError(
                "Passing release-readiness checks require evidence."
            )
        checks.append(
            ReadinessCheck(
                check_id=check_id,
                status=status,
                owner=owner,
                evidence=evidence,
            )
        )
    check_ids = [check.check_id for check in checks]
    if len(check_ids) != len(set(check_ids)) or set(check_ids) != _REQUIRED_CHECK_IDS:
        raise ReadinessValidationError(
            "Release-readiness record must contain every required check exactly once."
        )
    return tuple(sorted(checks, key=lambda check: check.check_id))


def _load_evidence(value: object) -> tuple[str, ...]:
    """Return unique bounded evidence references without dereferencing them."""
    if not isinstance(value, list) or len(value) > 64:
        raise ReadinessValidationError("Release-readiness evidence is invalid.")
    if any(
        not isinstance(item, str) or not _safe_evidence_reference(item)
        for item in value
    ):
        raise ReadinessValidationError("Release-readiness evidence is invalid.")
    if len(value) != len(set(value)):
        raise ReadinessValidationError("Release-readiness evidence is duplicated.")
    return tuple(value)


def _safe_evidence_reference(value: str) -> bool:
    """Accept one credential-free HTTPS URL or traversal-free repository path."""
    if not _bounded_text(value, maximum=1_024):
        return False
    parsed = urlsplit(value)
    if parsed.scheme:
        return (
            parsed.scheme == "https"
            and parsed.hostname is not None
            and parsed.username is None
            and parsed.password is None
            and not parsed.query
            and not parsed.fragment
        )
    segments = value.split("/")
    return (
        not value.startswith("/")
        and "\\" not in value
        and all(segment not in {"", ".", ".."} for segment in segments)
    )


def _bounded_text(value: str, *, maximum: int) -> bool:
    """Return whether text is trimmed, bounded and free of control characters."""
    return (
        bool(value)
        and value == value.strip()
        and len(value) <= maximum
        and not any(ord(character) < 32 or ord(character) == 127 for character in value)
    )


def _derived_overall_status(checks: tuple[ReadinessCheck, ...]) -> str:
    """Derive the only allowed overall decision from individual check states."""
    statuses = {check.status for check in checks}
    if statuses == {"passed"}:
        return "ready"
    if "failed" in statuses:
        return "blocked"
    return "environment_gates_pending"


def _build_parser() -> argparse.ArgumentParser:
    """Build the bounded release-readiness command-line interface."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--record", type=Path, default=DEFAULT_READINESS_PATH)
    parser.add_argument(
        "--deployment-root",
        type=Path,
        default=DEFAULT_DEPLOYMENT_ROOT,
    )
    parser.add_argument("--require-ready", action="store_true")
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    """Validate readiness and optionally enforce the production admission gate."""
    arguments = _build_parser().parse_args(argv)
    try:
        readiness = load_release_readiness(arguments.record)
        if arguments.require_ready:
            require_production_ready(
                readiness,
                deployment_root=arguments.deployment_root,
            )
    except ProductionReleaseBlocked:
        print("Production release is blocked by incomplete gates.", file=sys.stderr)
        return 1
    except ReadinessValidationError:
        print("Release-readiness evidence is invalid.", file=sys.stderr)
        return 2
    print(
        json.dumps(
            {
                "blocking_check_count": readiness.blocking_check_count,
                "production_release_allowed": readiness.production_release_allowed,
                "release_candidate": readiness.release_candidate,
                "status": readiness.overall_status,
            },
            sort_keys=True,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
