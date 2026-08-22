"""Tests for strict, security-relevant configuration parsing."""

from __future__ import annotations

import json
import os
import unittest
from pathlib import Path
from unittest.mock import patch

from src.config import (
    ENTERPRISE_DENSE_MIN_SCORE,
    HYBRID_MIN_COSINE,
    _RETRIEVAL_PROFILES,
    _env_bounded_float,
    _env_choice,
    _env_csv,
    _env_non_blank,
    _env_non_negative_int,
    _env_optional_float,
    _env_positive_float,
    _env_positive_int,
    _env_revision,
)


class OptionalFloatConfigTests(unittest.TestCase):
    def test_missing_or_blank_value_uses_the_reviewed_default(self) -> None:
        with patch.dict(os.environ, {}, clear=True):
            self.assertEqual(_env_optional_float("TEST_GATE", 0.01), 0.01)
        with patch.dict(os.environ, {"TEST_GATE": "  "}, clear=True):
            self.assertEqual(_env_optional_float("TEST_GATE", 0.01), 0.01)

    def test_explicit_disable_sentinel_returns_none(self) -> None:
        for value in ("none", "off", "disabled"):
            with self.subTest(value=value):
                with patch.dict(
                    os.environ,
                    {"TEST_GATE": value},
                    clear=True,
                ):
                    self.assertIsNone(
                        _env_optional_float("TEST_GATE", 0.01)
                    )

    def test_non_finite_value_is_rejected(self) -> None:
        with patch.dict(
            os.environ,
            {"TEST_GATE": "nan"},
            clear=True,
        ):
            with self.assertRaisesRegex(ValueError, "finite"):
                _env_optional_float("TEST_GATE", 0.01)


class CsvConfigTests(unittest.TestCase):
    def test_values_are_trimmed_and_empty_group_list_can_be_explicit(self) -> None:
        with patch.dict(os.environ, {"TEST_CSV": " hr, พนักงาน "}, clear=True):
            self.assertEqual(_env_csv("TEST_CSV", ""), ("hr", "พนักงาน"))
        with patch.dict(os.environ, {"TEST_CSV": ""}, clear=True):
            self.assertEqual(_env_csv("TEST_CSV", "", allow_empty=True), ())

    def test_blank_member_is_rejected(self) -> None:
        with patch.dict(os.environ, {"TEST_CSV": "hr,,finance"}, clear=True):
            with self.assertRaises(ValueError):
                _env_csv("TEST_CSV", "")


class PositiveConfigTests(unittest.TestCase):
    def test_positive_values_are_accepted(self) -> None:
        with patch.dict(os.environ, {"TEST_INT": "64", "TEST_FLOAT": "5.5"}, clear=True):
            self.assertEqual(_env_positive_int("TEST_INT", 1), 64)
            self.assertEqual(_env_positive_float("TEST_FLOAT", 1.0), 5.5)

    def test_zero_negative_and_non_finite_values_are_rejected(self) -> None:
        for raw in ("0", "-1"):
            with patch.dict(os.environ, {"TEST_INT": raw}, clear=True):
                with self.assertRaisesRegex(ValueError, "greater than zero"):
                    _env_positive_int("TEST_INT", 1)
        for raw in ("0", "nan", "inf"):
            with patch.dict(os.environ, {"TEST_FLOAT": raw}, clear=True):
                with self.assertRaisesRegex(ValueError, "positive finite"):
                    _env_positive_float("TEST_FLOAT", 1.0)

    def test_non_negative_integer_allows_zero_and_rejects_negative(self) -> None:
        with patch.dict(os.environ, {"TEST_RETRIES": "0"}, clear=True):
            self.assertEqual(_env_non_negative_int("TEST_RETRIES", 2), 0)
        with patch.dict(os.environ, {"TEST_RETRIES": "-1"}, clear=True):
            with self.assertRaisesRegex(ValueError, "must not be negative"):
                _env_non_negative_int("TEST_RETRIES", 2)

    def test_bounded_float_accepts_edges_and_rejects_out_of_range(self) -> None:
        for raw in ("0", "1"):
            with patch.dict(os.environ, {"TEST_RATIO": raw}, clear=True):
                self.assertEqual(
                    _env_bounded_float(
                        "TEST_RATIO",
                        0.5,
                        minimum=0.0,
                        maximum=1.0,
                    ),
                    float(raw),
                )
        with patch.dict(os.environ, {"TEST_RATIO": "1.1"}, clear=True):
            with self.assertRaisesRegex(ValueError, "between"):
                _env_bounded_float(
                    "TEST_RATIO",
                    0.5,
                    minimum=0.0,
                    maximum=1.0,
                )

    def test_non_blank_string_rejects_whitespace(self) -> None:
        with patch.dict(os.environ, {"TEST_NAME": "  "}, clear=True):
            with self.assertRaisesRegex(ValueError, "must not be blank"):
                _env_non_blank("TEST_NAME", "default")


