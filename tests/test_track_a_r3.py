"""Tests for the shared Track A R3 evidence and ablation contracts."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from src.evaluation.run_track_a_ablation import ablation_profiles
from src.evaluation.run_track_a_performance import (
    _benchmark_citation_repair,
    _scenarios_for_spec,
)
from src.evaluation.track_a_r3 import (
    R3_V2_SPEC,
    R3_V3_SPEC,
    R3_V4_SPEC,
    R3_V5_SPEC,
    R3ValidationError,
    evidence_identity,
    normalized_rss_mb,
    resolve_r3_spec,
    selected_profile,
    validate_r3_evidence_bundle,
    validate_published_artifact,
    write_private_review_bundle,
)


class R3EvidenceContractTests(unittest.TestCase):
    def test_ablation_matrix_is_complete_and_profile_ids_are_unique(self) -> None:
        profiles = ablation_profiles()

        self.assertEqual(
            [profile.ablation_id for profile in profiles],
            [f"A{index}" for index in range(8)],
        )
        self.assertEqual(len({profile.profile_id for profile in profiles}), 8)
        for profile in profiles:
            self.assertIn(f"c{profile.candidate_k}", profile.profile_id)
            self.assertIn(f"k{profile.top_k}", profile.profile_id)
            self.assertIn(f"rr{profile.reranker_role}", profile.profile_id)
            self.assertIn(f"failure{profile.failure_mode}", profile.profile_id)

    def test_selected_profile_matches_controlled_identity(self) -> None:
        profile = selected_profile()
        identity = evidence_identity()

        self.assertEqual(profile["profile_id"], "track_a_balanced_v1")
        self.assertEqual(profile["top_k"], identity["top_k"])
        self.assertEqual(identity["dataset"]["case_count"], 40)  # type: ignore[index]
        self.assertEqual(len(identity["dataset"]["sha256"]), 64)  # type: ignore[index]
        self.assertEqual(len(identity["corpus"]["sha256"]), 64)  # type: ignore[index]

    def test_published_artifact_rejects_raw_content_and_credentials(self) -> None:
        for payload in (
            {"query": "private"},
            {"nested": {"document_body": "private"}},
            {"answer": "private"},
            {"safe": "sk-secretmaterial123"},
        ):
            with self.subTest(payload=payload):
                with self.assertRaises(R3ValidationError):
                    validate_published_artifact(payload)

    def test_published_artifact_allows_sanitized_case_metadata(self) -> None:
        validate_published_artifact(
            {
                "case_id": "th_leave_01",
                "expected_titles": ["Leave Policy"],
                "raw_queries_stored": False,
                "document_bodies_stored": False,
                "answer_citation_validity": 1.0,
            }
        )

    def test_ram_units_are_normalized_across_macos_and_linux(self) -> None:
        self.assertEqual(normalized_rss_mb(1024 * 1024, "Darwin"), 1.0)
        self.assertEqual(normalized_rss_mb(1024, "Linux"), 1.0)

    def test_v3_spec_uses_candidate_profile_and_independent_outputs(self) -> None:
        profile = selected_profile(R3_V3_SPEC)
        profiles = ablation_profiles(R3_V3_SPEC)

        self.assertEqual(resolve_r3_spec("v3"), R3_V3_SPEC)
        self.assertEqual(profile["profile_id"], "track_a_balanced_v2")
        self.assertEqual(profile["candidate_k"], 10)
        self.assertEqual(profiles[5].candidate_k, 10)
        self.assertNotEqual(
            R3_V3_SPEC.answer_json_path,
            R3_V2_SPEC.answer_json_path,
        )
        self.assertEqual(len(_scenarios_for_spec(R3_V3_SPEC)), 12)

    def test_v4_spec_preserves_failed_v3_and_uses_new_metric_identity(self) -> None:
        self.assertEqual(resolve_r3_spec("v4"), R3_V4_SPEC)
        self.assertEqual(R3_V4_SPEC.profile_id, R3_V3_SPEC.profile_id)
        self.assertNotEqual(R3_V4_SPEC.metric_version, R3_V3_SPEC.metric_version)
        self.assertNotEqual(
            R3_V4_SPEC.answer_json_path,
            R3_V3_SPEC.answer_json_path,
        )
        self.assertEqual(len(_scenarios_for_spec(R3_V4_SPEC)), 12)

    def test_v5_spec_preserves_failed_v4_and_uses_new_metric_identity(self) -> None:
        self.assertEqual(resolve_r3_spec("v5"), R3_V5_SPEC)
        self.assertEqual(R3_V5_SPEC.profile_id, R3_V4_SPEC.profile_id)
        self.assertNotEqual(R3_V5_SPEC.metric_version, R3_V4_SPEC.metric_version)
        self.assertNotEqual(
            R3_V5_SPEC.answer_json_path,
            R3_V4_SPEC.answer_json_path,
        )
        self.assertEqual(len(_scenarios_for_spec(R3_V5_SPEC)), 12)

    def test_v3_bundle_fails_closed_while_artifacts_are_missing(self) -> None:
        with self.assertRaises(R3ValidationError):
            validate_r3_evidence_bundle(R3_V3_SPEC)

    def test_repair_performance_scenarios_are_bounded_and_fail_closed(self) -> None:
        success = _benchmark_citation_repair(should_succeed=True)
        failure = _benchmark_citation_repair(should_succeed=False)

        self.assertEqual(success.repair_attempt_count, 1)
        self.assertFalse(success.fail_closed)
        self.assertEqual(failure.repair_attempt_count, 1)
        self.assertTrue(failure.fail_closed)

    def test_private_review_bundle_is_owner_only_and_immutable(self) -> None:
        cache_root = R3_V3_SPEC.private_review_path.parent
        with tempfile.TemporaryDirectory(dir=cache_root) as directory:
            path = Path(directory) / "review.json"
            write_private_review_bundle(path, {"query": "private"})

            self.assertEqual(path.stat().st_mode & 0o777, 0o600)
            with self.assertRaises(FileExistsError):
                write_private_review_bundle(path, {"query": "changed"})


if __name__ == "__main__":
    unittest.main()
