"""Shared contracts and security controls for Track A R3 evidence.

Published evidence is intentionally metadata-only. Raw evaluation queries,
answers, prompts, snippets, document bodies, credentials, and provider error
messages must remain outside versioned artifacts.
"""

from __future__ import annotations

import hashlib
import json
import math
import os
import platform
import re
import stat
import subprocess
import tempfile
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import cast

from src.config import (
    CANDIDATE_K,
    HYBRID_MIN_COSINE,
    MAX_CONTEXT_CHARS,
    RERANKER_BATCH_SIZE,
    RERANKER_ENABLED,
    RERANKER_FAILURE_POLICY,
    RERANKER_FALLBACK_ENABLED,
    RERANKER_FALLBACK_MIN_SCORE,
    RERANKER_MIN_SCORE,
    RERANKER_TIMEOUT_SECONDS,
    SEARCH_MODE,
    TOP_K,
)
from src.evaluation.artifact_paths import (
    PROJECT_ROOT,
    TRACK_A_RELEASE_ROOT,
    logical_project_path,
    track_a_release_artifact,
)
from src.evaluation.baseline_dataset import DATASET_PATH, file_sha256
from src.evaluation.run_baseline import corpus_snapshot

R3_DATASET_CASE_COUNT = 40
R1_RESULTS_PATH = track_a_release_artifact(
    "track_a_pre_upgrade_baseline_v2.json"
)


@dataclass(frozen=True)
class TrackAR3EvidenceSpec:
    """Immutable identities and paths for one complete R3 evidence version."""

    evidence_version: str
    metric_version: str
    profile_path: Path
    profile_schema_version: str
    profile_id: str
    ablation_schema_version: str
    answer_schema_version: str
    performance_schema_version: str
    private_review_schema_version: str
    ablation_json_path: Path
    ablation_markdown_path: Path
    answer_json_path: Path
    answer_markdown_path: Path
    performance_json_path: Path
    performance_markdown_path: Path
    private_review_path: Path

    def __post_init__(self) -> None:
        if not re.fullmatch(r"v[1-9]\d*", self.evidence_version):
            raise ValueError("R3 evidence_version must use the form vN.")
        published_paths = (
            self.ablation_json_path,
            self.ablation_markdown_path,
            self.answer_json_path,
            self.answer_markdown_path,
            self.performance_json_path,
            self.performance_markdown_path,
        )
        if len(set(published_paths)) != len(published_paths):
            raise ValueError("R3 published evidence paths must be unique.")
        if any(path.parent != TRACK_A_RELEASE_ROOT for path in published_paths):
            raise ValueError(
                "R3 published evidence must stay in the Track A release archive."
            )
        cache_root = (PROJECT_ROOT / ".cache").resolve()
        review_parent = self.private_review_path.parent.resolve()
        if cache_root != review_parent and cache_root not in review_parent.parents:
            raise ValueError("R3 private review evidence must stay under .cache.")

    @property
    def version_number(self) -> int:
        """Return the numeric evidence generation for feature routing."""
        return int(self.evidence_version[1:])


