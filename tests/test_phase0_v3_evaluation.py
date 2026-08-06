"""Tests for the approved-source Enterprise Phase 0 v3 checkpoint."""

from __future__ import annotations

import unittest
from unittest.mock import patch

from src.evaluation.phase0 import (
    PHASE0_V2_SPEC,
    PHASE0_V3_SPEC,
)
from src.evaluation.run_phase0_v3 import main


class Phase0V3ContractTests(unittest.TestCase):
    def test_v3_uses_new_immutable_identities_and_paths(self) -> None:
        self.assertEqual(PHASE0_V3_SPEC.baseline_id, "enterprise-phase0-v3")
        self.assertEqual(
            PHASE0_V3_SPEC.manifest_schema_version,
            "enterprise-phase0-manifest-v3",
        )
        self.assertEqual(
            PHASE0_V3_SPEC.report_schema_version,
            "enterprise-phase0-baseline-report-v3",
        )
        self.assertNotEqual(
            PHASE0_V3_SPEC.manifest_path,
            PHASE0_V2_SPEC.manifest_path,
        )
        self.assertNotEqual(
            PHASE0_V3_SPEC.results_json_path,
            PHASE0_V2_SPEC.results_json_path,
        )
        self.assertTrue(PHASE0_V3_SPEC.include_remediation_config)

    @patch("src.evaluation.run_phase0_v3.run_phase0", return_value=0)
    def test_v3_entrypoint_delegates_to_shared_runner(
        self,
        run_phase0_mock,
    ) -> None:
        result = main(["--verify-manifest-only"])

        self.assertEqual(result, 0)
        run_phase0_mock.assert_called_once_with(
            ["--verify-manifest-only"],
            spec=PHASE0_V3_SPEC,
        )


if __name__ == "__main__":
    unittest.main()