class RetrievalProfileConfigTests(unittest.TestCase):
    def test_enterprise_hybrid_uses_the_measured_hybrid_dense_gate(self) -> None:
        """Keep the protected Hybrid default separate from dense-only Qdrant."""
        if "ENTERPRISE_DENSE_MIN_SCORE" not in os.environ:
            self.assertEqual(ENTERPRISE_DENSE_MIN_SCORE, HYBRID_MIN_COSINE)

    def test_keyword_safe_is_the_runtime_fallback(self) -> None:
        profile = _RETRIEVAL_PROFILES["keyword_safe"]

        self.assertEqual(profile.search_mode, "keyword")
        self.assertEqual(profile.reranker_failure_policy, "fail_closed")

    def test_historical_v1_profile_remains_reproducible(self) -> None:
        profile = _RETRIEVAL_PROFILES["track_a_balanced_v1"]

        self.assertEqual(profile.search_mode, "hybrid")
        self.assertEqual(profile.candidate_k, 12)
        self.assertEqual(profile.top_k, 6)
        self.assertEqual(profile.hybrid_min_cosine, 0.20)
        self.assertEqual(profile.reranker_min_score, 0.01)
        self.assertEqual(profile.reranker_batch_size, 4)
        self.assertEqual(profile.reranker_max_length, 512)
        self.assertEqual(profile.reranker_timeout_seconds, 10.0)
        self.assertEqual(profile.max_context_chars, 6_000)
        self.assertEqual(profile.reranker_failure_policy, "fail_closed")
        self.assertEqual(profile.secondary_policy, "all_supported")

    def test_approved_v2_profile_is_authoritative_and_bounded(self) -> None:
        profile = _RETRIEVAL_PROFILES["track_a_balanced_v2"]

        self.assertEqual(profile.candidate_k, 10)
        self.assertEqual(profile.top_k, 6)
        self.assertEqual(profile.reranker_batch_size, 4)
        self.assertEqual(profile.reranker_max_length, 128)
        self.assertEqual(profile.reranker_min_score, 0.01)
        self.assertEqual(
            profile.secondary_policy,
            "emergency_low_risk_only",
        )

    def test_approved_v2_document_matches_runtime_profile(self) -> None:
        project_root = Path(__file__).resolve().parents[1]
        payload = json.loads(
            (
                project_root
                / "src"
                / "evaluation"
                / "configs"
                / "track_a_balanced_v2.json"
            ).read_text(encoding="utf-8")
        )
        profile = _RETRIEVAL_PROFILES["track_a_balanced_v2"]

        self.assertEqual(payload["schema_version"], "track-a-runtime-profile-v2")
        self.assertEqual(payload["profile_id"], "track_a_balanced_v2")
        self.assertEqual(payload["candidate_k"], profile.candidate_k)
        self.assertEqual(payload["top_k"], profile.top_k)
        self.assertEqual(
            payload["reranker_max_length"],
            profile.reranker_max_length,
        )
        self.assertEqual(
            payload["secondary_policy"],
            profile.secondary_policy,
        )
        self.assertRegex(
            payload["reranker_model_revision"],
            r"^[0-9a-f]{40}$",
        )
        self.assertRegex(
            payload["secondary_model_revision"],
            r"^[0-9a-f]{40}$",
        )
        self.assertTrue(
            payload["selection_evidence"]["requires_r3_v3_before_approval"]
        )

    def test_explicit_enumerated_override_is_validated(self) -> None:
        allowed = frozenset({"fail_closed", "fusion_order"})
        with patch.dict(
            os.environ,
            {"TEST_POLICY": "FUSION_ORDER"},
            clear=True,
        ):
            self.assertEqual(
                _env_choice("TEST_POLICY", "fail_closed", allowed),
                "fusion_order",
            )
        with patch.dict(
            os.environ,
            {"TEST_POLICY": "unsafe"},
            clear=True,
        ):
            with self.assertRaisesRegex(ValueError, "TEST_POLICY"):
                _env_choice("TEST_POLICY", "fail_closed", allowed)

    def test_model_revision_requires_a_full_immutable_commit(self) -> None:
        revision = "a" * 40
        with patch.dict(
            os.environ,
            {"TEST_REVISION": revision},
            clear=True,
        ):
            self.assertEqual(
                _env_revision("TEST_REVISION", "b" * 40),
                revision,
            )
        with patch.dict(
            os.environ,
            {"TEST_REVISION": "main"},
            clear=True,
        ):
            with self.assertRaisesRegex(ValueError, "40-character"):
                _env_revision("TEST_REVISION", "b" * 40)

    def test_env_example_and_readme_name_the_same_official_profile(self) -> None:
        project_root = Path(__file__).resolve().parents[1]
        env_example = (project_root / ".env.example").read_text(
            encoding="utf-8"
        )
        readme = (project_root / "README.md").read_text(encoding="utf-8")

        self.assertIn("RETRIEVAL_PROFILE=track_a_balanced_v2", env_example)
        self.assertIn("RERANKER_FAILURE_POLICY=fail_closed", env_example)
        self.assertIn("ENTERPRISE_DENSE_MIN_SCORE=0.20", env_example)
        self.assertIn(
            "RERANKER_FALLBACK_MODEL_REVISION="
            "2cfc18c9415c912f9d8155881c133215df768a70",
            env_example,
        )
        self.assertIn("RETRIEVAL_PROFILE=track_a_balanced_v2", readme)
        self.assertIn("explicit env var > named profile", readme)


if __name__ == "__main__":
    unittest.main()
