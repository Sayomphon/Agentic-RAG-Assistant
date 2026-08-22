"""Tests for the versioned Phase 4 continuous evaluation catalog."""

from __future__ import annotations

import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from src.evaluation.continuous import (
    DATASET_VERSION,
    EXTENSION_PATH,
    MANIFEST_PATH,
    evaluate_continuous,
    evaluate_extension,
    load_extension_cases,
    main,
    validate_catalog,
    validate_extension_cases,
    write_reports,
)
from src.retrievers.base import Chunk, ScoredChunk, load_chunks


class _RankedRetriever:
    """Return deterministic title rankings for metric contract tests."""

    def __init__(self, rankings: dict[str, tuple[str, ...]]) -> None:
        """Store one immutable ranking per synthetic query."""
        self._rankings = rankings

    def search(self, query: str, top_k: int) -> list[ScoredChunk]:
        """Return at most ``top_k`` synthetic hits in declared order."""
        return [
            ScoredChunk(
                chunk=Chunk(title=title, text="Evidence", index=index),
                score=1.0 / (index + 1),
                source="bm25",
            )
            for index, title in enumerate(self._rankings.get(query, ())[:top_k])
        ]


class Phase4CatalogTests(unittest.TestCase):
    def test_catalog_composes_120_unique_versioned_cases(self) -> None:
        catalog = validate_catalog()

        self.assertEqual(catalog["source_counts"], {
            "track_a_quality": 40,
            "phase2_security": 55,
            "phase4_extension": 25,
        })
        self.assertEqual(sum(catalog["source_counts"].values()), 120)
        self.assertEqual(set(catalog["extension_counts"].values()), {5})
        self.assertGreaterEqual(catalog["coverage_counts"]["thai_or_mixed"], 20)
        self.assertEqual(catalog["coverage_counts"]["cross_tenant"], 10)

    def test_extension_validator_rejects_duplicate_query(self) -> None:
        cases = load_extension_cases()
        duplicate = [dict(case) for case in cases]
        duplicate[1]["query"] = duplicate[0]["query"]

        with self.assertRaisesRegex(ValueError, "invalid query"):
            validate_extension_cases(
                duplicate,  # type: ignore[arg-type]
                valid_titles={chunk.title for chunk in load_chunks()},
            )

    def test_manifest_and_extension_are_separate_versioned_files(self) -> None:
        self.assertTrue(MANIFEST_PATH.is_file())
        self.assertTrue(EXTENSION_PATH.is_file())
        self.assertNotEqual(MANIFEST_PATH, EXTENSION_PATH)
        self.assertEqual(DATASET_VERSION, "enterprise-phase4-v2")
        self.assertEqual(MANIFEST_PATH.name, "enterprise_phase4_v2.manifest.json")


class Phase4EvaluationTests(unittest.TestCase):
    def test_extension_reports_binary_ndcg_without_duplicate_credit(self) -> None:
        cases = [
            {
                "id": "p4_metric_answerable",
                "category": "multi_section",
                "language": "en",
                "query": "answerable",
                "expected_titles": ["Policy A", "Policy B"],
            },
            {
                "id": "p4_metric_negative",
                "category": "negative",
                "language": "en",
                "query": "negative",
                "expected_titles": [],
            },
        ]
        retriever = _RankedRetriever(
            {
                "answerable": ("Policy A", "Policy A", "Policy B"),
                "negative": (),
            }
        )

        metrics = evaluate_extension(cases, retriever=retriever)  # type: ignore[arg-type]

        self.assertEqual(metrics["recall_at_k"], 1.0)
        self.assertEqual(metrics["mrr"], 1.0)
        self.assertEqual(metrics["ndcg_at_k"], 0.919721)
        self.assertEqual(metrics["not_found_precision"], 1.0)

    def test_provider_free_evaluation_passes_all_quality_and_security_gates(self) -> None:
        report = evaluate_continuous()

        self.assertTrue(report["passed"])
        self.assertTrue(all(report["gates"].values()))
        self.assertEqual(report["quality"]["phase2_enterprise"]["ndcg_at_10"], 1.0)
        self.assertTrue(report["gates"]["phase2_ndcg"])
        self.assertEqual(report["security"]["acl_leakage_count"], 0)
        self.assertEqual(report["security"]["cross_tenant_leakage_count"], 0)

    def test_ndcg_regression_blocks_the_continuous_gate(self) -> None:
        regressed = {
            "case_count": 25,
            "recall_at_k": 1.0,
            "mrr": 1.0,
            "ndcg_at_k": 0.9,
            "precision_at_k": 1.0,
            "not_found_precision": 1.0,
            "citation_header_validity": 1.0,
        }
        with patch(
            "src.evaluation.continuous.evaluate_extension",
            return_value=regressed,
        ):
            report = evaluate_continuous()

        self.assertFalse(report["passed"])
        self.assertFalse(report["gates"]["extension_ndcg"])

    def test_published_report_is_aggregate_only(self) -> None:
        report = evaluate_continuous()
        rendered = json.dumps(report, ensure_ascii=False)
        first_query = load_extension_cases()[0]["query"]

        self.assertNotIn(first_query, rendered)
        for forbidden in (
            '"query"',
            '"answer"',
            '"snippet"',
            '"user_id"',
            '"tenant_id"',
            '"acl_groups"',
        ):
            self.assertNotIn(forbidden, rendered)

    def test_writer_refuses_to_overwrite_versioned_evidence(self) -> None:
        report = evaluate_continuous()
        with tempfile.TemporaryDirectory() as directory:
            output_dir = Path(directory)
            write_reports(report, output_dir)
            with self.assertRaises(FileExistsError):
                write_reports(report, output_dir)

    def test_cli_exits_nonzero_when_a_gate_regresses(self) -> None:
        failed = {"passed": False, "gates": {"recall": False}}
        output = io.StringIO()
        with patch(
            "src.evaluation.continuous.evaluate_continuous",
            return_value=failed,
        ), patch("sys.stdout", output):
            exit_code = main([])

        self.assertEqual(exit_code, 1)


if __name__ == "__main__":
    unittest.main()
