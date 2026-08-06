"""Tests for the versioned Track A R4 v3 closure decision."""

from __future__ import annotations

import unittest
from pathlib import Path
from unittest.mock import patch

from src.evaluation.track_a_closure_v3 import (
    _FAILED_R3_V3_PATHS,
    _FAILED_R3_V4_PATHS,
    _HISTORICAL_V2_PATHS,
    _verify_r3_phase0_alignment,
    TRACK_A_R4_V3_SPEC,
    build_track_a_r4_v3_assessment,
    verify_failed_r3_v3_immutability,
    verify_failed_r3_v4_immutability,
    verify_historical_v2_immutability,
)
from src.evaluation.track_a_r3 import R3ValidationError


def _performance(*, runtime_safe: bool = True) -> dict[str, object]:
    def scenario(
        scenario_id: str,
        *,
        fail_closed: bool = False,
        repair_attempt_count: int = 0,
        secondary_usage_rate: float = 0.0,
    ) -> dict[str, object]:
        return {
            "scenario_id": scenario_id,
            "secondary_usage_rate": secondary_usage_rate,
            "fail_closed": fail_closed,
            "repair_attempt_count": repair_attempt_count,
            "unhandled_exception_count": 0,
            "within_overall_timeout": True,
        }

    return {
        "performance_gate": {"passed": True, "failures": []},
        "scenarios": [
            scenario(
                "primary_timeout_secondary",
                secondary_usage_rate=1.0,
            ),
            scenario(
                "both_fail_closed",
                fail_closed=runtime_safe,
            ),
            scenario("concurrent_busy"),
            scenario("citation_repair", repair_attempt_count=1),
            scenario(
                "citation_repair_failure",
                fail_closed=True,
                repair_attempt_count=1,
            ),
        ],
    }


def _ablation() -> dict[str, object]:
    return {
        "profiles": [
            {
                "ablation_id": "A0",
                "metrics": {"recall_at_k": 0.8, "mrr": 0.8},
            },
            {
                "ablation_id": "A5",
                "metrics": {"recall_at_k": 0.9, "mrr": 0.9},
            },
        ]
    }


def _human() -> dict[str, object]:
    return {
        "approval_id": "TRACK-A-HUMAN-V1",
        "status": "APPROVED",
    }


def _product(risk_id: str = "none") -> dict[str, object]:
    return {
        "approval_id": "TRACK-A-PRODUCT-V1",
        "decision": "APPROVED",
        "risk_acceptance_id": risk_id,
    }


def _risk() -> dict[str, object]:
    return {
        "risk_id": "TRACK-A-RISK-LATENCY-01",
        "gate_name": "R3 performance",
        "expires_at": "2099-01-01",
    }


class HistoricalImmutabilityTests(unittest.TestCase):
    def test_all_historical_v2_files_match_the_r4_v2_commit(self) -> None:
        self.assertEqual(
            verify_historical_v2_immutability(),
            len(_HISTORICAL_V2_PATHS),
        )

    def test_failed_r3_v3_files_match_the_evidence_commit(self) -> None:
        self.assertEqual(
            verify_failed_r3_v3_immutability(),
            len(_FAILED_R3_V3_PATHS),
        )

    def test_failed_r3_v4_files_match_the_evidence_commit(self) -> None:
        self.assertEqual(
            verify_failed_r3_v4_immutability(),
            len(_FAILED_R3_V4_PATHS),
        )

    def test_r3_and_phase0_source_tree_mismatch_is_blocking(self) -> None:
        r3_summary = {
            "identity": {
                "source": {
                    "tree": {
                        "sha256": "a" * 64,
                        "files": ["src/app.py"],
                    }
                }
            }
        }
        manifest = {
            "source_tree": {
                "sha256": "b" * 64,
                "files": ["src/app.py"],
            },
            "runtime_config": {
                "serving": {},
                "dense": {},
                "reranker": {},
            },
        }

        with self.assertRaisesRegex(R3ValidationError, "source trees differ"):
            _verify_r3_phase0_alignment(r3_summary, manifest, {})


