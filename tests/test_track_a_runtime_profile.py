"""Tests for approved Track A runtime activation and drift detection."""

from __future__ import annotations

import io
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import patch

from src.evaluation.verify_track_a_runtime import (
    APPROVED_PROFILE_ID,
    APPROVED_PROFILE_SHA256,
    ApprovedRuntimeMismatch,
    ProfileMismatch,
    approved_runtime_settings,
    effective_runtime_settings,
    find_profile_mismatches,
    load_approved_profile,
    main,
    verify_approved_runtime,
)


class ApprovedRuntimeProfileTests(unittest.TestCase):
    def test_approved_profile_identity_and_runtime_projection_are_complete(
        self,
    ) -> None:
        profile = load_approved_profile()
        expected = approved_runtime_settings(profile)

        self.assertEqual(profile["profile_id"], APPROVED_PROFILE_ID)
        self.assertRegex(APPROVED_PROFILE_SHA256, r"^[0-9a-f]{64}$")
        self.assertEqual(expected["candidate_k"], 10)
        self.assertEqual(expected["top_k"], 6)
        self.assertEqual(expected["reranker_max_length"], 128)
        self.assertEqual(expected["reranker_failure_policy"], "fail_closed")
        self.assertEqual(
            expected["secondary_policy"],
            "emergency_low_risk_only",
        )
        self.assertEqual(set(expected), set(effective_runtime_settings()))

    def test_matching_snapshot_passes_without_provider_calls(self) -> None:
        expected = approved_runtime_settings(load_approved_profile())

        verified = verify_approved_runtime(effective=expected)

        self.assertEqual(verified, expected)

    def test_modified_profile_is_rejected_before_runtime_comparison(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            modified = Path(directory) / "track_a_balanced_v2.json"
            modified.write_text("{}\n", encoding="utf-8")

            with self.assertRaisesRegex(ValueError, "SHA-256"):
                load_approved_profile(modified)

    def test_drift_reports_only_allowlisted_setting_names(self) -> None:
        expected = approved_runtime_settings(load_approved_profile())
        actual = dict(expected)
        actual["retrieval_profile"] = "private-profile-name"
        actual["candidate_k"] = 999

        mismatches = find_profile_mismatches(expected, actual)

        self.assertEqual(
            [mismatch.setting for mismatch in mismatches],
            ["retrieval_profile", "candidate_k"],
        )
        with self.assertRaisesRegex(
            ApprovedRuntimeMismatch,
            "retrieval_profile, candidate_k",
        ):
            verify_approved_runtime(effective=actual)

    @patch(
        "src.evaluation.verify_track_a_runtime.verify_approved_runtime",
        return_value={},
    )
    def test_cli_returns_success_for_approved_runtime(self, _verify) -> None:
        with redirect_stdout(io.StringIO()):
            self.assertEqual(main(), 0)

    @patch(
        "src.evaluation.verify_track_a_runtime.verify_approved_runtime",
        side_effect=ApprovedRuntimeMismatch(
            (
                ProfileMismatch(
                    setting="candidate_k",
                    expected=10,
                    actual=12,
                ),
            )
        ),
    )
    def test_cli_returns_failure_for_runtime_drift(self, _verify) -> None:
        with redirect_stderr(io.StringIO()):
            self.assertEqual(main(), 1)


if __name__ == "__main__":
    unittest.main()
