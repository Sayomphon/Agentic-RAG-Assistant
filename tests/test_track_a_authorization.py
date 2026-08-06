"""Tests for Track A M5 closure authorization."""

from __future__ import annotations

import copy
import unittest
from unittest.mock import patch

from src.evaluation.track_a_authorization import (
    DECISION_RECORD_SCHEMA_VERSION,
    build_decision_record_v2,
    render_decision_record_v2,
    validate_authorization_input,
)
from src.evaluation.track_a_r3 import R3ValidationError


def _boundary() -> dict[str, bool]:
    return {
        "raw_queries_stored": False,
        "answers_stored": False,
        "snippets_stored": False,
        "credentials_stored": False,
    }


def _authorization() -> dict[str, object]:
    return {
        "decision_id": "TRACK-A-DECISION-V2",
        "authorized_at": "2026-08-04",
        "authorizer": {
            "name": "Release Authority",
            "role": "PR Maintainer",
            "independent_from_engineering": True,
        },
        "tag_candidate": "track-a-v1.0.0",
        "r3_v2_to_v5_summary": "All blocking answer gates passed.",
        "failed_r3_v3_resolution": "Structured repair remediated four cases.",
        "failed_r3_v4_resolution": "Language and claim filtering were added.",
        "phase0_v2_to_v3_summary": "Final source identity was regenerated.",
        "performance_discrepancy_resolution": "Methodology was versioned.",
        "data_boundary": _boundary(),
    }


def _closure(
    *,
    status: str = "APPROVE",
    waived_gate: str | None = None,
) -> dict[str, object]:
    risk_id = (
        "TRACK-A-RISK-LATENCY-01"
        if status == "APPROVE_WITH_ACCEPTED_RISK"
        else None
    )
    gates = [
        {
            "name": "R3 final-answer quality",
            "passed": True,
            "waived": False,
        },
        {
            "name": waived_gate or "R3 performance",
            "passed": True,
            "waived": waived_gate is not None,
        },
    ]
    return {
        "status": status,
        "parent_plan_update_eligible": True,
        "selected_profile": "track_a_balanced_v2",
        "identity": {
            "source": {"commit": "a" * 40},
        },
        "gates": gates,
        "accepted_risks": (
            []
            if risk_id is None
            else [
                {
                    "risk_id": risk_id,
                    "gate_name": "R3 performance",
                    "expires_at": "2099-01-01",
                }
            ]
        ),
        "approvals": {
            "human": {
                "approval_id": "TRACK-A-HUMAN-V1",
                "status": "APPROVED",
            },
            "product": {
                "approval_id": "TRACK-A-PRODUCT-V1",
                "decision": "APPROVED",
            },
        },
    }


class AuthorizationInputTests(unittest.TestCase):
    def test_explicit_independent_authorization_is_valid(self) -> None:
        validated = validate_authorization_input(_authorization())

        self.assertEqual(validated["tag_candidate"], "track-a-v1.0.0")

    def test_engineering_self_authorization_is_rejected(self) -> None:
        authorization = _authorization()
        authorizer = authorization["authorizer"]
        assert isinstance(authorizer, dict)
        authorizer["independent_from_engineering"] = False

        with self.assertRaisesRegex(R3ValidationError, "independent"):
            validate_authorization_input(authorization)


class DecisionRecordTests(unittest.TestCase):
    @patch(
        "src.evaluation.track_a_authorization.sha256_file",
        return_value="b" * 64,
    )
    @patch(
        "src.evaluation.track_a_authorization."
        "verify_track_a_r4_v3_assessment",
    )
    def test_approved_closure_grants_exact_commit_authorization(
        self,
        verify_assessment,
        _sha256,
    ) -> None:
        verify_assessment.return_value = _closure()

        record = build_decision_record_v2(_authorization())

        self.assertEqual(
            record["schema_version"],
            DECISION_RECORD_SCHEMA_VERSION,
        )
        self.assertEqual(record["recommendation"], "APPROVE")
        self.assertTrue(record["merge_authorization_granted"])
        self.assertEqual(record["source_commit"], "a" * 40)
        report = render_decision_record_v2(record)
        self.assertIn("- R4 closure authorization: `granted`", report)

    @patch(
        "src.evaluation.track_a_authorization.sha256_file",
        return_value="b" * 64,
    )
    @patch(
        "src.evaluation.track_a_authorization."
        "verify_track_a_r4_v3_assessment",
    )
    def test_performance_risk_is_preserved_in_decision(
        self,
        verify_assessment,
        _sha256,
    ) -> None:
        verify_assessment.return_value = _closure(
            status="APPROVE_WITH_ACCEPTED_RISK",
            waived_gate="R3 performance",
        )

        record = build_decision_record_v2(_authorization())

        self.assertEqual(
            record["recommendation"],
            "APPROVE_WITH_ACCEPTED_RISK",
        )
        self.assertEqual(
            record["accepted_risk_ids"],
            ["TRACK-A-RISK-LATENCY-01"],
        )

    @patch(
        "src.evaluation.track_a_authorization."
        "verify_track_a_r4_v3_assessment",
    )
    def test_non_performance_waiver_cannot_authorize_merge(
        self,
        verify_assessment,
    ) -> None:
        closure = _closure(
            status="APPROVE_WITH_ACCEPTED_RISK",
            waived_gate="R3 final-answer quality",
        )
        verify_assessment.return_value = closure

        with self.assertRaisesRegex(R3ValidationError, "non-performance"):
            build_decision_record_v2(_authorization())

    @patch(
        "src.evaluation.track_a_authorization."
        "verify_track_a_r4_v3_assessment",
    )
    def test_not_approved_r4_cannot_authorize_merge(
        self,
        verify_assessment,
    ) -> None:
        closure = copy.deepcopy(_closure())
        closure["status"] = "NOT_APPROVED"
        closure["parent_plan_update_eligible"] = False
        verify_assessment.return_value = closure

        with self.assertRaisesRegex(R3ValidationError, "requires R4 status"):
            build_decision_record_v2(_authorization())


if __name__ == "__main__":
    unittest.main()
