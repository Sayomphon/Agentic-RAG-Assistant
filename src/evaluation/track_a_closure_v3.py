"""Fail-closed Track A R4 v3 closure assessment.

R4 v3 consumes machine-readable R3 v5 evidence, independent Human/Product
approvals, optional time-bounded risk acceptance, and Enterprise Phase 0 v3.
It preserves historical R4 v2 and rejected R3 v3/v4 evidence.
"""

from __future__ import annotations

import subprocess
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import cast

from src.evaluation.artifact_paths import (
    TRACK_A_RELEASE_ROOT,
    logical_project_path,
    resolve_project_path,
    track_a_release_artifact,
)
from src.evaluation.baseline_dataset import load_baseline_cases
from src.evaluation.phase0 import (
    PHASE0_V3_SPEC,
    Phase0BaselineSpec,
    verify_phase0_manifest,
)
from src.evaluation.track_a_approval import (
    TRACK_A_APPROVAL_V1_SPEC,
    TrackAApprovalSpec,
    load_approval_artifact,
    validate_human_approval,
    validate_product_approval,
    validate_risk_acceptance,
)
from src.evaluation.track_a_closure import verify_track_a_r0_freeze
from src.evaluation.track_a_r1 import verify_r1_artifact_provenance
from src.evaluation.track_a_r3 import (
    PROJECT_ROOT,
    R3_V5_SPEC,
    R3ValidationError,
    TrackAR3EvidenceSpec,
    load_json,
    sha256_file,
    validate_published_artifact,
    validate_r3_evidence_bundle,
    write_versioned_pair,
)

_HISTORICAL_SOURCE_COMMIT = "3d816045c989e0fc0a78d6eebc9de4c2910360e5"
_HISTORICAL_V2_PATHS = (
    "track_a_pre_upgrade_baseline_v2.json",
    "track_a_pre_upgrade_baseline_v2.md",
    "track_a_ablation_results_v2.json",
    "track_a_ablation_results_v2.md",
    "track_a_answer_results_v2.json",
    "track_a_answer_results_v2.md",
    "track_a_performance_results_v2.json",
    "track_a_performance_results_v2.md",
    "track_a_closure_report_v2.md",
    "docs/TRACK_A_DECISION_RECORD.md",
    "phase0_baseline_results.json",
    "phase0_baseline_results.md",
    "phase0_v2_baseline_results.json",
    "phase0_v2_baseline_results.md",
    "src/evaluation/datasets/enterprise_phase0_v1.manifest.json",
    "src/evaluation/datasets/enterprise_phase0_v2.manifest.json",
)
_FAILED_R3_V3_SOURCE_COMMIT = (
    "c0ebe968e4aaddc2b5d25084564ed3e375a1d7b1"
)
_FAILED_R3_V3_PATHS = (
    "track_a_ablation_results_v3.json",
    "track_a_ablation_results_v3.md",
    "track_a_answer_results_v3.json",
    "track_a_answer_results_v3.md",
    "track_a_performance_results_v3.json",
    "track_a_performance_results_v3.md",
)
_FAILED_R3_V4_SOURCE_COMMIT = (
    "889b9e5d3379705363a762a404440080a3fa58ac"
)
_FAILED_R3_V4_PATHS = (
    "track_a_ablation_results_v4.json",
    "track_a_ablation_results_v4.md",
    "track_a_answer_results_v4.json",
    "track_a_answer_results_v4.md",
    "track_a_performance_results_v4.json",
    "track_a_performance_results_v4.md",
)


@dataclass(frozen=True)
class TrackAClosureSpec:
    """Immutable M4 input and output identities."""

    closure_id: str
    assessment_schema_version: str
    report_title: str
    r3_spec: TrackAR3EvidenceSpec
    approval_spec: TrackAApprovalSpec
    phase0_spec: Phase0BaselineSpec
    assessment_json_path: Path
    report_markdown_path: Path

    def __post_init__(self) -> None:
        if not self.closure_id or not self.assessment_schema_version:
            raise ValueError("Closure identities must be non-empty.")
        for path in (self.assessment_json_path, self.report_markdown_path):
            if path.parent != TRACK_A_RELEASE_ROOT:
                raise ValueError(
                    "R4 closure outputs must stay in the Track A release archive."
                )


