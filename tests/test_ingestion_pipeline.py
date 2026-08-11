from __future__ import annotations

import json
import io
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from qdrant_client import QdrantClient

from src.ingestion.embedder import EmbeddingBatch, EmbeddingProviderError
from src.ingestion.pipeline import (
    CorpusTransferApprovalRequired,
    run_ingestion,
    main,
    write_report,
)
from src.ingestion.qdrant_store import QdrantStore


class _FakeEmbedder:
    requires_external_transfer = False

    def __init__(self, *, fail: bool = False) -> None:
        self.calls = 0
        self.fail = fail

    def embed_texts(self, texts, *, batch_size: int) -> EmbeddingBatch:
        if not texts:
            return EmbeddingBatch((), 0, 0)
        self.calls += 1
        if self.fail:
            raise EmbeddingProviderError("sanitized", api_calls=1)
        vectors = tuple(
            (float(index + 1), float(len(text)), 1.0)
            for index, text in enumerate(texts)
        )
        return EmbeddingBatch(vectors, len(texts) * 10, 1)


class _ExternalFake(_FakeEmbedder):
    requires_external_transfer = True


class IngestionPipelineTests(unittest.TestCase):
    def test_initial_and_unchanged_runs_embed_only_once(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "kb.txt"
            source.write_text("--- A ---\none\n--- B ---\ntwo", encoding="utf-8")
            store = QdrantStore(QdrantClient(":memory:"), "test")
            embedder = _FakeEmbedder()

            first = run_ingestion(
                source=source,
                tenant_id="tenant-a",
                store=store,
                embedder=embedder,
                dry_run=False,
                allow_corpus_embeddings=False,
            )
            second = run_ingestion(
                source=source,
                tenant_id="tenant-a",
                store=store,
                embedder=embedder,
                dry_run=False,
                allow_corpus_embeddings=False,
            )

            self.assertEqual((first.new, first.embedding_api_calls), (2, 1))
            self.assertEqual((second.unchanged, second.embedding_api_calls), (2, 0))
            self.assertGreaterEqual(first.upsert_latency_ms, 0.0)
            self.assertEqual(second.upsert_latency_ms, 0.0)
            self.assertEqual(embedder.calls, 1)

    def test_dry_run_has_no_embedding_or_collection_side_effect(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "kb.txt"
            source.write_text("--- A ---\none", encoding="utf-8")
            client = QdrantClient(":memory:")
            embedder = _FakeEmbedder()
            report = run_ingestion(
                source=source,
                tenant_id="tenant-a",
                store=QdrantStore(client, "test"),
                embedder=embedder,
                dry_run=True,
                allow_corpus_embeddings=False,
            )
            self.assertEqual(report.status, "dry_run")
            self.assertFalse(client.collection_exists("test"))
            self.assertEqual(embedder.calls, 0)

    def test_external_transfer_requires_explicit_approval_before_call(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "kb.txt"
            source.write_text("--- A ---\none", encoding="utf-8")
            client = QdrantClient(":memory:")
            embedder = _ExternalFake()
            with self.assertRaises(CorpusTransferApprovalRequired):
                run_ingestion(
                    source=source,
                    tenant_id="tenant-a",
                    store=QdrantStore(client, "test"),
                    embedder=embedder,
                    dry_run=False,
                    allow_corpus_embeddings=False,
                )
            self.assertEqual(embedder.calls, 0)
            self.assertFalse(client.collection_exists("test"))

    def test_embedding_failure_leaves_existing_point_unchanged(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "kb.txt"
            source.write_text("--- A ---\none", encoding="utf-8")
            store = QdrantStore(QdrantClient(":memory:"), "test")
            run_ingestion(
                source=source,
                tenant_id="tenant-a",
                store=store,
                embedder=_FakeEmbedder(),
                dry_run=False,
                allow_corpus_embeddings=False,
            )
            before, _ = store.client.scroll("test", with_payload=True, with_vectors=True)
            source.write_text("--- A ---\nchanged", encoding="utf-8")

            with self.assertRaises(EmbeddingProviderError):
                run_ingestion(
                    source=source,
                    tenant_id="tenant-a",
                    store=store,
                    embedder=_FakeEmbedder(fail=True),
                    dry_run=False,
                    allow_corpus_embeddings=False,
                )
            after, _ = store.client.scroll("test", with_payload=True, with_vectors=True)
            self.assertEqual(before[0].payload, after[0].payload)
            self.assertEqual(before[0].vector, after[0].vector)

    def test_report_is_owner_only_and_contains_no_document_content(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "kb.txt"
            source.write_text("--- A ---\nprivate body", encoding="utf-8")
            report = run_ingestion(
                source=source,
                tenant_id="tenant-a",
                store=QdrantStore(QdrantClient(":memory:"), "test"),
                embedder=_FakeEmbedder(),
                dry_run=False,
                allow_corpus_embeddings=False,
                job_id="job-1",
            )
            path = write_report(report, root / "reports")
            payload = path.read_text(encoding="utf-8")
            self.assertNotIn("private body", payload)
            self.assertNotIn("OPENAI_API_KEY", payload)
            self.assertEqual(path.stat().st_mode & 0o777, 0o600)
            self.assertEqual(json.loads(payload)["status"], "succeeded")
            self.assertIn("upsert_latency_ms", json.loads(payload))

    def test_report_rejects_job_id_path_traversal(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "kb.txt"
            source.write_text("--- A ---\none", encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "job_id"):
                run_ingestion(
                    source=source,
                    tenant_id="tenant-a",
                    store=QdrantStore(QdrantClient(":memory:"), "test"),
                    embedder=_FakeEmbedder(),
                    dry_run=False,
                    allow_corpus_embeddings=False,
                    job_id="../../escape",
                )

    def test_cli_dry_run_does_not_construct_openai_client(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "kb.txt"
            source.write_text("--- A ---\none", encoding="utf-8")
            output = io.StringIO()
            with patch(
                "src.ingestion.pipeline.OpenAIBatchEmbedder",
                side_effect=AssertionError("must stay offline"),
            ), patch("sys.stdout", output):
                exit_code = main(
                    [
                        "dry-run",
                        "--source",
                        str(source),
                        "--tenant",
                        "tenant-a",
                        "--qdrant-url",
                        ":memory:",
                        "--report-dir",
                        str(root / "reports"),
                    ]
                )
            self.assertEqual(exit_code, 0)
            self.assertEqual(json.loads(output.getvalue())["status"], "dry_run")


if __name__ == "__main__":
    unittest.main()
