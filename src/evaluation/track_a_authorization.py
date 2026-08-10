"""Track A M5 closure authorization and Decision Record v2."""

from __future__ import annotations

import json
import os
import re
import tempfile
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import cast

from src.evaluation.track_a_closure_v3 import (
    TRACK_A_R4_V3_SPEC,
    TrackAClosureSpec,
    verify_track_a_r4_v3_assessment,
)
from src.evaluation.track_a_r3 import (
    PROJECT_ROOT,
    R3ValidationError,
    load_json,
    sha256_file,
    validate_published_artifact,
)

DECISION_RECORD_SCHEMA_VERSION = "track-a-decision-record-v2"
_TAG_PATTERN = re.compile(
    r"^(?:track-a-v|v)\d+\.\d+\.\d+(?:-[0-9A-Za-z.-]+)?$"
)
_COMMIT_PATTERN = re.compile(r"^[0-9a-f]{40}$")


@dataclass(frozen=True)
class TrackAAuthorizationSpec:
    """Immutable M5 input and Decision Record output identities."""

    closure_spec: TrackAClosureSpec
    decision_json_path: Path
    decision_markdown_path: Path

    def __post_init__(self) -> None:
        docs = (PROJECT_ROOT / "docs").resolve()
        if any(
            path.parent.resolve() != docs
            for path in (
                self.decision_json_path,
                self.decision_markdown_path,
            )
        ):
            raise ValueError("Decision Record outputs must stay under docs.")


TRACK_A_AUTHORIZATION_V2_SPEC = TrackAAuthorizationSpec(
    closure_spec=TRACK_A_R4_V3_SPEC,
    decision_json_path=PROJECT_ROOT / "docs/TRACK_A_DECISION_RECORD_V2.json",
    decision_markdown_path=PROJECT_ROOT / "docs/TRACK_A_DECISION_RECORD_V2.md",
)


def _mapping(value: object, label: str) -> dict[str, object]:
    if not isinstance(value, dict):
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


def _iso_date(value: object, label: str) -> str:
    raw = _text(value, label)
    try:
        date.fromisoformat(raw)
    except ValueError:
        raise R3ValidationError(f"{label} must use YYYY-MM-DD.") from None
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
    if person["independent_from_engineering"] is not True:
        raise R3ValidationError(
            "Closure authorization requires an independent authority."
        )
    return person


def _data_boundary(value: object, label: str) -> dict[str, object]:
    boundary = _mapping(value, label)
    fields = {
        "raw_queries_stored",
        "answers_stored",
        "snippets_stored",
        "credentials_stored",
    }
    _exact_fields(boundary, fields, label)
    if any(boundary[field] is not False for field in fields):
        raise R3ValidationError(
            "Decision Record must not contain prohibited raw content."
        )
    return boundary


def validate_authorization_input(
    authorization: Mapping[str, object],
) -> dict[str, object]:
    """Validate the explicit human authorization required by M5."""
    _exact_fields(
        authorization,
        {
            "decision_id",
            "authorized_at",
            "authorizer",
            "tag_candidate",
            "r3_v2_to_v5_summary",
            "failed_r3_v3_resolution",
            "failed_r3_v4_resolution",
            "phase0_v2_to_v3_summary",
            "performance_discrepancy_resolution",
            "data_boundary",
        },
        "M5 authorization",
    )
    _text(authorization["decision_id"], "M5 authorization.decision_id")
    _iso_date(authorization["authorized_at"], "M5 authorization.authorized_at")
    _person(authorization["authorizer"], "M5 authorization.authorizer")
    tag = _text(authorization["tag_candidate"], "M5 authorization.tag_candidate")
    if not _TAG_PATTERN.fullmatch(tag):
        raise R3ValidationError(
            "M5 tag_candidate must use Track A or project SemVer."
        )
    for field in (
        "r3_v2_to_v5_summary",
        "failed_r3_v3_resolution",
        "failed_r3_v4_resolution",
        "phase0_v2_to_v3_summary",
        "performance_discrepancy_resolution",
    ):
        _text(authorization[field], f"M5 authorization.{field}")
    _data_boundary(authorization["data_boundary"], "M5 authorization.data_boundary")
    validate_published_artifact(dict(authorization))
    return dict(authorization)