R3_V2_SPEC = TrackAR3EvidenceSpec(
    evidence_version="v2",
    metric_version="track-a-r3-metrics-v1",
    profile_path=(
        PROJECT_ROOT
        / "src/evaluation/configs/track_a_balanced_v1.json"
    ),
    profile_schema_version="track-a-runtime-profile-v1",
    profile_id="track_a_balanced_v1",
    ablation_schema_version="track-a-r3-ablation-v2",
    answer_schema_version="track-a-r3-answer-evaluation-v2",
    performance_schema_version="track-a-r3-performance-v2",
    private_review_schema_version="track-a-r3-human-review-v1",
    ablation_json_path=track_a_release_artifact(
        "track_a_ablation_results_v2.json"
    ),
    ablation_markdown_path=track_a_release_artifact(
        "track_a_ablation_results_v2.md"
    ),
    answer_json_path=track_a_release_artifact("track_a_answer_results_v2.json"),
    answer_markdown_path=track_a_release_artifact("track_a_answer_results_v2.md"),
    performance_json_path=track_a_release_artifact(
        "track_a_performance_results_v2.json"
    ),
    performance_markdown_path=track_a_release_artifact(
        "track_a_performance_results_v2.md"
    ),
    private_review_path=(
        PROJECT_ROOT / ".cache/track-a-r3-human-review-v1.json"
    ),
)
R3_V3_SPEC = TrackAR3EvidenceSpec(
    evidence_version="v3",
    metric_version="track-a-r3-metrics-v2",
    profile_path=(
        PROJECT_ROOT
        / "src/evaluation/configs/track_a_balanced_v2.json"
    ),
    profile_schema_version="track-a-runtime-profile-v2",
    profile_id="track_a_balanced_v2",
    ablation_schema_version="track-a-r3-ablation-v3",
    answer_schema_version="track-a-r3-answer-evaluation-v3",
    performance_schema_version="track-a-r3-performance-v3",
    private_review_schema_version="track-a-r3-human-review-v2",
    ablation_json_path=track_a_release_artifact(
        "track_a_ablation_results_v3.json"
    ),
    ablation_markdown_path=track_a_release_artifact(
        "track_a_ablation_results_v3.md"
    ),
    answer_json_path=track_a_release_artifact("track_a_answer_results_v3.json"),
    answer_markdown_path=track_a_release_artifact("track_a_answer_results_v3.md"),
    performance_json_path=track_a_release_artifact(
        "track_a_performance_results_v3.json"
    ),
    performance_markdown_path=track_a_release_artifact(
        "track_a_performance_results_v3.md"
    ),
    private_review_path=(
        PROJECT_ROOT / ".cache/track-a-r3-human-review-v2.json"
    ),
)
R3_V4_SPEC = TrackAR3EvidenceSpec(
    evidence_version="v4",
    metric_version="track-a-r3-metrics-v3",
    profile_path=(
        PROJECT_ROOT
        / "src/evaluation/configs/track_a_balanced_v2.json"
    ),
    profile_schema_version="track-a-runtime-profile-v2",
    profile_id="track_a_balanced_v2",
    ablation_schema_version="track-a-r3-ablation-v4",
    answer_schema_version="track-a-r3-answer-evaluation-v4",
    performance_schema_version="track-a-r3-performance-v4",
    private_review_schema_version="track-a-r3-human-review-v3",
    ablation_json_path=track_a_release_artifact(
        "track_a_ablation_results_v4.json"
    ),
    ablation_markdown_path=track_a_release_artifact(
        "track_a_ablation_results_v4.md"
    ),
    answer_json_path=track_a_release_artifact("track_a_answer_results_v4.json"),
    answer_markdown_path=track_a_release_artifact("track_a_answer_results_v4.md"),
    performance_json_path=track_a_release_artifact(
        "track_a_performance_results_v4.json"
    ),
    performance_markdown_path=track_a_release_artifact(
        "track_a_performance_results_v4.md"
    ),
    private_review_path=(
        PROJECT_ROOT / ".cache/track-a-r3-human-review-v3.json"
    ),
)
R3_V5_SPEC = TrackAR3EvidenceSpec(
    evidence_version="v5",
    metric_version="track-a-r3-metrics-v4",
    profile_path=(
        PROJECT_ROOT
        / "src/evaluation/configs/track_a_balanced_v2.json"
    ),
    profile_schema_version="track-a-runtime-profile-v2",
    profile_id="track_a_balanced_v2",
    ablation_schema_version="track-a-r3-ablation-v5",
    answer_schema_version="track-a-r3-answer-evaluation-v5",
    performance_schema_version="track-a-r3-performance-v5",
    private_review_schema_version="track-a-r3-human-review-v4",
    ablation_json_path=track_a_release_artifact(
        "track_a_ablation_results_v5.json"
    ),
    ablation_markdown_path=track_a_release_artifact(
        "track_a_ablation_results_v5.md"
    ),
    answer_json_path=track_a_release_artifact("track_a_answer_results_v5.json"),
    answer_markdown_path=track_a_release_artifact("track_a_answer_results_v5.md"),
    performance_json_path=track_a_release_artifact(
        "track_a_performance_results_v5.json"
    ),
    performance_markdown_path=track_a_release_artifact(
        "track_a_performance_results_v5.md"
    ),
    private_review_path=(
        PROJECT_ROOT / ".cache/track-a-r3-human-review-v4.json"
    ),
)
R3_EVIDENCE_SPECS = {
    R3_V2_SPEC.evidence_version: R3_V2_SPEC,
    R3_V3_SPEC.evidence_version: R3_V3_SPEC,
    R3_V4_SPEC.evidence_version: R3_V4_SPEC,
    R3_V5_SPEC.evidence_version: R3_V5_SPEC,
}

