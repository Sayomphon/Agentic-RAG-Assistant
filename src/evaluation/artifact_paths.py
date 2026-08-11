"""Canonical locations for generated and immutable evaluation artifacts.

Release evidence keeps its original filenames and bytes, but no longer lives
at the repository root.  The resolver preserves legacy logical paths embedded
in signed or hashed evidence while mapping them to their organized locations.
"""

from __future__ import annotations

from pathlib import Path


PROJECT_ROOT = Path(__file__).resolve().parents[2]
ARTIFACTS_ROOT = PROJECT_ROOT / "artifacts"
TRACK_A_RELEASE_ROOT = ARTIFACTS_ROOT / "releases" / "track-a-v1.0.0"
LEGACY_EVALUATION_ROOT = ARTIFACTS_ROOT / "evaluation" / "legacy"
TRACK_A_PLAN_ROOT = PROJECT_ROOT / "docs" / "plans" / "track-a"

_TRACK_A_RELEASE_FILENAMES = frozenset(
    {
        "baseline_results.json",
        "baseline_results.md",
        "phase0_baseline_results.json",
        "phase0_baseline_results.md",
        "phase0_v2_baseline_results.json",
        "phase0_v2_baseline_results.md",
        "phase0_v3_baseline_results.json",
        "phase0_v3_baseline_results.md",
        "track_a_ablation_results_v2.json",
        "track_a_ablation_results_v2.md",
        "track_a_ablation_results_v3.json",
        "track_a_ablation_results_v3.md",
        "track_a_ablation_results_v4.json",
        "track_a_ablation_results_v4.md",
        "track_a_ablation_results_v5.json",
        "track_a_ablation_results_v5.md",
        "track_a_answer_results_v2.json",
        "track_a_answer_results_v2.md",
        "track_a_answer_results_v3.json",
        "track_a_answer_results_v3.md",
        "track_a_answer_results_v4.json",
        "track_a_answer_results_v4.md",
        "track_a_answer_results_v5.json",
        "track_a_answer_results_v5.md",
        "track_a_closure_assessment_v3.json",
        "track_a_closure_report_v2.md",
        "track_a_closure_report_v3.md",
        "track_a_performance_results_v2.json",
        "track_a_performance_results_v2.md",
        "track_a_performance_results_v3.json",
        "track_a_performance_results_v3.md",
        "track_a_performance_results_v4.json",
        "track_a_performance_results_v4.md",
        "track_a_performance_results_v5.json",
        "track_a_performance_results_v5.md",
        "track_a_pre_upgrade_baseline_v2.json",
        "track_a_pre_upgrade_baseline_v2.md",
        "track_a_step3_results.json",
        "track_a_step3_results.md",
    }
)
_LEGACY_EVALUATION_FILENAMES = frozenset(
    {
        "answer_eval_results.md",
        "evaluation_results.md",
        "sample_qa_results.md",
    }
)
_TRACK_A_PLAN_FILENAMES = frozenset(
    {
        "TRACK_A_APPROVAL_MERGE_RELEASE_PLAN.md",
        "TRACK_A_CLOSURE_REMEDIATION_PLAN.md",
    }
)


def _checked_filename(filename: str, allowed: frozenset[str]) -> str:
    if filename not in allowed or Path(filename).name != filename:
        raise ValueError(f"Unknown evaluation artifact: {filename!r}.")
    return filename


def track_a_release_artifact(filename: str) -> Path:
    """Return the physical path of an immutable Track A release artifact."""
    return TRACK_A_RELEASE_ROOT / _checked_filename(
        filename,
        _TRACK_A_RELEASE_FILENAMES,
    )


def legacy_evaluation_artifact(filename: str) -> Path:
    """Return the organized path of a pre-Track-A evaluation report."""
    return LEGACY_EVALUATION_ROOT / _checked_filename(
        filename,
        _LEGACY_EVALUATION_FILENAMES,
    )


def track_a_plan(filename: str) -> Path:
    """Return the organized path of a historical Track A execution plan."""
    return TRACK_A_PLAN_ROOT / _checked_filename(
        filename,
        _TRACK_A_PLAN_FILENAMES,
    )


def resolve_project_path(relative_path: str | Path) -> Path:
    """Resolve a safe legacy repository path to its current physical path."""
    path = Path(relative_path)
    if path.is_absolute() or ".." in path.parts:
        raise ValueError("Artifact path must stay within the project.")
    if len(path.parts) == 1:
        if path.name in _TRACK_A_RELEASE_FILENAMES:
            return TRACK_A_RELEASE_ROOT / path.name
        if path.name in _LEGACY_EVALUATION_FILENAMES:
            return LEGACY_EVALUATION_ROOT / path.name
        if path.name in _TRACK_A_PLAN_FILENAMES:
            return TRACK_A_PLAN_ROOT / path.name
    return PROJECT_ROOT / path


def logical_project_path(path: Path) -> str:
    """Return the stable legacy identity used inside immutable evidence."""
    resolved = path.resolve()
    for parent, filenames in (
        (TRACK_A_RELEASE_ROOT.resolve(), _TRACK_A_RELEASE_FILENAMES),
        (LEGACY_EVALUATION_ROOT.resolve(), _LEGACY_EVALUATION_FILENAMES),
        (TRACK_A_PLAN_ROOT.resolve(), _TRACK_A_PLAN_FILENAMES),
    ):
        if resolved.parent == parent and resolved.name in filenames:
            return resolved.name
    return resolved.relative_to(PROJECT_ROOT.resolve()).as_posix()