def _validate_closure_authorization(
    closure: Mapping[str, object],
) -> tuple[str, list[str], str]:
    status = closure.get("status")
    if status not in {"APPROVE", "APPROVE_WITH_ACCEPTED_RISK"}:
        raise R3ValidationError(
            "M5 requires R4 status APPROVE or APPROVE_WITH_ACCEPTED_RISK."
        )
    if closure.get("parent_plan_update_eligible") is not True:
        raise R3ValidationError("R4 did not grant downstream update eligibility.")
    gates = _list(closure.get("gates"), "R4 closure.gates")
    if not gates:
        raise R3ValidationError("R4 closure gates are missing.")
    waived: list[str] = []
    for raw_gate in gates:
        gate = _mapping(raw_gate, "R4 closure gate")
        if gate.get("passed") is not True:
            raise R3ValidationError(
                f"R4 closure gate did not pass: {gate.get('name')}."
            )
        if gate.get("waived") is True:
            name = _text(gate.get("name"), "R4 closure gate.name")
            if name != "R3 performance":
                raise R3ValidationError(
                    "M5 cannot authorize a waived non-performance gate."
                )
            waived.append(name)
    risks = _list(closure.get("accepted_risks"), "R4 accepted_risks")
    risk_ids = [
        _text(
            _mapping(risk, "R4 accepted risk").get("risk_id"),
            "R4 accepted risk.risk_id",
        )
        for risk in risks
    ]
    if status == "APPROVE" and (waived or risk_ids):
        raise R3ValidationError("APPROVE cannot contain waived gates or risks.")
    if status == "APPROVE_WITH_ACCEPTED_RISK" and (
        waived != ["R3 performance"] or not risk_ids
    ):
        raise R3ValidationError(
            "Accepted-risk approval requires one waived performance gate."
        )
    identity = _mapping(closure.get("identity"), "R4 closure.identity")
    source = _mapping(identity.get("source"), "R4 closure.identity.source")
    commit = _text(source.get("commit"), "R4 closure source commit")
    if not _COMMIT_PATTERN.fullmatch(commit):
        raise R3ValidationError("R4 closure source commit is invalid.")
    return cast(str, status), risk_ids, commit


def build_decision_record_v2(
    authorization: Mapping[str, object],
    *,
    spec: TrackAAuthorizationSpec = TRACK_A_AUTHORIZATION_V2_SPEC,
) -> dict[str, object]:
    """Build M5 authorization only after strict R4 v3 re-verification."""
    validated = validate_authorization_input(authorization)
    closure = verify_track_a_r4_v3_assessment(spec=spec.closure_spec)
    status, risk_ids, source_commit = _validate_closure_authorization(closure)
    approvals = _mapping(closure.get("approvals"), "R4 closure.approvals")
    human = _mapping(approvals.get("human"), "R4 Human approval")
    product = _mapping(approvals.get("product"), "R4 Product approval")
    if (
        human.get("status") != "APPROVED"
        or product.get("decision") != "APPROVED"
    ):
        raise R3ValidationError(
            "M5 requires approved Human and Product decisions."
        )
    record = {
        "schema_version": DECISION_RECORD_SCHEMA_VERSION,
        "decision_id": validated["decision_id"],
        "authorized_at": validated["authorized_at"],
        "recommendation": status,
        "technical_evidence_status": "complete",
        "automated_closure_gate": "passed",
        "human_domain_review": "APPROVED",
        "product_business_decision": "APPROVED",
        "r4_closure_authorization": "granted",
        "merge_authorization_granted": True,
        "approved_profile": closure["selected_profile"],
        "source_commit": source_commit,
        "closure_evidence": {
            "path": spec.closure_spec.assessment_json_path.relative_to(
                PROJECT_ROOT
            ).as_posix(),
            "sha256": sha256_file(spec.closure_spec.assessment_json_path),
        },
        "accepted_risk_ids": risk_ids,
        "tag_candidate": validated["tag_candidate"],
        "deltas": {
            "r3_v2_to_v5": validated["r3_v2_to_v5_summary"],
            "failed_r3_v3_resolution": validated[
                "failed_r3_v3_resolution"
            ],
            "failed_r3_v4_resolution": validated[
                "failed_r3_v4_resolution"
            ],
            "phase0_v2_to_v3": validated["phase0_v2_to_v3_summary"],
            "performance_discrepancy": validated[
                "performance_discrepancy_resolution"
            ],
        },
        "authorizer": validated["authorizer"],
        "data_boundary": validated["data_boundary"],
    }
    validate_published_artifact(record)
    return record


