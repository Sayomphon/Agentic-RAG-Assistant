"""Versioned Human, Product, and risk-acceptance contracts for Track A.

Approval artifacts are aggregate-only and machine validated. Raw queries,
answers, snippets, prompts, credentials, and provider payloads remain in the
owner-only review bundle under ``.cache``.
"""

from __future__ import annotations

import json
import os
import re
import stat
import tempfile
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path
from typing import cast

from src.evaluation.artifact_paths import (
    logical_project_path,
    resolve_project_path,
)
from src.evaluation.track_a_r3 import (
    PROJECT_ROOT,
    R3_DATASET_CASE_COUNT,
    R3_V5_SPEC,
    R3ValidationError,
    TrackAR3EvidenceSpec,
    load_json,
    sha256_file,
    validate_published_artifact,
)

HUMAN_APPROVAL_SCHEMA_VERSION = "track-a-human-review-approval-v1"
PRODUCT_APPROVAL_SCHEMA_VERSION = "track-a-product-approval-v1"
RISK_ACCEPTANCE_SCHEMA_VERSION = "track-a-risk-acceptance-v1"

_MAX_APPROVAL_BYTES = 2_000_000
_DIGEST_PATTERN = re.compile(r"^[0-9a-f]{64}$")
_HUMAN_STATUSES = frozenset({"APPROVED", "REJECTED", "PENDING_REMEDIATION"})
_PRODUCT_DECISIONS = frozenset({"APPROVED", "REJECTED", "PENDING"})
_CASE_VERDICTS = frozenset(
    {
        "PASS",
        "PASS_WITH_NOTE",
        "FAIL_UNSUPPORTED",
        "FAIL_INCOMPLETE",
        "FAIL_CITATION",
        "FAIL_LANGUAGE",
        "FAIL_NOT_FOUND_POLICY",
        "NEEDS_DOMAIN_OWNER",
    }
)
_PASSING_CASE_VERDICTS = frozenset({"PASS", "PASS_WITH_NOTE"})
_RISK_LEVELS = frozenset({"Low", "Medium", "High"})
_WAIVABLE_GATES = frozenset(
    {
        "R3 performance",
        "Secondary quality limitation",
    }
)


@dataclass(frozen=True)
class TrackAApprovalSpec:
    """Published file identities for the M3 approval package."""

    human_json_path: Path
    human_markdown_path: Path
    product_json_path: Path
    product_markdown_path: Path
    risk_json_path: Path
    risk_markdown_path: Path

    def __post_init__(self) -> None:
        paths = (
            self.human_json_path,
            self.human_markdown_path,
            self.product_json_path,
            self.product_markdown_path,
            self.risk_json_path,
            self.risk_markdown_path,
        )
        docs_root = (PROJECT_ROOT / "docs").resolve()
        if len(set(paths)) != len(paths):
            raise ValueError("Approval artifact paths must be unique.")
        if any(path.parent.resolve() != docs_root for path in paths):
            raise ValueError("Approval artifacts must stay in the docs directory.")


TRACK_A_APPROVAL_V1_SPEC = TrackAApprovalSpec(
    human_json_path=PROJECT_ROOT / "docs/TRACK_A_HUMAN_REVIEW_APPROVAL_V1.json",
    human_markdown_path=PROJECT_ROOT / "docs/TRACK_A_HUMAN_REVIEW_APPROVAL_V1.md",
    product_json_path=PROJECT_ROOT / "docs/TRACK_A_PRODUCT_APPROVAL_V1.json",
    product_markdown_path=PROJECT_ROOT / "docs/TRACK_A_PRODUCT_APPROVAL_V1.md",
    risk_json_path=PROJECT_ROOT / "docs/TRACK_A_RISK_ACCEPTANCE_V1.json",
    risk_markdown_path=PROJECT_ROOT / "docs/TRACK_A_RISK_ACCEPTANCE_V1.md",
)


def _mapping(value: object, label: str) -> dict[str, object]:
    if not isinstance(value, dict) or not all(
        isinstance(key, str) for key in value
    ):
        raise R3ValidationError(f"{label} must be a JSON object.")
    return cast(dict[str, object], value)