TRACK_A_R4_V3_SPEC = TrackAClosureSpec(
    closure_id="track-a-closure-v3",
    assessment_schema_version="track-a-r4-closure-assessment-v3",
    report_title="Track A Closure Report v3",
    r3_spec=R3_V5_SPEC,
    approval_spec=TRACK_A_APPROVAL_V1_SPEC,
    phase0_spec=PHASE0_V3_SPEC,
    assessment_json_path=track_a_release_artifact(
        "track_a_closure_assessment_v3.json"
    ),
    report_markdown_path=track_a_release_artifact(
        "track_a_closure_report_v3.md"
    ),
)


def _mapping(value: object, label: str) -> dict[str, object]:
    if not isinstance(value, dict):
        raise R3ValidationError(f"{label} must be a JSON object.")
    return cast(dict[str, object], value)


def _list(value: object, label: str) -> list[object]:
    if not isinstance(value, list):
        raise R3ValidationError(f"{label} must be a JSON array.")
    return value


def _artifact_identity(path: Path) -> dict[str, object]:
    if not path.is_file() or path.is_symlink():
        raise R3ValidationError(f"Evidence artifact is missing or unsafe: {path}.")
    return {
        "path": logical_project_path(path),
        "sha256": sha256_file(path),
        "bytes": path.stat().st_size,
    }


def _verify_committed_artifacts(
    *,
    source_commit: str,
    relative_paths: tuple[str, ...],
    label: str,
) -> int:
    """Compare a bounded evidence set byte-for-byte with one Git commit."""
    for relative_path in relative_paths:
        path = resolve_project_path(relative_path)
        if not path.is_file() or path.is_symlink():
            raise R3ValidationError(
                f"{label} is missing or unsafe: {relative_path}."
            )
        try:
            committed = subprocess.run(
                [
                    "git",
                    "show",
                    f"{source_commit}:{relative_path}",
                ],
                cwd=PROJECT_ROOT,
                check=True,
                capture_output=True,
                timeout=10,
            ).stdout
        except (OSError, subprocess.SubprocessError):
            raise R3ValidationError(
                f"Unable to read {label.lower()} from Git: {relative_path}."
            ) from None
        if path.read_bytes() != committed:
            raise R3ValidationError(
                f"{label} was modified: {relative_path}."
            )
    return len(relative_paths)


def verify_historical_v2_immutability() -> int:
    """Compare every historical v2 byte with the accepted R4 v2 commit."""
    return _verify_committed_artifacts(
        source_commit=_HISTORICAL_SOURCE_COMMIT,
        relative_paths=_HISTORICAL_V2_PATHS,
        label="Historical v2 evidence",
    )


def verify_failed_r3_v3_immutability() -> int:
    """Compare every rejected R3 v3 artifact with its evidence commit."""
    return _verify_committed_artifacts(
        source_commit=_FAILED_R3_V3_SOURCE_COMMIT,
        relative_paths=_FAILED_R3_V3_PATHS,
        label="Rejected R3 v3 evidence",
    )


def verify_failed_r3_v4_immutability() -> int:
    """Compare every rejected R3 v4 artifact with its evidence commit."""
    return _verify_committed_artifacts(
        source_commit=_FAILED_R3_V4_SOURCE_COMMIT,
        relative_paths=_FAILED_R3_V4_PATHS,
        label="Rejected R3 v4 evidence",
    )


