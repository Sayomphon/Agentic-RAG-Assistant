"""Contract tests for the shared presentation-neutral application service."""

from __future__ import annotations

import unittest
from datetime import datetime, timezone
from pathlib import Path

from src.application import (
    ApplicationResultError,
    QueryCommand,
    RagApplicationService,
)
from src.retrievers import (
    Chunk,
    EnterpriseScoredChunk,
    RetrievalMetadata,
    ScoredChunk,
)
from src.security import IdentityContext


class _Graph:
    """Deterministic graph double recording the service input state."""

    def __init__(self, result: dict[str, object]) -> None:
        self.result = result
        self.inputs: list[dict[str, object]] = []

    def invoke(self, state: dict[str, object]) -> dict[str, object]:
        self.inputs.append(state)
        return self.result

    def stream(self, state: dict[str, object], *, stream_mode: str):
        self.inputs.append(state)
        if stream_mode != "updates":
            raise AssertionError("service must request update streaming")
        yield {"router": {"route": "kb_query"}}
        yield {
            "data_retriever": {
                "snippets": [],
                "hits": [],
                "search_attempts": [state["query"]],
            }
        }
        yield {
            "report_generator": {
                "report": "I could not find this information in the knowledge base."
            }
        }


def _identity() -> IdentityContext:
    """Return one normalized trusted identity fixture."""
    return IdentityContext.from_claims(
        user_id="employee-001",
        tenant_id="siam-innovate",
        acl_groups=("employee",),
        allowed_classifications=("public", "internal"),
    )


class QueryCommandTests(unittest.TestCase):
    """Validate command normalization before graph invocation."""

    def test_normalizes_safe_text_fields(self) -> None:
        command = QueryCommand(
            query="  remote work  ",
            mode=" HYBRID ",
            top_k=3,
            conversation_id=" conv-1 ",
        )
        self.assertEqual(command.query, "remote work")
        self.assertEqual(command.mode, "hybrid")
        self.assertEqual(command.conversation_id, "conv-1")

    def test_rejects_invalid_values(self) -> None:
        with self.assertRaises(ValueError):
            QueryCommand(query=" ", mode="keyword", top_k=1)
        with self.assertRaises(ValueError):
            QueryCommand(query="policy", mode="unknown", top_k=1)
        with self.assertRaises(ValueError):
            QueryCommand(query="policy", mode="keyword", top_k=True)


class ApplicationServiceTests(unittest.TestCase):
    """Verify mapping, identity injection and streaming contracts."""

    def test_protected_command_injects_identity_and_fixed_time(self) -> None:
        as_of = datetime(2026, 8, 22, tzinfo=timezone.utc)
        graph = _Graph(
            {
                "report": "answer",
                "route": "kb_query",
                "snippets": [],
                "hits": [],
                "search_attempts": [],
            }
        )
        service = RagApplicationService(graph, now=lambda: as_of)
        identity = _identity()
        service.query(
            QueryCommand(
                query="policy",
                mode="enterprise",
                top_k=4,
                identity=identity,
            )
        )
        self.assertIs(graph.inputs[0]["identity"], identity)
        self.assertEqual(graph.inputs[0]["retrieval_as_of"], as_of)

    def test_maps_and_deduplicates_enterprise_citations(self) -> None:
        metadata = RetrievalMetadata(
            chunk_id="chunk-1",
            document_id="handbook",
            document_version="2026-08-01",
            source_uri="knowledge_base.txt",
        )
        hit = EnterpriseScoredChunk(
            chunk=Chunk("Remote Work", "Manager approval is required.", 1),
            score=0.9,
            source="bm25+dense",
            metadata=metadata,
        )
        graph = _Graph(
            {
                "report": "Manager approval is required. [Remote Work]",
                "route": "kb_query",
                "snippets": [hit.as_snippet()],
                "hits": [hit, hit],
                "search_query": "remote work approval",
                "search_attempts": ["remote work", "remote work approval"],
            }
        )
        result = RagApplicationService(graph).query(
            QueryCommand(query="remote work", mode="enterprise", top_k=2)
        )
        self.assertEqual(len(result.citations), 1)
        self.assertEqual(result.citations[0].document_id, "handbook")
        self.assertEqual(result.retrieval.attempts, 2)
        self.assertIsNone(result.retrieval.fallback)

    def test_reports_explicit_unprotected_keyword_fallback(self) -> None:
        hit = ScoredChunk(
            chunk=Chunk("Travel", "Travel policy.", 1, "knowledge_base.txt"),
            score=2.0,
            source="bm25",
        )
        graph = _Graph(
            {
                "report": "Travel policy. [Travel]",
                "route": "kb_query",
                "snippets": [hit.as_snippet()],
                "hits": [hit],
                "search_attempts": ["travel"],
            }
        )
        result = RagApplicationService(graph).query(
            QueryCommand(query="travel", mode="semantic", top_k=1)
        )
        self.assertEqual(result.retrieval.fallback, "keyword")

    def test_stream_emits_stable_stages_and_completed_result(self) -> None:
        graph = _Graph({})
        events = list(
            RagApplicationService(graph).stream_query(
                QueryCommand(query="unknown", mode="keyword", top_k=1)
            )
        )
        self.assertEqual(
            [event.stage for event in events],
            ["routing", "retrieval", "answer", "completed"],
        )
        self.assertIsNotNone(events[-1].result)
        self.assertEqual(events[-1].result.retrieval.attempts, 1)

    def test_rejects_malformed_graph_result(self) -> None:
        graph = _Graph(
            {
                "report": "answer",
                "route": "kb_query",
                "snippets": [],
                "hits": [object()],
                "search_attempts": [],
            }
        )
        with self.assertRaises(ApplicationResultError):
            RagApplicationService(graph).query(
                QueryCommand(query="policy", mode="keyword", top_k=1)
            )


class PresentationBoundaryTests(unittest.TestCase):
    """Keep CLI and Streamlit behind the shared application seam."""

    def test_presentation_adapters_do_not_import_graph_or_retrievers(self) -> None:
        root = Path(__file__).resolve().parents[1]
        for name in ("main.py", "app.py"):
            source = (root / name).read_text(encoding="utf-8")
            self.assertIn("build_application_service", source)
            self.assertNotIn("from src.graph", source)
            self.assertNotIn("from src.retrievers", source)


if __name__ == "__main__":
    unittest.main()
