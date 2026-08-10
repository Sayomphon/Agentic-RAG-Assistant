"""Tests for organized evaluation artifact path compatibility."""

from __future__ import annotations

import unittest
from pathlib import Path

from src.evaluation.artifact_paths import (
    PROJECT_ROOT,
    TRACK_A_RELEASE_ROOT,
    logical_project_path,
    resolve_project_path,
    track_a_release_artifact,
)


class ArtifactPathTests(unittest.TestCase):
    def test_legacy_release_path_resolves_to_archive(self) -> None:
        path = resolve_project_path("phase0_v3_baseline_results.json")

        self.assertEqual(
            path,
            TRACK_A_RELEASE_ROOT / "phase0_v3_baseline_results.json",
        )
        self.assertTrue(path.is_file())

    def test_release_path_round_trips_to_stable_logical_identity(self) -> None:
        path = track_a_release_artifact("track_a_answer_results_v5.json")

        self.assertEqual(
            logical_project_path(path),
            "track_a_answer_results_v5.json",
        )

    def test_regular_project_path_is_not_remapped(self) -> None:
        self.assertEqual(
            resolve_project_path("docs/RETRIEVER_CONTRACT.md"),
            PROJECT_ROOT / "docs/RETRIEVER_CONTRACT.md",
        )

    def test_path_traversal_is_rejected(self) -> None:
        with self.assertRaisesRegex(ValueError, "within the project"):
            resolve_project_path(Path("..") / "outside.json")

    def test_unknown_release_artifact_is_rejected(self) -> None:
        with self.assertRaisesRegex(ValueError, "Unknown evaluation artifact"):
            track_a_release_artifact("track_a_unreleased_results_v6.json")


if __name__ == "__main__":
    unittest.main()
