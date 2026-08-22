"""Verify that the effective runtime matches the approved Track A profile.

The check is provider-free and compares only an explicit non-secret allowlist.
It is intended for CI, deployment readiness, and local configuration diagnosis;
it never mutates ``.env`` or the immutable release evidence.
"""

from __future__ import annotations

import hashlib
import json
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Mapping

from src.config import (
    CANDIDATE_K,
    HYBRID_MIN_COSINE,
    MAX_CONTEXT_CHARS,
    RETRIEVAL_PROFILE,
    RERANKER_BATCH_SIZE,
    RERANKER_ENABLED,
    RERANKER_FAILURE_POLICY,
    RERANKER_FALLBACK_ENABLED,
    RERANKER_FALLBACK_MIN_SCORE,
    RERANKER_FALLBACK_MODEL,
    RERANKER_FALLBACK_MODEL_REVISION,
    RERANKER_MAX_LENGTH,
    RERANKER_MIN_SCORE,
    RERANKER_MODEL,
    RERANKER_MODEL_REVISION,
    RERANKER_SECONDARY_POLICY,
    RERANKER_TIMEOUT_SECONDS,
    SEARCH_MODE,
    TOP_K,
)

PROJECT_ROOT = Path(__file__).resolve().parents[2]
APPROVED_PROFILE_ID = "track_a_balanced_v2"
APPROVED_PROFILE_PATH = (
    PROJECT_ROOT
    / "src"
    / "evaluation"
    / "configs"
    / f"{APPROVED_PROFILE_ID}.json"
)
# Frozen by Track A Closure Report v3 and Product Approval v1. The profile is
# outside the release-artifact subtree, so deployment verification checks its
# reviewed content identity explicitly.
APPROVED_PROFILE_SHA256 = (
    "6b20bd96d0bc8810aeab318053e2e63d44c16f22cdc0166e5485d44c30053579"
)
_MAX_PROFILE_BYTES = 64 * 1024
_RUNTIME_TO_PROFILE_FIELDS = (
    ("retrieval_profile", "profile_id"),
    ("search_mode", "search_mode"),
    ("candidate_k", "candidate_k"),
    ("top_k", "top_k"),
    ("hybrid_min_cosine", "hybrid_min_cosine"),
    ("reranker_enabled", "reranker_enabled"),
    ("reranker_model", "reranker_model"),
    ("reranker_model_revision", "reranker_model_revision"),
    ("reranker_min_score", "reranker_min_score"),
    ("reranker_batch_size", "reranker_batch_size"),
    ("reranker_max_length", "reranker_max_length"),
    ("reranker_timeout_seconds", "reranker_timeout_seconds"),
    ("reranker_failure_policy", "reranker_failure_policy"),
    ("secondary_enabled", "secondary_enabled"),
    ("secondary_model", "secondary_model"),
    ("secondary_model_revision", "secondary_model_revision"),
    ("secondary_min_score", "secondary_min_score"),
    ("secondary_policy", "secondary_policy"),
    ("max_context_chars", "max_context_chars"),
)


@dataclass(frozen=True)
class ProfileMismatch:
    """One non-secret runtime value that differs from approved evidence."""

    setting: str
    expected: object
    actual: object


class ApprovedRuntimeMismatch(ValueError):
    """Raised when effective Track A settings differ from the approved profile."""

    def __init__(self, mismatches: tuple[ProfileMismatch, ...]) -> None:
        self.mismatches = mismatches
        settings = ", ".join(mismatch.setting for mismatch in mismatches)
        super().__init__(
            "Effective runtime differs from approved Track A settings: "
            f"{settings}."
        )


def _reject_duplicate_keys(
    pairs: list[tuple[str, object]],
) -> dict[str, object]:
    """Reject ambiguous JSON rather than silently retaining the last key."""
    output: dict[str, object] = {}
    for key, value in pairs:
        if key in output:
            raise ValueError(f"Approved profile repeats JSON key {key!r}.")
        output[key] = value
    return output


def _sha256(path: Path) -> str:
    """Return a streaming SHA-256 digest for one profile file."""
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def load_approved_profile(
    path: Path = APPROVED_PROFILE_PATH,
) -> dict[str, object]:
    """Load the exact profile identity authorized by Track A closure.

    Args:
        path: Profile document to verify and load.

    Returns:
        The validated profile JSON object.

    Raises:
        FileNotFoundError: If the approved profile is absent.
        ValueError: If size, hash, JSON shape, or profile identity differs.
    """
    if path.stat().st_size > _MAX_PROFILE_BYTES:
        raise ValueError("Approved Track A profile exceeds the safe size limit.")
    if _sha256(path) != APPROVED_PROFILE_SHA256:
        raise ValueError("Approved Track A profile SHA-256 does not match closure.")
    payload = json.loads(
        path.read_text(encoding="utf-8"),
        object_pairs_hook=_reject_duplicate_keys,
    )
    if not isinstance(payload, dict):
        raise ValueError("Approved Track A profile must be a JSON object.")
    if payload.get("profile_id") != APPROVED_PROFILE_ID:
        raise ValueError("Approved Track A profile ID does not match closure.")
    missing = sorted(
        profile_field
        for _, profile_field in _RUNTIME_TO_PROFILE_FIELDS
        if profile_field not in payload
    )
    if missing:
        raise ValueError(f"Approved Track A profile is missing fields: {missing}.")
    return payload