def _profile_by_id(
    ablation: Mapping[str, object],
    ablation_id: str,
) -> dict[str, object]:
    profiles = _list(ablation.get("profiles"), "R3 ablation.profiles")
    matches = [
        _mapping(profile, "R3 ablation profile")
        for profile in profiles
        if isinstance(profile, dict)
        and profile.get("ablation_id") == ablation_id
    ]
    if len(matches) != 1:
        raise R3ValidationError(
            f"R3 ablation must contain exactly one {ablation_id}."
        )
    return matches[0]


def _scenario_by_id(
    performance: Mapping[str, object],
    scenario_id: str,
) -> dict[str, object]:
    scenarios = _list(performance.get("scenarios"), "R3 performance.scenarios")
    matches = [
        _mapping(scenario, "R3 performance scenario")
        for scenario in scenarios
        if isinstance(scenario, dict)
        and scenario.get("scenario_id") == scenario_id
    ]
    if len(matches) != 1:
        raise R3ValidationError(
            f"R3 performance must contain exactly one {scenario_id}."
        )
    return matches[0]


def _runtime_safety_passed(performance: Mapping[str, object]) -> bool:
    primary_fallback = _scenario_by_id(
        performance,
        "primary_timeout_secondary",
    )
    both_fail = _scenario_by_id(performance, "both_fail_closed")
    concurrent = _scenario_by_id(performance, "concurrent_busy")
    repair = _scenario_by_id(performance, "citation_repair")
    repair_failure = _scenario_by_id(
        performance,
        "citation_repair_failure",
    )
    return bool(
        primary_fallback.get("secondary_usage_rate") == 1.0
        and both_fail.get("fail_closed") is True
        and repair.get("repair_attempt_count") == 1
        and repair.get("fail_closed") is False
        and repair_failure.get("repair_attempt_count") == 1
        and repair_failure.get("fail_closed") is True
        and all(
            scenario.get("unhandled_exception_count") == 0
            and scenario.get("within_overall_timeout") is True
            for scenario in (
                primary_fallback,
                both_fail,
                concurrent,
                repair,
                repair_failure,
            )
        )
    )


def _verify_phase0_v3(
    spec: Phase0BaselineSpec,
) -> tuple[dict[str, object], dict[str, object]]:
    cases = load_baseline_cases()
    manifest = verify_phase0_manifest(
        cases,
        path=spec.manifest_path,
        spec=spec,
    )
    report = load_json(spec.results_json_path)
    if (
        report.get("schema_version") != spec.report_schema_version
        or report.get("baseline_id") != spec.baseline_id
        or report.get("manifest") != manifest
    ):
        raise R3ValidationError("Enterprise Phase 0 v3 identity is invalid.")
    checks = _list(report.get("checks"), "Phase 0 v3.checks")
    retrieval = _mapping(report.get("retrieval"), "Phase 0 v3.retrieval")
    if (
        set(retrieval) != {"keyword", "semantic", "hybrid"}
        or not checks
        or any(
            not isinstance(check, dict) or check.get("passed") is not True
            for check in checks
        )
    ):
        raise R3ValidationError(
            "Enterprise Phase 0 v3 gates or mode matrix are incomplete."
        )
    for mode, raw_result in retrieval.items():
        result = _mapping(raw_result, f"Phase 0 v3.{mode}")
        health = _mapping(result.get("health"), f"Phase 0 v3.{mode}.health")
        if any(
            health.get(field) not in {0, ""}
            for field in (
                "query_failure_count",
                "primary_reranker_failure_count",
                "secondary_reranker_usage_count",
                "secondary_reranker_failure_count",
                "secondary_policy_rejection_count",
                "fail_closed_count",
                "fusion_fallback_count",
                "last_fallback_reason_code",
            )
        ):
            raise R3ValidationError(
                f"Enterprise Phase 0 v3 {mode} runtime degraded."
            )
    validate_published_artifact(report)
    return manifest, report