# Backwards-compatible aliases for existing imports and historical tests.
PROFILE_PATH = R3_V2_SPEC.profile_path
R3_METRIC_VERSION = R3_V2_SPEC.metric_version

_MAX_JSON_BYTES = 8_000_000
_SECRET_PATTERN = re.compile(
    r"\b(?:sk-|gho_|github_pat_)[A-Za-z0-9_-]{8,}\b"
)
_FORBIDDEN_PUBLISHED_FIELDS = frozenset(
    {
        "access_token",
        "answer",
        "api_key",
        "document_body",
        "openai_api_key",
        "password",
        "prompt",
        "query",
        "raw_environment",
        "raw_exception",
        "refresh_token",
        "secret",
        "snippet",
        "snippets",
        "token",
    }
)
_PROFILE_FIELDS_V1 = frozenset(
    {
        "schema_version",
        "profile_id",
        "search_mode",
        "candidate_k",
        "top_k",
        "hybrid_min_cosine",
        "reranker_enabled",
        "reranker_min_score",
        "reranker_batch_size",
        "reranker_timeout_seconds",
        "reranker_failure_policy",
        "secondary_enabled",
        "secondary_min_score",
        "max_context_chars",
    }
)
_PROFILE_FIELDS_V2 = frozenset(
    {
        *_PROFILE_FIELDS_V1,
        "reranker_model",
        "reranker_model_revision",
        "reranker_max_length",
        "secondary_model",
        "secondary_model_revision",
        "secondary_policy",
        "performance_policy",
        "failure_policy",
        "selection_evidence",
    }
)


class R3ValidationError(ValueError):
    """Raised when R3 inputs or evidence violate the frozen contract."""


class R3ExecutionError(RuntimeError):
    """Raised for a sanitized execution failure."""


class R3ProviderError(R3ExecutionError):
    """Raised when an external provider call fails.

    The original exception is deliberately not exposed in this boundary.
    """


def resolve_r3_spec(evidence_version: str) -> TrackAR3EvidenceSpec:
    """Return a reviewed R3 specification or reject an unknown version."""
    try:
        return R3_EVIDENCE_SPECS[evidence_version]
    except KeyError:
        supported = ", ".join(sorted(R3_EVIDENCE_SPECS))
        raise R3ValidationError(
            f"Unsupported R3 evidence version {evidence_version!r}; "
            f"choose one of: {supported}."
        ) from None


def reject_duplicate_json_keys(
    pairs: list[tuple[str, object]],
) -> dict[str, object]:
    """Reject ambiguous JSON instead of silently accepting the final key."""
    output: dict[str, object] = {}
    for key, value in pairs:
        if key in output:
            raise R3ValidationError(f"JSON repeats key {key!r}.")
        output[key] = value
    return output