def _list(value: object, label: str) -> list[object]:
    if not isinstance(value, list):
        raise R3ValidationError(f"{label} must be a JSON array.")
    return value


def _exact_fields(
    value: Mapping[str, object],
    expected: set[str],
    label: str,
) -> None:
    actual = set(value)
    if actual != expected:
        raise R3ValidationError(
            f"{label} fields are invalid; "
            f"missing={sorted(expected - actual)}, "
            f"extra={sorted(actual - expected)}."
        )


def _text(value: object, label: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise R3ValidationError(f"{label} must be a non-empty string.")
    if any(character in value for character in ("\x00", "\r", "\n")):
        raise R3ValidationError(f"{label} contains prohibited control data.")
    return value.strip()


def _optional_text(value: object, label: str) -> str:
    if value == "":
        return ""
    return _text(value, label)


def _date(value: object, label: str) -> date:
    raw = _text(value, label)
    try:
        return date.fromisoformat(raw)
    except ValueError:
        raise R3ValidationError(f"{label} must use YYYY-MM-DD.") from None


def _digest(value: object, label: str) -> str:
    raw = _text(value, label)
    if not _DIGEST_PATTERN.fullmatch(raw):
        raise R3ValidationError(f"{label} must be a lowercase SHA-256 digest.")
    return raw


def _safe_relative_path(value: object, label: str) -> str:
    raw = _text(value, label)
    path = Path(raw)
    if path.is_absolute() or ".." in path.parts:
        raise R3ValidationError(f"{label} must stay within the project.")
    return raw


def _person(value: object, label: str) -> dict[str, object]:
    person = _mapping(value, label)
    _exact_fields(
        person,
        {"name", "role", "independent_from_engineering"},
        label,
    )
    _text(person["name"], f"{label}.name")
    _text(person["role"], f"{label}.role")
    if type(person["independent_from_engineering"]) is not bool:
        raise R3ValidationError(
            f"{label}.independent_from_engineering must be a boolean."
        )
    return person


def _data_boundary(value: object, label: str) -> dict[str, object]:
    boundary = _mapping(value, label)
    expected = {
        "raw_queries_stored",
        "answers_stored",
        "snippets_stored",
        "credentials_stored",
    }
    _exact_fields(boundary, expected, label)
    if any(boundary[field] is not False for field in expected):
        raise R3ValidationError(
            f"{label} must confirm that prohibited raw content is absent."
        )
    return boundary


def _evidence_reference(
    value: object,
    label: str,
) -> dict[str, object]:
    reference = _mapping(value, label)
    _exact_fields(reference, {"path", "sha256"}, label)
    relative_path = _safe_relative_path(reference["path"], f"{label}.path")
    expected_hash = _digest(reference["sha256"], f"{label}.sha256")
    path = resolve_project_path(relative_path)
    if not path.is_file() or path.is_symlink():
        raise R3ValidationError(f"{label} does not reference a regular file.")
    if sha256_file(path) != expected_hash:
        raise R3ValidationError(f"{label} SHA-256 does not match.")
    return reference


def load_approval_artifact(path: Path, label: str) -> dict[str, object]:
    """Load a bounded, regular, aggregate-only approval JSON document."""
    artifact = load_json(path, max_bytes=_MAX_APPROVAL_BYTES)
    validate_published_artifact(artifact)
    return artifact


def validate_human_approval(
    artifact: Mapping[str, object],
    *,
    r3_spec: TrackAR3EvidenceSpec = R3_V5_SPEC,
) -> dict[str, object]:
    """Validate Human/Domain review coverage against R3 answer evidence."""
    _exact_fields(
        artifact,
        {
            "schema_version",
            "approval_id",
            "status",
            "reviewed_at",
            "reviewer",
            "answer_evidence",
            "private_review_bundle",
            "required_case_count",
            "cases",
            "summary_reason_code",
            "data_boundary",
        },
        "Human approval",
    )
    if artifact["schema_version"] != HUMAN_APPROVAL_SCHEMA_VERSION:
        raise R3ValidationError("Human approval schema is unsupported.")
    _text(artifact["approval_id"], "Human approval.approval_id")
    status = _text(artifact["status"], "Human approval.status")
    if status not in _HUMAN_STATUSES:
        raise R3ValidationError("Human approval status is unsupported.")
    _date(artifact["reviewed_at"], "Human approval.reviewed_at")
    reviewer = _person(artifact["reviewer"], "Human approval.reviewer")
    answer_reference = _evidence_reference(
        artifact["answer_evidence"],
        "Human approval.answer_evidence",
    )
    if answer_reference["path"] != logical_project_path(
        r3_spec.answer_json_path
    ):
        raise R3ValidationError(
            "Human approval must reference the selected R3 answer evidence."
        )
    private_path = _safe_relative_path(
        artifact["private_review_bundle"],
        "Human approval.private_review_bundle",
    )
    if private_path != r3_spec.private_review_path.relative_to(
        PROJECT_ROOT
    ).as_posix():
        raise R3ValidationError(
            "Human approval references the wrong private review bundle."
        )
    private_bundle = PROJECT_ROOT / private_path
    if not private_bundle.is_file() or private_bundle.is_symlink():
        raise R3ValidationError(
            "Human approval private review bundle is missing or unsafe."
        )
    if stat.S_IMODE(private_bundle.stat().st_mode) & 0o077:
        raise R3ValidationError(
            "Human approval private review bundle must be owner-only."
        )
    answer = load_json(r3_spec.answer_json_path)
    review = _mapping(answer.get("human_review"), "R3 answer.human_review")
    expected_ids = _list(
        review.get("required_case_ids"),
        "R3 answer.human_review.required_case_ids",
    )
    if any(not isinstance(case_id, str) for case_id in expected_ids):
        raise R3ValidationError("R3 required Human-review case IDs are invalid.")
    public_cases = _list(answer.get("cases"), "R3 answer.cases")
    expected_categories = {
        case["case_id"]: case["category"]
        for case in public_cases
        if isinstance(case, dict)
        and isinstance(case.get("case_id"), str)
        and isinstance(case.get("category"), str)
    }
    cases = _list(artifact["cases"], "Human approval.cases")
    if (
        type(artifact["required_case_count"]) is not int
        or artifact["required_case_count"] < 20
        or artifact["required_case_count"] != len(cases)
    ):
        raise R3ValidationError(
            "Human approval must cover at least 20 required cases."
        )
    case_ids: list[str] = []
    verdicts: list[str] = []
    for index, raw_case in enumerate(cases):
        case = _mapping(raw_case, f"Human approval.cases[{index}]")
        _exact_fields(
            case,
            {
                "case_id",
                "category",
                "verdict",
                "reason_code",
                "required_follow_up",
            },
            f"Human approval.cases[{index}]",
        )
        case_ids.append(_text(case["case_id"], f"Human case {index}.case_id"))
        category = _text(case["category"], f"Human case {index}.category")
        if expected_categories.get(case_ids[-1]) != category:
            raise R3ValidationError(
                "Human approval case category differs from R3 evidence."
            )
        verdict = _text(case["verdict"], f"Human case {index}.verdict")
        if verdict not in _CASE_VERDICTS:
            raise R3ValidationError("Human approval case verdict is unsupported.")
        verdicts.append(verdict)
        _text(case["reason_code"], f"Human case {index}.reason_code")
        _optional_text(
            case["required_follow_up"],
            f"Human case {index}.required_follow_up",
        )
    if case_ids != expected_ids or len(case_ids) != len(set(case_ids)):
        raise R3ValidationError(
            "Human approval cases must exactly match the required R3 case order."
        )
    _text(
        artifact["summary_reason_code"],
        "Human approval.summary_reason_code",
    )
    _data_boundary(artifact["data_boundary"], "Human approval.data_boundary")
    if status == "APPROVED":
        if any(verdict not in _PASSING_CASE_VERDICTS for verdict in verdicts):
            raise R3ValidationError(
                "Human approval cannot be APPROVED while a reviewed case fails."
            )
        if reviewer["independent_from_engineering"] is not True:
            raise R3ValidationError(
                "Final Human approval requires an independent reviewer."
            )
    validate_published_artifact(dict(artifact))
    return dict(artifact)


def validate_product_approval(
    artifact: Mapping[str, object],
    *,
    approval_spec: TrackAApprovalSpec = TRACK_A_APPROVAL_V1_SPEC,
    r3_spec: TrackAR3EvidenceSpec = R3_V5_SPEC,
) -> dict[str, object]:
    """Validate Product/Business acceptance and evidence traceability."""
    _exact_fields(
        artifact,
        {
            "schema_version",
            "approval_id",
            "decision",
            "decided_at",
            "owner",
            "approved_profile",
            "evidence_bundle",
            "intended_environment",
            "limitations",
            "rollback_triggers",
            "risk_acceptance_id",
            "data_boundary",
        },
        "Product approval",
    )
    if artifact["schema_version"] != PRODUCT_APPROVAL_SCHEMA_VERSION:
        raise R3ValidationError("Product approval schema is unsupported.")
    _text(artifact["approval_id"], "Product approval.approval_id")
    decision = _text(artifact["decision"], "Product approval.decision")
    if decision not in _PRODUCT_DECISIONS:
        raise R3ValidationError("Product approval decision is unsupported.")
    _date(artifact["decided_at"], "Product approval.decided_at")
    owner = _person(artifact["owner"], "Product approval.owner")
    profile = _mapping(
        artifact["approved_profile"],
        "Product approval.approved_profile",
    )
    _exact_fields(profile, {"profile_id", "path", "sha256"}, "Approved profile")
    if profile["profile_id"] != r3_spec.profile_id:
        raise R3ValidationError("Product approval references the wrong profile ID.")
    profile_reference = _evidence_reference(
        {
            "path": profile["path"],
            "sha256": profile["sha256"],
        },
        "Approved profile",
    )
    if profile_reference["path"] != r3_spec.profile_path.relative_to(
        PROJECT_ROOT
    ).as_posix():
        raise R3ValidationError("Product approval references the wrong profile.")
    evidence = _list(
        artifact["evidence_bundle"],
        "Product approval.evidence_bundle",
    )
    references = [
        _evidence_reference(item, f"Product evidence[{index}]")
        for index, item in enumerate(evidence)
    ]
    required_paths = {
        logical_project_path(r3_spec.ablation_json_path),
        logical_project_path(r3_spec.answer_json_path),
        logical_project_path(r3_spec.performance_json_path),
        logical_project_path(approval_spec.human_json_path),
    }
    actual_paths = {cast(str, reference["path"]) for reference in references}
    if len(actual_paths) != len(references):
        raise R3ValidationError(
            "Product approval evidence bundle contains duplicate paths."
        )
    if not required_paths.issubset(actual_paths):
        raise R3ValidationError(
            "Product approval evidence bundle is incomplete."
        )
    _text(
        artifact["intended_environment"],
        "Product approval.intended_environment",
    )
    for label in ("limitations", "rollback_triggers"):
        values = _list(artifact[label], f"Product approval.{label}")
        if not values or any(not isinstance(item, str) or not item for item in values):
            raise R3ValidationError(
                f"Product approval.{label} must contain non-empty strings."
            )
    risk_id = _text(
        artifact["risk_acceptance_id"],
        "Product approval.risk_acceptance_id",
    )
    _data_boundary(artifact["data_boundary"], "Product approval.data_boundary")
    if decision == "APPROVED":
        if owner["independent_from_engineering"] is not True:
            raise R3ValidationError(
                "Final Product approval requires independent Business ownership."
            )
        if risk_id != "none" and not risk_id.startswith("TRACK-A-RISK-"):
            raise R3ValidationError(
                "Product approval risk_acceptance_id is invalid."
            )
    validate_published_artifact(dict(artifact))
    return dict(artifact)


def validate_risk_acceptance(
    artifact: Mapping[str, object],
    *,
    as_of: date | None = None,
) -> dict[str, object]:
    """Validate a time-bounded waiver for an explicitly waivable gate."""
    _exact_fields(
        artifact,
        {
            "schema_version",
            "risk_id",
            "status",
            "gate_name",
            "current_measurement",
            "target",
            "business_impact",
            "probability",
            "severity",
            "compensating_controls",
            "monitoring_threshold",
            "rollback_threshold",
            "scope",
            "expires_at",
            "owner",
            "approver",
            "remediation_backlog",
            "data_boundary",
        },
        "Risk acceptance",
    )
    if artifact["schema_version"] != RISK_ACCEPTANCE_SCHEMA_VERSION:
        raise R3ValidationError("Risk acceptance schema is unsupported.")
    risk_id = _text(artifact["risk_id"], "Risk acceptance.risk_id")
    if not risk_id.startswith("TRACK-A-RISK-"):
        raise R3ValidationError("Risk acceptance ID is invalid.")
    if artifact["status"] != "ACCEPTED":
        raise R3ValidationError("Risk acceptance status must be ACCEPTED.")
    gate_name = _text(artifact["gate_name"], "Risk acceptance.gate_name")
    if gate_name not in _WAIVABLE_GATES:
        raise R3ValidationError(
            "Risk acceptance cannot waive a non-waivable safety gate."
        )
    for label in (
        "current_measurement",
        "target",
        "business_impact",
        "monitoring_threshold",
        "rollback_threshold",
        "scope",
        "remediation_backlog",
    ):
        _text(artifact[label], f"Risk acceptance.{label}")
    for label in ("probability", "severity"):
        if _text(artifact[label], f"Risk acceptance.{label}") not in _RISK_LEVELS:
            raise R3ValidationError(
                f"Risk acceptance.{label} must be Low, Medium, or High."
            )
    controls = _list(
        artifact["compensating_controls"],
        "Risk acceptance.compensating_controls",
    )
    if not controls or any(
        not isinstance(control, str) or not control.strip()
        for control in controls
    ):
        raise R3ValidationError(
            "Risk acceptance requires compensating controls."
        )
    expiry = _date(artifact["expires_at"], "Risk acceptance.expires_at")
    if expiry <= (as_of or datetime.now().astimezone().date()):
        raise R3ValidationError("Risk acceptance is expired or expires today.")
    owner = _person(artifact["owner"], "Risk acceptance.owner")
    approver = _person(artifact["approver"], "Risk acceptance.approver")
    if (
        owner["name"] == approver["name"]
        or approver["independent_from_engineering"] is not True
    ):
        raise R3ValidationError(
            "Risk acceptance requires independent approval."
        )
    _data_boundary(artifact["data_boundary"], "Risk acceptance.data_boundary")
    validate_published_artifact(dict(artifact))
    return dict(artifact)


def _write_new_pair(
    payload: Mapping[str, object],
    markdown: str,
    *,
    json_path: Path,
    markdown_path: Path,
) -> None:
    validate_published_artifact(payload)
    for path in (json_path, markdown_path):
        if path.exists():
            raise FileExistsError(
                f"Refusing to overwrite approval artifact: {path}."
            )
        if path.is_symlink():
            raise R3ValidationError(f"Refusing approval symlink: {path}.")
    contents = (
        (
            json_path,
            json.dumps(
                payload,
                ensure_ascii=False,
                indent=2,
                sort_keys=True,
            )
            + "\n",
        ),
        (markdown_path, markdown.rstrip() + "\n"),
    )
    created: list[Path] = []
    temporary_paths: list[Path] = []
    try:
        for path, content in contents:
            with tempfile.NamedTemporaryFile(
                dir=path.parent,
                prefix=f".{path.name}.",
                mode="w",
                encoding="utf-8",
                delete=False,
            ) as handle:
                handle.write(content)
                temporary = Path(handle.name)
            temporary.chmod(0o644)
            temporary_paths.append(temporary)
        for temporary, (path, _) in zip(
            temporary_paths,
            contents,
            strict=True,
        ):
            os.link(temporary, path)
            created.append(path)
            temporary.unlink()
    except Exception:
        for path in created:
            path.unlink(missing_ok=True)
        raise
    finally:
        for temporary in temporary_paths:
            temporary.unlink(missing_ok=True)


def render_human_approval(artifact: Mapping[str, object]) -> str:
    cases = _list(artifact["cases"], "Human approval.cases")
    reviewer = _mapping(artifact["reviewer"], "Human approval.reviewer")
    rows = [
        "| Case ID | Category | Verdict | Reason | Follow-up |",
        "|---|---|---|---|---|",
    ]
    for raw_case in cases:
        case = _mapping(raw_case, "Human approval case")
        rows.append(
            f"| `{case['case_id']}` | {case['category']} | "
            f"`{case['verdict']}` | `{case['reason_code']}` | "
            f"{case['required_follow_up'] or 'none'} |"
        )
    return "\n".join(
        [
            "# Track A Human/Domain Review Approval V1",
            "",
            f"- Status: `{artifact['status']}`",
            f"- Reviewed at: {artifact['reviewed_at']}",
            f"- Reviewer role: {reviewer['role']}",
            f"- Required cases: {artifact['required_case_count']}",
            f"- Summary reason: `{artifact['summary_reason_code']}`",
            "",
            *rows,
        ]
    )


def render_product_approval(artifact: Mapping[str, object]) -> str:
    owner = _mapping(artifact["owner"], "Product approval.owner")
    profile = _mapping(
        artifact["approved_profile"],
        "Product approval.approved_profile",
    )
    return "\n".join(
        [
            "# Track A Product/Business Approval V1",
            "",
            f"- Decision: `{artifact['decision']}`",
            f"- Decided at: {artifact['decided_at']}",
            f"- Owner role: {owner['role']}",
            f"- Approved profile: `{profile['profile_id']}`",
            f"- Intended environment: {artifact['intended_environment']}",
            f"- Risk acceptance: `{artifact['risk_acceptance_id']}`",
            "",
            "## Limitations",
            "",
            *[f"- {item}" for item in cast(Sequence[str], artifact["limitations"])],
            "",
            "## Rollback triggers",
            "",
            *[
                f"- {item}"
                for item in cast(Sequence[str], artifact["rollback_triggers"])
            ],
        ]
    )


def render_risk_acceptance(artifact: Mapping[str, object]) -> str:
    return "\n".join(
        [
            "# Track A Risk Acceptance V1",
            "",
            f"- Risk ID: `{artifact['risk_id']}`",
            f"- Status: `{artifact['status']}`",
            f"- Waived gate: `{artifact['gate_name']}`",
            f"- Current measurement: {artifact['current_measurement']}",
            f"- Target: {artifact['target']}",
            f"- Scope: {artifact['scope']}",
            f"- Expires at: {artifact['expires_at']}",
            "",
            "## Compensating controls",
            "",
            *[
                f"- {item}"
                for item in cast(
                    Sequence[str],
                    artifact["compensating_controls"],
                )
            ],
            "",
            f"- Monitoring threshold: {artifact['monitoring_threshold']}",
            f"- Rollback threshold: {artifact['rollback_threshold']}",
            f"- Remediation backlog: {artifact['remediation_backlog']}",
        ]
    )


def publish_human_approval(
    artifact: Mapping[str, object],
    *,
    approval_spec: TrackAApprovalSpec = TRACK_A_APPROVAL_V1_SPEC,
    r3_spec: TrackAR3EvidenceSpec = R3_V5_SPEC,
) -> None:
    validated = validate_human_approval(artifact, r3_spec=r3_spec)
    _write_new_pair(
        validated,
        render_human_approval(validated),
        json_path=approval_spec.human_json_path,
        markdown_path=approval_spec.human_markdown_path,
    )


def publish_product_approval(
    artifact: Mapping[str, object],
    *,
    approval_spec: TrackAApprovalSpec = TRACK_A_APPROVAL_V1_SPEC,
    r3_spec: TrackAR3EvidenceSpec = R3_V5_SPEC,
) -> None:
    validated = validate_product_approval(
        artifact,
        approval_spec=approval_spec,
        r3_spec=r3_spec,
    )
    _write_new_pair(
        validated,
        render_product_approval(validated),
        json_path=approval_spec.product_json_path,
        markdown_path=approval_spec.product_markdown_path,
    )


def publish_risk_acceptance(
    artifact: Mapping[str, object],
    *,
    approval_spec: TrackAApprovalSpec = TRACK_A_APPROVAL_V1_SPEC,
) -> None:
    validated = validate_risk_acceptance(artifact)
    _write_new_pair(
        validated,
        render_risk_acceptance(validated),
        json_path=approval_spec.risk_json_path,
        markdown_path=approval_spec.risk_markdown_path,
    )