def _approval_package(
    spec: TrackAClosureSpec,
) -> tuple[dict[str, object], dict[str, object], dict[str, object] | None]:
    human = load_approval_artifact(
        spec.approval_spec.human_json_path,
        "Human approval",
    )
    validate_human_approval(human, r3_spec=spec.r3_spec)
    if human.get("status") != "APPROVED":
        raise R3ValidationError("Human/Domain review is not APPROVED.")
    product = load_approval_artifact(
        spec.approval_spec.product_json_path,
        "Product approval",
    )
    validate_product_approval(
        product,
        approval_spec=spec.approval_spec,
        r3_spec=spec.r3_spec,
    )
    if product.get("decision") != "APPROVED":
        raise R3ValidationError("Product/Business decision is not APPROVED.")
    risk_id = product.get("risk_acceptance_id")
    if risk_id == "none":
        return human, product, None
    risk = load_approval_artifact(
        spec.approval_spec.risk_json_path,
        "Risk acceptance",
    )
    validate_risk_acceptance(risk)
    if risk.get("risk_id") != risk_id:
        raise R3ValidationError(
            "Product approval and Risk acceptance IDs differ."
        )
    return human, product, risk


def _verify_r3_phase0_alignment(
    r3_summary: Mapping[str, object],
    phase0_manifest: Mapping[str, object],
    profile: Mapping[str, object],
) -> None:
    identity = _mapping(r3_summary.get("identity"), "R3 summary.identity")
    source = _mapping(identity.get("source"), "R3 summary.identity.source")
    r3_tree = _mapping(source.get("tree"), "R3 summary source tree")
    phase0_tree = _mapping(
        phase0_manifest.get("source_tree"),
        "Phase 0 v3 source tree",
    )
    if r3_tree != phase0_tree:
        raise R3ValidationError(
            "R3 v5 and Enterprise Phase 0 v3 source trees differ."
        )
    runtime = _mapping(
        phase0_manifest.get("runtime_config"),
        "Phase 0 v3 runtime_config",
    )
    serving = _mapping(runtime.get("serving"), "Phase 0 v3 serving config")
    dense = _mapping(runtime.get("dense"), "Phase 0 v3 dense config")
    reranker = _mapping(runtime.get("reranker"), "Phase 0 v3 reranker config")
    expected = {
        "serving.retrieval_profile": (
            serving.get("retrieval_profile"),
            profile.get("profile_id"),
        ),
        "serving.search_mode": (
            serving.get("search_mode"),
            profile.get("search_mode"),
        ),
        "serving.candidate_k": (
            serving.get("candidate_k"),
            profile.get("candidate_k"),
        ),
        "serving.top_k": (
            serving.get("top_k"),
            profile.get("top_k"),
        ),
        "serving.max_context_chars": (
            serving.get("max_context_chars"),
            profile.get("max_context_chars"),
        ),
        "dense.hybrid_min_cosine": (
            dense.get("hybrid_min_cosine"),
            profile.get("hybrid_min_cosine"),
        ),
        "reranker.model": (
            reranker.get("model"),
            profile.get("reranker_model"),
        ),
        "reranker.model_revision": (
            reranker.get("model_revision"),
            profile.get("reranker_model_revision"),
        ),
        "reranker.batch_size": (
            reranker.get("batch_size"),
            profile.get("reranker_batch_size"),
        ),
        "reranker.max_length": (
            reranker.get("max_length"),
            profile.get("reranker_max_length"),
        ),
        "reranker.min_score": (
            reranker.get("min_score"),
            profile.get("reranker_min_score"),
        ),
        "reranker.failure_policy": (
            reranker.get("failure_policy"),
            profile.get("reranker_failure_policy"),
        ),
        "reranker.fallback_model": (
            reranker.get("fallback_model"),
            profile.get("secondary_model"),
        ),
        "reranker.fallback_model_revision": (
            reranker.get("fallback_model_revision"),
            profile.get("secondary_model_revision"),
        ),
        "reranker.fallback_min_score": (
            reranker.get("fallback_min_score"),
            profile.get("secondary_min_score"),
        ),
    }
    mismatches = [
        label
        for label, (actual, approved) in expected.items()
        if actual != approved
    ]
    if mismatches:
        raise R3ValidationError(
            "R3 v5 and Phase 0 v3 runtime identities differ: "
            + ", ".join(mismatches)
            + "."
        )