def load_json(path: Path, *, max_bytes: int = _MAX_JSON_BYTES) -> dict[str, object]:
    """Load a bounded UTF-8 JSON object with duplicate-key protection."""
    if not path.is_file() or path.is_symlink():
        raise R3ValidationError(f"Required regular file is unavailable: {path}.")
    content = path.read_bytes()
    if len(content) > max_bytes:
        raise R3ValidationError(f"JSON input exceeds the safe size limit: {path}.")
    try:
        value = json.loads(
            content.decode("utf-8"),
            object_pairs_hook=reject_duplicate_json_keys,
        )
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise R3ValidationError(f"Invalid UTF-8 JSON input: {path}.") from exc
    if not isinstance(value, dict):
        raise R3ValidationError(f"JSON root must be an object: {path}.")
    return cast(dict[str, object], value)


def sha256_file(path: Path) -> str:
    """Return a streaming SHA-256 digest."""
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def mean(values: Sequence[float]) -> float:
    """Return an arithmetic mean, using zero for an empty sequence."""
    return sum(values) / len(values) if values else 0.0


def percentile(values: Sequence[float], quantile: float) -> float:
    """Return a deterministic linearly interpolated percentile."""
    if not 0.0 <= quantile <= 1.0:
        raise R3ValidationError("quantile must be within [0, 1].")
    if not values:
        return 0.0
    if not all(math.isfinite(value) for value in values):
        raise R3ValidationError("percentile input contains a non-finite value.")
    ordered = sorted(values)
    position = (len(ordered) - 1) * quantile
    lower = math.floor(position)
    upper = math.ceil(position)
    if lower == upper:
        return ordered[lower]
    fraction = position - lower
    return ordered[lower] + (ordered[upper] - ordered[lower]) * fraction


def normalized_rss_mb(raw_value: float, system: str | None = None) -> float:
    """Normalize ``ru_maxrss`` to MiB on macOS and Linux."""
    if not math.isfinite(raw_value) or raw_value < 0:
        raise R3ValidationError("RSS value must be finite and non-negative.")
    runtime = platform.system() if system is None else system
    divisor = 1024 * 1024 if runtime == "Darwin" else 1024
    return raw_value / divisor


def environment_identity() -> dict[str, object]:
    """Return non-secret runtime identity suitable for published evidence."""
    return {
        "platform": platform.platform(),
        "system": platform.system(),
        "machine": platform.machine(),
        "python": platform.python_version(),
        "cpu_count": os.cpu_count(),
    }


def generated_at() -> str:
    """Return a timezone-aware second-resolution timestamp."""
    return datetime.now().astimezone().isoformat(timespec="seconds")


def selected_profile(
    spec: TrackAR3EvidenceSpec = R3_V2_SPEC,
) -> dict[str, object]:
    """Load and verify the reviewed selected-profile document."""
    profile = load_json(spec.profile_path)
    expected_fields = (
        _PROFILE_FIELDS_V2
        if spec.profile_schema_version == "track-a-runtime-profile-v2"
        else _PROFILE_FIELDS_V1
    )
    if set(profile) != expected_fields:
        raise R3ValidationError("Selected profile fields are incomplete or unknown.")
    if profile["schema_version"] != spec.profile_schema_version:
        raise R3ValidationError("Selected profile schema is unsupported.")
    if profile["profile_id"] != spec.profile_id:
        raise R3ValidationError("Selected profile ID is unsupported.")
    if profile["top_k"] != 6:
        raise R3ValidationError("Selected profile must preserve controlled TOP_K=6.")
    if spec.version_number >= 3:
        performance_policy = profile.get("performance_policy")
        failure_policy = profile.get("failure_policy")
        selection_evidence = profile.get("selection_evidence")
        if not all(
            isinstance(value, dict)
            for value in (
                performance_policy,
                failure_policy,
                selection_evidence,
            )
        ):
            raise R3ValidationError(
                "R3 v3 profile policy sections must be JSON objects."
            )
        if cast(dict[str, object], selection_evidence).get(
            "requires_r3_v3_before_approval"
        ) is not True:
            raise R3ValidationError(
                "R3 v3 profile must remain approval-gated before evaluation."
            )
    return profile