class ClosureDecisionTests(unittest.TestCase):
    def _build(
        self,
        *,
        performance_passed: bool,
        risk: dict[str, object] | None,
        runtime_safe: bool = True,
    ) -> dict[str, object]:
        artifacts = iter(
            (
                _ablation(),
                {"metrics": {"answer_citation_coverage": 1.0}},
                _performance(runtime_safe=runtime_safe),
                {"profile_id": "track_a_balanced_v2"},
            )
        )
        product = _product("none" if risk is None else str(risk["risk_id"]))
        with (
            patch(
                "src.evaluation.track_a_closure_v3.verify_track_a_r0_freeze"
            ),
            patch(
                "src.evaluation.track_a_closure_v3."
                "verify_historical_v2_immutability",
                return_value=len(_HISTORICAL_V2_PATHS),
            ),
            patch(
                "src.evaluation.track_a_closure_v3."
                "verify_failed_r3_v3_immutability",
                return_value=len(_FAILED_R3_V3_PATHS),
            ),
            patch(
                "src.evaluation.track_a_closure_v3."
                "verify_failed_r3_v4_immutability",
                return_value=len(_FAILED_R3_V4_PATHS),
            ),
            patch(
                "src.evaluation.track_a_closure_v3."
                "verify_r1_artifact_provenance",
                return_value={"baseline_id": "track-a-pre-upgrade-v2"},
            ),
            patch(
                "src.evaluation.track_a_closure_v3."
                "validate_r3_evidence_bundle",
                return_value={
                    "identity": {"evidence_version": "v5"},
                    "performance_gate_passed": performance_passed,
                },
            ),
            patch(
                "src.evaluation.track_a_closure_v3.load_json",
                side_effect=lambda _path: next(artifacts),
            ),
            patch(
                "src.evaluation.track_a_closure_v3._approval_package",
                return_value=(_human(), product, risk),
            ),
            patch(
                "src.evaluation.track_a_closure_v3._verify_phase0_v3",
                return_value=(
                    {"baseline_id": "enterprise-phase0-v3"},
                    {},
                ),
            ),
            patch(
                "src.evaluation.track_a_closure_v3."
                "_verify_r3_phase0_alignment"
            ),
            patch(
                "src.evaluation.track_a_closure_v3.sha256_file",
                return_value="a" * 64,
            ),
            patch(
                "src.evaluation.track_a_closure_v3._artifact_identity",
                side_effect=lambda path: {
                    "path": Path(path).name,
                    "sha256": "a" * 64,
                    "bytes": 1,
                },
            ),
        ):
            return build_track_a_r4_v3_assessment(
                generated_at="2026-08-04T00:00:00+07:00"
            )

    def test_all_pass_without_risk_is_approve(self) -> None:
        assessment = self._build(performance_passed=True, risk=None)

        self.assertEqual(assessment["status"], "APPROVE")
        self.assertEqual(assessment["accepted_risks"], [])

    def test_waivable_performance_gap_requires_accepted_risk(self) -> None:
        assessment = self._build(
            performance_passed=False,
            risk=_risk(),
        )

        self.assertEqual(
            assessment["status"],
            "APPROVE_WITH_ACCEPTED_RISK",
        )

    def test_risk_cannot_override_runtime_safety_failure(self) -> None:
        assessment = self._build(
            performance_passed=False,
            risk=_risk(),
            runtime_safe=False,
        )

        self.assertEqual(assessment["status"], "NOT_APPROVED")

    def test_failed_performance_without_risk_fails_closed(self) -> None:
        with self.assertRaisesRegex(
            R3ValidationError,
            "requires matching risk",
        ):
            self._build(performance_passed=False, risk=None)


if __name__ == "__main__":
    unittest.main()