def build_track_a_r4_v3_assessment(
    *,
    spec: TrackAClosureSpec = TRACK_A_R4_V3_SPEC,
    generated_at: str | None = None,
) -> dict[str, object]:
    """Calculate R4 v3 from validated evidence, never from approval prose."""
    verify_track_a_r0_freeze()
    historical_count = verify_historical_v2_immutability()
    failed_v3_count = verify_failed_r3_v3_immutability()
    failed_v4_count = verify_failed_r3_v4_immutability()
    r1 = verify_r1_artifact_provenance()
    r3_summary = validate_r3_evidence_bundle(
        spec.r3_spec,
        allow_waivable_performance=True,
    )
    ablation = load_json(spec.r3_spec.ablation_json_path)
    answer_quality = load_json(spec.r3_spec.answer_json_path)
    performance = load_json(spec.r3_spec.performance_json_path)
    human, product, risk = _approval_package(spec)
    phase0_manifest, _ = _verify_phase0_v3(spec.phase0_spec)
    selected_profile = load_json(spec.r3_spec.profile_path)
    _verify_r3_phase0_alignment(
        r3_summary,
        phase0_manifest,
        selected_profile,
    )

    performance_passed = bool(r3_summary["performance_gate_passed"])
    if performance_passed and risk is not None:
        raise R3ValidationError(
            "Risk acceptance cannot be attached when its performance gate passes."
        )
    if not performance_passed and (
        risk is None or risk.get("gate_name") != "R3 performance"
    ):
        raise R3ValidationError(
            "A failed waivable performance gate requires matching risk acceptance."
        )
    performance_authorized = performance_passed or risk is not None
    runtime_safety = _runtime_safety_passed(performance)
    gates = [
        {
            "name": "Historical evidence immutability",
            "passed": historical_count == len(_HISTORICAL_V2_PATHS),
            "waived": False,
            "evidence": f"{historical_count} historical v2 files match Git.",
        },
        {
            "name": "Rejected R3 v3 evidence immutability",
            "passed": failed_v3_count == len(_FAILED_R3_V3_PATHS),
            "waived": False,
            "evidence": (
                f"{failed_v3_count} rejected R3 v3 files match Git."
            ),
        },
        {
            "name": "Rejected R3 v4 evidence immutability",
            "passed": failed_v4_count == len(_FAILED_R3_V4_PATHS),
            "waived": False,
            "evidence": (
                f"{failed_v4_count} rejected R3 v4 files match Git."
            ),
        },
        {
            "name": "R1 apples-to-apples evidence",
            "passed": True,
            "waived": False,
            "evidence": str(r1["baseline_id"]),
        },
        {
            "name": "R3 retrieval quality",
            "passed": True,
            "waived": False,
            "evidence": "A5 passed controlled retrieval gates.",
        },
        {
            "name": "R3 final-answer quality",
            "passed": True,
            "waived": False,
            "evidence": "All non-waivable answer gates passed.",
        },
        {
            "name": "R2 runtime safety",
            "passed": runtime_safety,
            "waived": False,
            "evidence": "Failure, concurrency, and bounded-repair paths.",
        },
        {
            "name": "R3 performance",
            "passed": performance_authorized,
            "waived": not performance_passed,
            "evidence": (
                "Performance gate passed."
                if performance_passed
                else f"Accepted risk {risk['risk_id']}."
            ),
        },
        {
            "name": "Human/Domain review",
            "passed": human["status"] == "APPROVED",
            "waived": False,
            "evidence": str(human["approval_id"]),
        },
        {
            "name": "Product/Business approval",
            "passed": product["decision"] == "APPROVED",
            "waived": False,
            "evidence": str(product["approval_id"]),
        },
        {
            "name": "Enterprise Phase 0 v3 checkpoint",
            "passed": phase0_manifest["baseline_id"] == "enterprise-phase0-v3",
            "waived": False,
            "evidence": str(phase0_manifest["baseline_id"]),
        },
    ]
    status = (
        "APPROVE_WITH_ACCEPTED_RISK"
        if risk is not None and all(gate["passed"] for gate in gates)
        else "APPROVE"
        if all(gate["passed"] for gate in gates)
        else "NOT_APPROVED"
    )
    a0 = _profile_by_id(ablation, "A0")
    a5 = _profile_by_id(ablation, "A5")
    evidence_paths = (
        spec.r3_spec.profile_path,
        spec.r3_spec.ablation_json_path,
        spec.r3_spec.answer_json_path,
        spec.r3_spec.performance_json_path,
        spec.approval_spec.human_json_path,
        spec.approval_spec.product_json_path,
        spec.phase0_spec.manifest_path,
        spec.phase0_spec.results_json_path,
        *(
            (spec.approval_spec.risk_json_path,)
            if risk is not None
            else ()
        ),
    )
    assessment = {
        "schema_version": spec.assessment_schema_version,
        "closure_id": spec.closure_id,
        "generated_at": generated_at
        or datetime.now().astimezone().isoformat(timespec="seconds"),
        "status": status,
        "selected_profile": spec.r3_spec.profile_id,
        "selected_profile_state": (
            "closure_approved"
            if status in {"APPROVE", "APPROVE_WITH_ACCEPTED_RISK"}
            else "measured_candidate_not_promoted"
        ),
        "identity": r3_summary["identity"],
        "metrics": {
            "pre_track_a": _mapping(a0.get("metrics"), "A0.metrics"),
            "post_track_a": _mapping(a5.get("metrics"), "A5.metrics"),
            "answer_quality": _mapping(
                answer_quality.get("metrics"),
                "R3 answer.metrics",
            ),
            "performance": _mapping(
                performance.get("performance_gate"),
                "R3 performance.performance_gate",
            ),
        },
        "gates": gates,
        "approvals": {
            "human": {
                "approval_id": human["approval_id"],
                "status": human["status"],
            },
            "product": {
                "approval_id": product["approval_id"],
                "decision": product["decision"],
            },
        },
        "accepted_risks": (
            []
            if risk is None
            else [
                {
                    "risk_id": risk["risk_id"],
                    "gate_name": risk["gate_name"],
                    "expires_at": risk["expires_at"],
                }
            ]
        ),
        "phase0_checkpoint": {
            "baseline_id": phase0_manifest["baseline_id"],
            "manifest_sha256": sha256_file(spec.phase0_spec.manifest_path),
            "results_sha256": sha256_file(spec.phase0_spec.results_json_path),
        },
        "parent_plan_update_eligible": status
        in {"APPROVE", "APPROVE_WITH_ACCEPTED_RISK"},
        "next_track": (
            "Enterprise Phase 1"
            if status in {"APPROVE", "APPROVE_WITH_ACCEPTED_RISK"}
            else "Additional Track A remediation"
        ),
        "evidence_bundle": [
            _artifact_identity(path)
            for path in sorted(
                evidence_paths,
                key=logical_project_path,
            )
        ],
    }
    validate_published_artifact(assessment)
    return assessment