def verify_effective_profile(profile: Mapping[str, object]) -> None:
    """Fail closed when the evaluation process differs from the profile."""
    effective = {
        "search_mode": SEARCH_MODE,
        "candidate_k": CANDIDATE_K,
        "top_k": TOP_K,
        "hybrid_min_cosine": HYBRID_MIN_COSINE,
        "reranker_enabled": RERANKER_ENABLED,
        "reranker_min_score": RERANKER_MIN_SCORE,
        "reranker_batch_size": RERANKER_BATCH_SIZE,
        "reranker_timeout_seconds": RERANKER_TIMEOUT_SECONDS,
        "reranker_failure_policy": RERANKER_FAILURE_POLICY,
        "secondary_enabled": RERANKER_FALLBACK_ENABLED,
        "secondary_min_score": RERANKER_FALLBACK_MIN_SCORE,
        "max_context_chars": MAX_CONTEXT_CHARS,
    }
    mismatches = sorted(
        key for key, value in effective.items() if value != profile[key]
    )
    if mismatches:
        raise R3ValidationError(
            "Effective runtime differs from the selected profile: "
            + ", ".join(mismatches)
            + "."
        )


def evidence_identity(
    spec: TrackAR3EvidenceSpec = R3_V2_SPEC,
) -> dict[str, object]:
    """Return the common dataset/corpus/metric identity for all R3 runners."""
    corpus = corpus_snapshot()
    identity: dict[str, object] = {
        "metric_version": spec.metric_version,
        "dataset": {
            "path": DATASET_PATH.relative_to(PROJECT_ROOT).as_posix(),
            "sha256": file_sha256(DATASET_PATH),
            "case_count": R3_DATASET_CASE_COUNT,
        },
        "corpus": {
            "sha256": corpus["sha256"],
            "section_count": corpus["section_count"],
        },
        "top_k": 6,
        "selected_profile": {
            "path": spec.profile_path.relative_to(PROJECT_ROOT).as_posix(),
            "sha256": sha256_file(spec.profile_path),
        },
    }
    if spec.version_number >= 3:
        from src.evaluation.phase0 import source_tree_snapshot

        try:
            source_commit = subprocess.run(
                ["git", "rev-parse", "HEAD"],
                cwd=PROJECT_ROOT,
                check=True,
                capture_output=True,
                text=True,
                timeout=5,
            ).stdout.strip()
        except (OSError, subprocess.SubprocessError):
            raise R3ValidationError(
                "Unable to resolve the R3 source commit."
            ) from None
        if not re.fullmatch(r"[0-9a-f]{40}", source_commit):
            raise R3ValidationError("R3 source commit identity is invalid.")
        identity["evidence_version"] = spec.evidence_version
        identity["source"] = {
            "commit": source_commit,
            "tree": source_tree_snapshot(),
        }
    return identity


def _walk_published(value: object, label: str = "artifact") -> None:
    if isinstance(value, dict):
        for key, child in value.items():
            normalized = str(key).casefold()
            if normalized in _FORBIDDEN_PUBLISHED_FIELDS:
                raise R3ValidationError(
                    f"Published evidence contains forbidden field {label}.{key}."
                )
            _walk_published(child, f"{label}.{key}")
    elif isinstance(value, list):
        for index, child in enumerate(value):
            _walk_published(child, f"{label}[{index}]")
    elif isinstance(value, str) and _SECRET_PATTERN.search(value):
        raise R3ValidationError(
            f"Published evidence contains a credential-like value at {label}."
        )


def validate_published_artifact(value: Mapping[str, object]) -> None:
    """Enforce the R0 data boundary before any evidence file is written."""
    _walk_published(dict(value))