def validate_decision_record_v2(
    record: Mapping[str, object],
    *,
    spec: TrackAAuthorizationSpec = TRACK_A_AUTHORIZATION_V2_SPEC,
) -> dict[str, object]:
    """Verify a published M5 record against the current R4 assessment."""
    _exact_fields(
        record,
        {
            "schema_version",
            "decision_id",
            "authorized_at",
            "recommendation",
            "technical_evidence_status",
            "automated_closure_gate",
            "human_domain_review",
            "product_business_decision",
            "r4_closure_authorization",
            "merge_authorization_granted",
            "approved_profile",
            "source_commit",
            "closure_evidence",
            "accepted_risk_ids",
            "tag_candidate",
            "deltas",
            "authorizer",
            "data_boundary",
        },
        "Decision Record v2",
    )
    if record["schema_version"] != DECISION_RECORD_SCHEMA_VERSION:
        raise R3ValidationError("Decision Record v2 schema is unsupported.")
    closure = verify_track_a_r4_v3_assessment(spec=spec.closure_spec)
    status, risk_ids, source_commit = _validate_closure_authorization(closure)
    if (
        record["recommendation"] != status
        or record["accepted_risk_ids"] != risk_ids
        or record["source_commit"] != source_commit
        or record["approved_profile"] != closure["selected_profile"]
    ):
        raise R3ValidationError(
            "Decision Record v2 differs from the verified R4 authorization."
        )
    expected_static = {
        "technical_evidence_status": "complete",
        "automated_closure_gate": "passed",
        "human_domain_review": "APPROVED",
        "product_business_decision": "APPROVED",
        "r4_closure_authorization": "granted",
        "merge_authorization_granted": True,
    }
    if any(record[field] != value for field, value in expected_static.items()):
        raise R3ValidationError("Decision Record v2 authorization fields differ.")
    reference = _mapping(record["closure_evidence"], "Decision closure_evidence")
    if (
        reference.get("path")
        != spec.closure_spec.assessment_json_path.relative_to(
            PROJECT_ROOT
        ).as_posix()
        or reference.get("sha256")
        != sha256_file(spec.closure_spec.assessment_json_path)
    ):
        raise R3ValidationError("Decision Record closure evidence hash differs.")
    _iso_date(record["authorized_at"], "Decision Record.authorized_at")
    _person(record["authorizer"], "Decision Record.authorizer")
    tag = _text(record["tag_candidate"], "Decision Record.tag_candidate")
    if not _TAG_PATTERN.fullmatch(tag):
        raise R3ValidationError("Decision Record tag_candidate is invalid.")
    deltas = _mapping(record["deltas"], "Decision Record.deltas")
    _exact_fields(
        deltas,
        {
            "r3_v2_to_v5",
            "failed_r3_v3_resolution",
            "failed_r3_v4_resolution",
            "phase0_v2_to_v3",
            "performance_discrepancy",
        },
        "Decision Record.deltas",
    )
    for key, value in deltas.items():
        _text(value, f"Decision Record.deltas.{key}")
    _data_boundary(record["data_boundary"], "Decision Record.data_boundary")
    validate_published_artifact(dict(record))
    return dict(record)


def render_decision_record_v2(record: Mapping[str, object]) -> str:
    """Render the exact governance fields required by M5."""
    risks = cast(list[str], record["accepted_risk_ids"])
    deltas = _mapping(record["deltas"], "Decision Record.deltas")
    authorizer = _mapping(record["authorizer"], "Decision Record.authorizer")
    return "\n".join(
        [
            "# Track A Decision Record V2",
            "",
            f"- Recommendation: `{record['recommendation']}`",
            f"- Technical evidence status: `{record['technical_evidence_status']}`",
            f"- Automated closure gate: `{record['automated_closure_gate']}`",
            f"- Human/Domain review: `{record['human_domain_review']}`",
            f"- Product/Business decision: `{record['product_business_decision']}`",
            f"- R4 closure authorization: `{record['r4_closure_authorization']}`",
            f"- Merge authorization granted: `{record['merge_authorization_granted']}`",
            f"- Approved profile: `{record['approved_profile']}`",
            f"- Source commit: `{record['source_commit']}`",
            f"- Tag candidate: `{record['tag_candidate']}`",
            f"- Accepted risks: `{', '.join(risks) if risks else 'none'}`",
            f"- Authorized at: {record['authorized_at']}",
            f"- Authorizer role: {authorizer['role']}",
            "",
            "## Evidence deltas",
            "",
            f"- R3 v2 → v5: {deltas['r3_v2_to_v5']}",
            f"- Failed R3 v3 resolution: "
            f"{deltas['failed_r3_v3_resolution']}",
            f"- Failed R3 v4 resolution: "
            f"{deltas['failed_r3_v4_resolution']}",
            f"- Phase 0 v2 → v3: {deltas['phase0_v2_to_v3']}",
            f"- Performance discrepancy: {deltas['performance_discrepancy']}",
            "",
            "## Merge authorization",
            "",
            "Merge is authorized only for the exact source commit and "
            "closure-evidence hash recorded above. Any source or evidence "
            "change invalidates this authorization and returns the flow to M2.",
        ]
    )


def _write_new_pair(
    record: Mapping[str, object],
    *,
    spec: TrackAAuthorizationSpec,
) -> None:
    validate_published_artifact(record)
    contents = (
        (
            spec.decision_json_path,
            json.dumps(
                record,
                ensure_ascii=False,
                indent=2,
                sort_keys=True,
            )
            + "\n",
        ),
        (
            spec.decision_markdown_path,
            render_decision_record_v2(record).rstrip() + "\n",
        ),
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


def publish_decision_record_v2(
    authorization: Mapping[str, object],
    *,
    spec: TrackAAuthorizationSpec = TRACK_A_AUTHORIZATION_V2_SPEC,
) -> dict[str, object]:
    record = build_decision_record_v2(authorization, spec=spec)
    validate_decision_record_v2(record, spec=spec)
    _write_new_pair(record, spec=spec)
    return record


def load_decision_record_v2(
    *,
    spec: TrackAAuthorizationSpec = TRACK_A_AUTHORIZATION_V2_SPEC,
) -> dict[str, object]:
    record = load_json(spec.decision_json_path)
    return validate_decision_record_v2(record, spec=spec)