def render_track_a_r4_v3_report(
    assessment: Mapping[str, object],
    *,
    spec: TrackAClosureSpec = TRACK_A_R4_V3_SPEC,
) -> str:
    """Render an aggregate-only report directly from the assessment."""
    gates = _list(assessment.get("gates"), "R4 assessment.gates")
    risks = _list(
        assessment.get("accepted_risks"),
        "R4 assessment.accepted_risks",
    )
    evidence = _list(
        assessment.get("evidence_bundle"),
        "R4 assessment.evidence_bundle",
    )
    gate_rows = [
        "| Gate | Result | Waived | Evidence |",
        "|---|---|---|---|",
    ]
    for raw_gate in gates:
        gate = _mapping(raw_gate, "R4 gate")
        gate_rows.append(
            f"| {gate['name']} | "
            f"{'PASS' if gate['passed'] else 'FAIL'} | "
            f"{'yes' if gate['waived'] else 'no'} | {gate['evidence']} |"
        )
    evidence_rows = [
        "| Artifact | SHA-256 | Bytes |",
        "|---|---|---:|",
    ]
    for raw_identity in evidence:
        identity = _mapping(raw_identity, "R4 evidence identity")
        evidence_rows.append(
            f"| `{identity['path']}` | `{identity['sha256']}` | "
            f"{identity['bytes']} |"
        )
    accepted = (
        "none"
        if not risks
        else ", ".join(
            str(_mapping(risk, "R4 risk")["risk_id"])
            for risk in risks
        )
    )
    return "\n".join(
        [
            f"# {spec.report_title}",
            "",
            f"- Generated at: {assessment['generated_at']}",
            f"- Track A Status: `{assessment['status']}`",
            f"- Selected Profile: `{assessment['selected_profile']}`",
            f"- Accepted Risks: `{accepted}`",
            f"- Next Track: `{assessment['next_track']}`",
            "",
            "## Executive Summary",
            "",
            "R4 v3 calculated this status from versioned R3 v5 evidence, "
            "independent approvals, Phase 0 v3, and immutable hashes. "
            "Missing or mismatched evidence fails closed.",
            "",
            "## Closure Gates",
            "",
            *gate_rows,
            "",
            "## Evidence Bundle",
            "",
            *evidence_rows,
            "",
            "## Final Decision",
            "",
            "```text",
            f"Track A Status: {assessment['status']}",
            f"Approved Profile: {assessment['selected_profile']}",
            f"Accepted Risks: {accepted}",
            f"Next Track: {assessment['next_track']}",
            "```",
        ]
    )