def validate_new_output_paths(*paths: Path) -> None:
    """Reject aliases, symlinks, and overwrites of versioned evidence."""
    resolved = [path.resolve() for path in paths]
    if len(resolved) != len(set(resolved)):
        raise R3ValidationError("Evidence outputs must use distinct paths.")
    for path in paths:
        if path.exists():
            if path.is_symlink():
                raise R3ValidationError(f"Refusing symlink output: {path}.")
            raise FileExistsError(
                f"Refusing to overwrite versioned R3 evidence: {path}."
            )
        if path.parent.resolve() != TRACK_A_RELEASE_ROOT.resolve():
            raise R3ValidationError(
                "Published R3 evidence must stay in the Track A release archive."
            )


def write_versioned_pair(
    payload: Mapping[str, object],
    markdown: str,
    *,
    json_path: Path,
    markdown_path: Path,
) -> None:
    """Atomically publish a new sanitized JSON/Markdown evidence pair."""
    validate_published_artifact(payload)
    validate_new_output_paths(json_path, markdown_path)
    json_bytes = (
        json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True) + "\n"
    ).encode("utf-8")
    markdown_bytes = (markdown.rstrip() + "\n").encode("utf-8")
    temporary_paths: list[Path] = []
    created_paths: list[Path] = []
    try:
        for destination, content in (
            (json_path, json_bytes),
            (markdown_path, markdown_bytes),
        ):
            with tempfile.NamedTemporaryFile(
                dir=destination.parent,
                prefix=f".{destination.name}.",
                delete=False,
            ) as handle:
                handle.write(content)
                temporary = Path(handle.name)
            temporary.chmod(0o600)
            temporary_paths.append(temporary)
        for temporary, destination in zip(
            temporary_paths,
            (json_path, markdown_path),
            strict=True,
        ):
            os.link(temporary, destination)
            created_paths.append(destination)
            temporary.unlink()
    except Exception:
        for destination in created_paths:
            destination.unlink(missing_ok=True)
        raise
    finally:
        for temporary in temporary_paths:
            temporary.unlink(missing_ok=True)


def write_private_review_bundle(path: Path, payload: Mapping[str, object]) -> None:
    """Write local review material under `.cache` with owner-only access."""
    cache_root = (PROJECT_ROOT / ".cache").resolve()
    resolved_parent = path.parent.resolve()
    if cache_root != resolved_parent and cache_root not in resolved_parent.parents:
        raise R3ValidationError("Private review material must stay under .cache.")
    if path.exists():
        if path.is_symlink():
            raise R3ValidationError("Private review output must not be a symlink.")
        raise FileExistsError(
            f"Refusing to overwrite private review evidence: {path}."
        )
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
            dir=path.parent,
            prefix=f".{path.name}.",
            mode="w",
            encoding="utf-8",
            delete=False,
        ) as handle:
            json.dump(payload, handle, ensure_ascii=False, indent=2)
            handle.write("\n")
            temporary = Path(handle.name)
        temporary.chmod(0o600)
        os.link(temporary, path)
        temporary.unlink()
        path.chmod(0o600)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def _required_mapping(
    value: Mapping[str, object],
    field: str,
    label: str,
) -> dict[str, object]:
    child = value.get(field)
    if not isinstance(child, dict):
        raise R3ValidationError(f"{label}.{field} must be a JSON object.")
    return cast(dict[str, object], child)


def _required_list(
    value: Mapping[str, object],
    field: str,
    label: str,
) -> list[object]:
    child = value.get(field)
    if not isinstance(child, list):
        raise R3ValidationError(f"{label}.{field} must be a JSON array.")
    return child