def approved_runtime_settings(
    profile: Mapping[str, object],
) -> dict[str, object]:
    """Project the approved document onto the runtime verification allowlist.

    Args:
        profile: Validated approved profile document.

    Returns:
        Runtime setting names mapped to their approved values.
    """
    return {
        runtime_field: profile[profile_field]
        for runtime_field, profile_field in _RUNTIME_TO_PROFILE_FIELDS
    }


def effective_runtime_settings() -> dict[str, object]:
    """Return effective non-secret settings that define Track A behavior."""
    return {
        "retrieval_profile": RETRIEVAL_PROFILE,
        "search_mode": SEARCH_MODE,
        "candidate_k": CANDIDATE_K,
        "top_k": TOP_K,
        "hybrid_min_cosine": HYBRID_MIN_COSINE,
        "reranker_enabled": RERANKER_ENABLED,
        "reranker_model": RERANKER_MODEL,
        "reranker_model_revision": RERANKER_MODEL_REVISION,
        "reranker_min_score": RERANKER_MIN_SCORE,
        "reranker_batch_size": RERANKER_BATCH_SIZE,
        "reranker_max_length": RERANKER_MAX_LENGTH,
        "reranker_timeout_seconds": RERANKER_TIMEOUT_SECONDS,
        "reranker_failure_policy": RERANKER_FAILURE_POLICY,
        "secondary_enabled": RERANKER_FALLBACK_ENABLED,
        "secondary_model": RERANKER_FALLBACK_MODEL,
        "secondary_model_revision": RERANKER_FALLBACK_MODEL_REVISION,
        "secondary_min_score": RERANKER_FALLBACK_MIN_SCORE,
        "secondary_policy": RERANKER_SECONDARY_POLICY,
        "max_context_chars": MAX_CONTEXT_CHARS,
    }


def find_profile_mismatches(
    expected: Mapping[str, object],
    actual: Mapping[str, object],
) -> tuple[ProfileMismatch, ...]:
    """Compare an effective snapshot with the approved allowlist.

    Args:
        expected: Approved non-secret runtime settings.
        actual: Effective non-secret runtime settings.

    Returns:
        Deterministically ordered mismatches.
    """
    return tuple(
        ProfileMismatch(
            setting=setting,
            expected=expected_value,
            actual=actual.get(setting),
        )
        for setting, expected_value in expected.items()
        if actual.get(setting) != expected_value
    )


def verify_approved_runtime(
    *,
    profile_path: Path = APPROVED_PROFILE_PATH,
    effective: Mapping[str, object] | None = None,
) -> dict[str, object]:
    """Fail when the effective runtime is not the approved Track A profile.

    Args:
        profile_path: Reviewed profile document to validate.
        effective: Optional injected snapshot for deterministic tests.

    Returns:
        The approved runtime settings after successful verification.

    Raises:
        ApprovedRuntimeMismatch: If one or more allowlisted settings drift.
        OSError: If the profile cannot be read.
        ValueError: If the approved profile identity is invalid.
    """
    expected = approved_runtime_settings(load_approved_profile(profile_path))
    actual = effective_runtime_settings() if effective is None else dict(effective)
    mismatches = find_profile_mismatches(expected, actual)
    if mismatches:
        raise ApprovedRuntimeMismatch(mismatches)
    return expected


def main() -> int:
    """Run provider-free Track A runtime verification for CI or deployment."""
    try:
        verify_approved_runtime()
    except ApprovedRuntimeMismatch as exc:
        print(str(exc), file=sys.stderr)
        print(
            "Activate RETRIEVAL_PROFILE=track_a_balanced_v2 and remove "
            "conflicting per-setting overrides.",
            file=sys.stderr,
        )
        return 1
    except (OSError, ValueError) as exc:
        print(
            f"Approved Track A profile verification failed: {exc}",
            file=sys.stderr,
        )
        return 2
    print(
        "Approved Track A runtime verified: "
        f"{APPROVED_PROFILE_ID} ({APPROVED_PROFILE_SHA256})."
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