def write_track_a_r4_v3(
    assessment: Mapping[str, object],
    *,
    spec: TrackAClosureSpec = TRACK_A_R4_V3_SPEC,
) -> None:
    """Publish a new R4 v3 JSON/Markdown pair without overwriting evidence."""
    if assessment.get("schema_version") != spec.assessment_schema_version:
        raise R3ValidationError("R4 assessment schema does not match its spec.")
    write_versioned_pair(
        assessment,
        render_track_a_r4_v3_report(assessment, spec=spec),
        json_path=spec.assessment_json_path,
        markdown_path=spec.report_markdown_path,
    )


def verify_track_a_r4_v3_assessment(
    *,
    spec: TrackAClosureSpec = TRACK_A_R4_V3_SPEC,
) -> dict[str, object]:
    """Rebuild and byte-compare the published R4 v3 decision inputs."""
    recorded = load_json(spec.assessment_json_path)
    if recorded.get("schema_version") != spec.assessment_schema_version:
        raise R3ValidationError("Published R4 v3 assessment schema is invalid.")
    generated_at = recorded.get("generated_at")
    if not isinstance(generated_at, str) or not generated_at:
        raise R3ValidationError(
            "Published R4 v3 assessment generated_at is invalid."
        )
    rebuilt = build_track_a_r4_v3_assessment(
        spec=spec,
        generated_at=generated_at,
    )
    if recorded != rebuilt:
        raise R3ValidationError(
            "Published R4 v3 assessment differs from current verified evidence."
        )
    if (
        not spec.report_markdown_path.is_file()
        or spec.report_markdown_path.is_symlink()
    ):
        raise R3ValidationError("Published R4 v3 Markdown report is unsafe.")
    expected_report = (
        render_track_a_r4_v3_report(recorded, spec=spec).rstrip() + "\n"
    )
    if spec.report_markdown_path.read_text(encoding="utf-8") != expected_report:
        raise R3ValidationError(
            "Published R4 v3 Markdown report differs from its assessment."
        )
    return recorded
