"""Tests for fail-closed Track A Human, Product, and risk approvals."""

from __future__ import annotations

import copy
import unittest
from unittest.mock import patch

from src.evaluation.artifact_paths import logical_project_path
from src.evaluation.track_a_approval import (
    HUMAN_APPROVAL_SCHEMA_VERSION,
    PRODUCT_APPROVAL_SCHEMA_VERSION,
    RISK_ACCEPTANCE_SCHEMA_VERSION,
    TRACK_A_APPROVAL_V1_SPEC,
    validate_human_approval,
    validate_product_approval,
    validate_risk_acceptance,
)
from src.evaluation.track_a_r3 import (
    PROJECT_ROOT,
    R3_V2_SPEC,
    R3ValidationError,
    load_json,
    sha256_file,
)


def _boundary() -> dict[str, bool]:
    return {
        "raw_queries_stored": False,
        "answers_stored": False,
        "snippets_stored": False,
        "credentials_stored": False,
    }


def _person(name: str, role: str) -> dict[str, object]:
    return {
        "name": name,
        "role": role,
        "independent_from_engineering": True,
    }


def _human_artifact() -> dict[str, object]:
    answer = load_json(R3_V2_SPEC.answer_json_path)
    review = answer["human_review"]
    assert isinstance(review, dict)
    required_ids = review["required_case_ids"]
    assert isinstance(required_ids, list)
    public_cases = answer["cases"]
    assert isinstance(public_cases, list)
    categories = {
        case["case_id"]: case["category"]
        for case in public_cases
        if isinstance(case, dict)
    }
    return {
        "schema_version": HUMAN_APPROVAL_SCHEMA_VERSION,
        "approval_id": "TRACK-A-HUMAN-V1",
        "status": "APPROVED",
        "reviewed_at": "2026-08-04",
        "reviewer": _person("Domain Reviewer", "Domain Reviewer"),
        "answer_evidence": {
            "path": logical_project_path(R3_V2_SPEC.answer_json_path),
            "sha256": sha256_file(R3_V2_SPEC.answer_json_path),
        },
        "private_review_bundle": R3_V2_SPEC.private_review_path.relative_to(
            PROJECT_ROOT
        ).as_posix(),
        "required_case_count": len(required_ids),
        "cases": [
            {
                "case_id": case_id,
                "category": categories[case_id],
                "verdict": "PASS",
                "reason_code": "HUMAN_VERIFIED",
                "required_follow_up": "",
            }
            for case_id in required_ids
        ],
        "summary_reason_code": "ALL_REQUIRED_CASES_PASS",
        "data_boundary": _boundary(),
    }


def _product_artifact() -> dict[str, object]:
    required_paths = (
        R3_V2_SPEC.ablation_json_path,
        R3_V2_SPEC.answer_json_path,
        R3_V2_SPEC.performance_json_path,
        TRACK_A_APPROVAL_V1_SPEC.human_json_path,
    )
    return {
        "schema_version": PRODUCT_APPROVAL_SCHEMA_VERSION,
        "approval_id": "TRACK-A-PRODUCT-V1",
        "decision": "APPROVED",
        "decided_at": "2026-08-04",
        "owner": _person("Business Owner", "Product Owner"),
        "approved_profile": {
            "profile_id": R3_V2_SPEC.profile_id,
            "path": R3_V2_SPEC.profile_path.relative_to(
                PROJECT_ROOT
            ).as_posix(),
            "sha256": sha256_file(R3_V2_SPEC.profile_path),
        },
        "evidence_bundle": [
            {
                "path": logical_project_path(path),
                "sha256": "a" * 64,
            }
            for path in required_paths
        ],
        "intended_environment": "Controlled enterprise pilot",
        "limitations": ["Fail closed when evidence is insufficient."],
        "rollback_triggers": ["Any unsupported high-risk claim."],
        "risk_acceptance_id": "none",
        "data_boundary": _boundary(),
    }


def _risk_artifact() -> dict[str, object]:
    return {
        "schema_version": RISK_ACCEPTANCE_SCHEMA_VERSION,
        "risk_id": "TRACK-A-RISK-LATENCY-01",
        "status": "ACCEPTED",
        "gate_name": "R3 performance",
        "current_measurement": "3.1 seconds",
        "target": "3.0 seconds",
        "business_impact": "Minor response delay",
        "probability": "Medium",
        "severity": "Low",
        "compensating_controls": ["Fail closed within the overall timeout."],
        "monitoring_threshold": "p95 above 3.5 seconds",
        "rollback_threshold": "p95 above 4.0 seconds",
        "scope": "Controlled enterprise pilot",
        "expires_at": "2099-01-01",
        "owner": {
            **_person("Engineering Owner", "AI Engineer"),
            "independent_from_engineering": False,
        },
        "approver": _person("Business Owner", "Product Owner"),
        "remediation_backlog": "TRACK-A-PERF-01",
        "data_boundary": _boundary(),
    }


@unittest.skipUnless(
    R3_V2_SPEC.private_review_path.is_file(),
    "Owner-only Human-review evidence is unavailable.",
)
class HumanApprovalTests(unittest.TestCase):
    def test_approved_review_covers_exact_required_case_order(self) -> None:
        artifact = _human_artifact()

        validated = validate_human_approval(
            artifact,
            r3_spec=R3_V2_SPEC,
        )

        self.assertEqual(validated["status"], "APPROVED")
        self.assertGreaterEqual(validated["required_case_count"], 20)

    def test_approved_review_rejects_one_failed_case(self) -> None:
        artifact = _human_artifact()
        cases = artifact["cases"]
        assert isinstance(cases, list) and isinstance(cases[0], dict)
        cases[0]["verdict"] = "FAIL_CITATION"

        with self.assertRaisesRegex(R3ValidationError, "case fails"):
            validate_human_approval(artifact, r3_spec=R3_V2_SPEC)


class ProductApprovalTests(unittest.TestCase):
    @patch("src.evaluation.track_a_approval._evidence_reference")
    def test_product_approval_requires_complete_bundle(
        self,
        evidence_reference,
    ) -> None:
        evidence_reference.side_effect = lambda value, _label: dict(value)
        artifact = _product_artifact()

        validated = validate_product_approval(
            artifact,
            r3_spec=R3_V2_SPEC,
        )

        self.assertEqual(validated["decision"], "APPROVED")

        incomplete = copy.deepcopy(artifact)
        evidence = incomplete["evidence_bundle"]
        assert isinstance(evidence, list)
        evidence.pop()
        with self.assertRaisesRegex(R3ValidationError, "incomplete"):
            validate_product_approval(
                incomplete,
                r3_spec=R3_V2_SPEC,
            )


class RiskAcceptanceTests(unittest.TestCase):
    def test_latency_risk_is_time_bounded_and_accepted(self) -> None:
        validated = validate_risk_acceptance(_risk_artifact())

        self.assertEqual(validated["gate_name"], "R3 performance")

    def test_non_waivable_safety_gate_is_rejected(self) -> None:
        artifact = _risk_artifact()
        artifact["gate_name"] = "R3 final-answer quality"

        with self.assertRaisesRegex(R3ValidationError, "non-waivable"):
            validate_risk_acceptance(artifact)


if __name__ == "__main__":
    unittest.main()