def validate_r3_evidence_bundle(
    spec: TrackAR3EvidenceSpec = R3_V5_SPEC,
    *,
    allow_waivable_performance: bool = False,
) -> dict[str, object]:
    """Verify a complete R3 bundle without trusting generated prose."""
    evidence_paths = {
        "ablation": spec.ablation_json_path,
        "answer": spec.answer_json_path,
        "performance": spec.performance_json_path,
    }
    artifacts = {
        label: load_json(path)
        for label, path in evidence_paths.items()
    }
    expected_schemas = {
        "ablation": spec.ablation_schema_version,
        "answer": spec.answer_schema_version,
        "performance": spec.performance_schema_version,
    }
    expected_identity = evidence_identity(spec)
    for label, artifact in artifacts.items():
        if artifact.get("schema_version") != expected_schemas[label]:
            raise R3ValidationError(
                f"{label} evidence schema does not match {spec.evidence_version}."
            )
        if artifact.get("identity") != expected_identity:
            raise R3ValidationError(
                f"{label} evidence identity differs from the current R3 contract."
            )
        validate_published_artifact(artifact)

    ablation = artifacts["ablation"]
    profiles = _required_list(ablation, "profiles", "ablation")
    profile_ids = [
        profile.get("ablation_id")
        for profile in profiles
        if isinstance(profile, dict)
    ]
    if profile_ids != [f"A{index}" for index in range(8)]:
        raise R3ValidationError("R3 ablation evidence must contain A0-A7 in order.")
    if (
        ablation.get("selected_ablation_id") != "A5"
        or ablation.get("selected_passed_retrieval_gates") is not True
    ):
        raise R3ValidationError("R3 selected A5 retrieval gate did not pass.")

    answer = artifacts["answer"]
    answer_metrics = _required_mapping(answer, "metrics", "answer")
    answer_gate = _required_mapping(answer, "automated_gate", "answer")
    answer_boundary = _required_mapping(answer, "data_boundary", "answer")
    answer_cases = _required_list(answer, "cases", "answer")
    human_review = _required_mapping(answer, "human_review", "answer")
    required_case_ids = _required_list(
        human_review,
        "required_case_ids",
        "answer.human_review",
    )
    if answer_metrics.get("case_count") != R3_DATASET_CASE_COUNT:
        raise R3ValidationError("R3 answer case_count must remain 40.")
    if len(answer_cases) != R3_DATASET_CASE_COUNT:
        raise R3ValidationError("R3 answer evidence must contain all 40 cases.")
    if answer_boundary.get("provider_failure_count") != 0:
        raise R3ValidationError(
            "Provider failures cannot be recorded as answer quality evidence."
        )
    if answer_gate.get("passed") is not True:
        raise R3ValidationError("R3 answer hard gate did not pass.")
    if (
        any(
            not isinstance(case_id, str) or not case_id
            for case_id in required_case_ids
        )
        or len(required_case_ids) < 20
        or len(required_case_ids) != len(set(cast(list[str], required_case_ids)))
        or human_review.get("required_case_count") != len(required_case_ids)
    ):
        raise R3ValidationError(
            "R3 Human-review selection must contain at least 20 unique cases."
        )
    if answer_metrics.get("maximum_repair_attempts_per_case") not in {0, 1}:
        raise R3ValidationError("R3 answer repair exceeded the bounded policy.")
    ablation_reference = _required_mapping(
        answer,
        "ablation_evidence",
        "answer",
    )
    if (
        ablation_reference.get("path") != spec.ablation_json_path.name
        or ablation_reference.get("sha256")
        != sha256_file(spec.ablation_json_path)
    ):
        raise R3ValidationError("R3 answer-to-ablation reference is invalid.")

    performance = artifacts["performance"]
    performance_gate = _required_mapping(
        performance,
        "performance_gate",
        "performance",
    )
    scenarios = _required_list(performance, "scenarios", "performance")
    expected_scenarios = (
        {
            "primary_cold",
            "primary_warm",
            "secondary_cold",
            "secondary_warm",
            "reranker_disabled",
            "candidate_10",
            "candidate_30",
            "primary_timeout_secondary",
            "both_fail_closed",
            "concurrent_busy",
            "citation_repair",
            "citation_repair_failure",
        }
        if spec.version_number >= 3
        else {
            "primary_cold",
            "primary_warm",
            "secondary_cold",
            "secondary_warm",
            "reranker_disabled",
            "candidate_12",
            "candidate_30",
            "primary_timeout_secondary",
            "both_fail_closed",
            "concurrent_busy",
        }
    )
    scenario_ids = {
        scenario.get("scenario_id")
        for scenario in scenarios
        if isinstance(scenario, dict)
    }
    if scenario_ids != expected_scenarios or len(scenarios) != len(
        expected_scenarios
    ):
        raise R3ValidationError("R3 performance scenario matrix is incomplete.")
    performance_passed = performance_gate.get("passed") is True
    if not performance_passed and not allow_waivable_performance:
        raise R3ValidationError("R3 performance hard gate did not pass.")

    for path in (
        spec.ablation_markdown_path,
        spec.answer_markdown_path,
        spec.performance_markdown_path,
        spec.private_review_path,
    ):
        if not path.is_file() or path.is_symlink():
            raise R3ValidationError(
                f"R3 companion evidence is missing or unsafe: {path}."
            )
    review_mode = stat.S_IMODE(spec.private_review_path.stat().st_mode)
    if review_mode & 0o077:
        raise R3ValidationError(
            "R3 private Human-review bundle must be owner-only."
        )

    return {
        "evidence_version": spec.evidence_version,
        "identity": expected_identity,
        "automated_gates_passed": performance_passed,
        "performance_gate_passed": performance_passed,
        "human_review_status": human_review.get("status"),
        "required_human_review_case_count": len(required_case_ids),
        "artifacts": [
            {
                "path": logical_project_path(path),
                "sha256": sha256_file(path),
                "bytes": path.stat().st_size,
            }
            for path in (
                spec.ablation_json_path,
                spec.answer_json_path,
                spec.performance_json_path,
            )
        ],
    }


