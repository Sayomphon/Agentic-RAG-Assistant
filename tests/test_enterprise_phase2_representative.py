"""Provider-free contract tests for the Phase 2 real-model benchmark."""

from __future__ import annotations

import io
import json
import tempfile
import unittest
from contextlib import redirect_stderr
from pathlib import Path
from typing import Sequence

from src.evaluation.enterprise_phase2_representative import (
    _MeasuredQueryEmbedder,
    evaluate_representative,
    main,
    write_aggregate_report,
)
from src.evaluation.baseline_dataset import (
    DATASET_PATH,
    file_sha256,
    load_baseline_cases,
)
from src.evaluation.baseline_support import corpus_snapshot
from src.ingestion.embedder import EmbeddingBatch
from src.retrievers.base import Chunk, EnterpriseScoredChunk, RetrievalMetadata
from src.security import IdentityContext, RetrievalRequest


def _case(
    case_id: str,
    query: str,
    expected_titles: list[str],
    *,
    language: str,
    category: str,
) -> dict[str, object]:
    """Build one compact baseline fixture."""
    return {
        "id": case_id,
        "category": category,
        "language": language,
        "query": query,
        "expected_titles": expected_titles,
    }


def _hit(title: str, index: int) -> EnterpriseScoredChunk:
    """Build one metadata-complete protected fixture hit."""
    return EnterpriseScoredChunk(
        Chunk(title, "LOCAL DOCUMENT BODY", index, "kb.txt"),
        1.0,
        "bm25+dense",
        retrieval_score=0.1,
        reranker_score=1.0,
        metadata=RetrievalMetadata(
            chunk_id=f"chunk-{index}",
            document_id=f"document-{index}",
            document_version="v1",
            source_uri="kb.txt",
        ),
    )


class _FakeProtectedRetriever:
    """Deterministic authorized lexical/hybrid fixture."""

    def __init__(self) -> None:
        self.query_failure_count = 0
        self.reranker_fallback_count = 0
        self.last_lexical_ms = 1.0
        self.last_query_embedding_ms = 2.0
        self.last_vector_search_ms = 3.0
        self.last_reranker_ms = 4.0

    def search_lexical_request(
        self,
        request: RetrievalRequest,
    ) -> list[EnterpriseScoredChunk]:
        """Return a deliberately weaker authorized lexical baseline."""
        if request.query == "english positive":
            return []
        if request.query == "thai positive":
            return [_hit("Thai Policy", 2)]
        return []

    def search_request(
        self,
        request: RetrievalRequest,
    ) -> list[EnterpriseScoredChunk]:
        """Return a complete protected hybrid result set."""
        if request.query == "english positive":
            return [_hit("English Policy", 1)]
        if request.query == "thai positive":
            return [_hit("Thai Policy", 2)]
        return []


class _FakeBatchEmbedder:
    """Provider-free usage-counter fixture."""

    def embed_texts(
        self,
        texts: Sequence[str],
        *,
        batch_size: int,
    ) -> EmbeddingBatch:
        """Return one deterministic vector and aggregate usage."""
        return EmbeddingBatch(((1.0, 0.0),), total_tokens=3, api_calls=1)


class RepresentativeBenchmarkTests(unittest.TestCase):
    def setUp(self) -> None:
        self.cases = [
            _case(
                "en-1",
                "english positive",
                ["English Policy"],
                language="en",
                category="english_answerable",
            ),
            _case(
                "th-1",
                "thai positive",
                ["Thai Policy"],
                language="th",
                category="thai_answerable",
            ),
            _case(
                "neg-1",
                "SECRET NEGATIVE QUERY",
                [],
                language="en",
                category="negative",
            ),
        ]
        self.identity = IdentityContext(
            user_id="SECRET USER",
            tenant_id="SECRET TENANT",
            acl_groups=("SECRET ACL",),
            allowed_classifications=("internal",),
        )

    def test_report_recomputes_quality_and_excludes_raw_data(self) -> None:
        measured = _MeasuredQueryEmbedder(_FakeBatchEmbedder())  # type: ignore[arg-type]
        measured("query")
        report = evaluate_representative(
            self.cases,  # type: ignore[arg-type]
            retriever=_FakeProtectedRetriever(),  # type: ignore[arg-type]
            identity=self.identity,
            query_embedder=measured,
            dataset_sha256="dataset-hash",
            corpus={"sha256": "corpus-hash", "section_count": 2},
            corpus_manifest_hash="manifest-hash",
            collection_summary={"authorized_active_chunks": 2, "vector_size": 2},
            security_evidence={"gates_passed": True},
            top_k=2,
        )
        self.assertTrue(report["engineering_gate_passed"])
        self.assertTrue(
            report["quality_gate"]["improved_over_authorized_lexical"]
        )
        self.assertEqual(
            report["enterprise_hybrid_primary_reranker"]["thai_recall"],
            1.0,
        )
        serialized = json.dumps(report, ensure_ascii=False)
        for forbidden in (
            "english positive",
            "SECRET NEGATIVE QUERY",
            "LOCAL DOCUMENT BODY",
            "secret user",
            "secret tenant",
            "secret acl",
        ):
            self.assertNotIn(forbidden, serialized.casefold())

    def test_cli_requires_approval_before_runtime_initialization(self) -> None:
        stderr = io.StringIO()
        with redirect_stderr(stderr):
            exit_code = main([])
        self.assertEqual(exit_code, 2)
        self.assertIn("QUERY_EMBEDDING_APPROVAL_REQUIRED", stderr.getvalue())

    def test_aggregate_report_is_owner_only_and_immutable(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "report.json"
            write_aggregate_report({"safe": True}, path)
            self.assertEqual(path.stat().st_mode & 0o777, 0o600)
            with self.assertRaises(FileExistsError):
                write_aggregate_report({"safe": True}, path)

    def test_published_evidence_is_aggregate_current_and_passing(self) -> None:
        """Bind promoted evidence to code-owned dataset/corpus identities."""
        root = Path(__file__).resolve().parents[1]
        artifact = json.loads(
            (
                root
                / "artifacts"
                / "evaluation"
                / "enterprise_phase2_project_corpus_v1.json"
            ).read_text(encoding="utf-8")
        )
        self.assertEqual(
            artifact["schema_version"],
            "enterprise-phase2-project-corpus-v1",
        )
        self.assertEqual(artifact["dataset"]["sha256"], file_sha256(DATASET_PATH))
        self.assertEqual(artifact["corpus"]["sha256"], corpus_snapshot()["sha256"])
        self.assertTrue(artifact["engineering_gate_passed"])
        self.assertEqual(artifact["runtime_identity"]["dense_min_score"], 0.20)
        self.assertTrue(artifact["security_evidence"]["gates_passed"])
        serialized = json.dumps(artifact, ensure_ascii=False)
        for case in load_baseline_cases():
            self.assertNotIn(case["query"], serialized)


if __name__ == "__main__":
    unittest.main()