def verify_r3_official_preconditions(
    spec: TrackAR3EvidenceSpec = R3_V5_SPEC,
) -> dict[str, object]:
    """Fail before an Official R3 run when source or outputs are unsafe."""
    from src.evaluation.track_a_closure import verify_track_a_r0_freeze
    from src.evaluation.track_a_r1 import verify_r1_artifact_provenance

    profile = selected_profile(spec)
    verify_effective_profile(profile)
    verify_track_a_r0_freeze()
    verify_r1_artifact_provenance()
    try:
        branch = subprocess.run(
            ["git", "branch", "--show-current"],
            cwd=PROJECT_ROOT,
            check=True,
            capture_output=True,
            text=True,
            timeout=5,
        ).stdout.strip()
        status = subprocess.run(
            ["git", "status", "--porcelain", "--untracked-files=all"],
            cwd=PROJECT_ROOT,
            check=True,
            capture_output=True,
            text=True,
            timeout=5,
        ).stdout
    except (OSError, subprocess.SubprocessError):
        raise R3ValidationError(
            "Unable to verify the Official R3 repository state."
        ) from None
    if branch != "fix/track-a-closure":
        raise R3ValidationError(
            "Official R3 must run from fix/track-a-closure."
        )
    if status:
        raise R3ValidationError(
            "Official R3 requires a clean worktree before evidence generation."
        )
    output_paths = (
        spec.ablation_json_path,
        spec.ablation_markdown_path,
        spec.answer_json_path,
        spec.answer_markdown_path,
        spec.performance_json_path,
        spec.performance_markdown_path,
    )
    existing = [
        logical_project_path(path)
        for path in output_paths
        if path.exists()
    ]
    if existing:
        raise R3ValidationError(
            "Official R3 outputs already exist; refuse overwrite: "
            + ", ".join(existing)
            + "."
        )
    return {
        "evidence_version": spec.evidence_version,
        "branch": branch,
        "profile_id": spec.profile_id,
        "identity": evidence_identity(spec),
        "historical_evidence_verified": True,
        "working_tree_clean": True,
        "outputs_absent": True,
    }
