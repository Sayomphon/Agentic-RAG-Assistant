from __future__ import annotations

import unittest
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import Mock, patch

import src.config as config

from src.agents.retriever import retriever_node
from src.retrievers import factory
from src.retrievers.base import Chunk, ScoredChunk
from src.retrievers.enterprise import UnavailableEnterpriseRetriever
from src.security import IdentityContext, RetrievalRequest
from src.tools.retrieval import search_knowledge_base, search_scored

AS_OF = datetime(2026, 8, 22, tzinfo=timezone.utc)


def _identity() -> IdentityContext:
    return IdentityContext(
        user_id="employee-1",
        tenant_id="tenant-a",
        acl_groups=("hr",),
        allowed_classifications=("internal",),
    )


class _ProtectedRetriever:
    SOURCE = "enterprise"

    def __init__(self) -> None:
        self.requests: list[RetrievalRequest] = []

    def search(self, _query: str, _top_k: int) -> list[ScoredChunk]:
        raise AssertionError("legacy search must not be used in enterprise mode")

    def search_request(self, request: RetrievalRequest) -> list[ScoredChunk]:
        self.requests.append(request)
        return [ScoredChunk(Chunk("Allowed", "Evidence", 1), 1.0, "enterprise")]


class _FakeBoundLLM:
    def invoke(self, _messages: object) -> SimpleNamespace:
        return SimpleNamespace(
            tool_calls=[
                {
                    "name": search_knowledge_base.name,
                    "args": {
                        "query": "remote work",
                        "identity": "model-controlled-identity",
                        "as_of": "1900-01-01",
                    },
                }
            ]
        )


class _FakeLLM:
    def bind_tools(self, _tools: object, **_kwargs: object) -> _FakeBoundLLM:
        return _FakeBoundLLM()


class EnterpriseToolBoundaryTests(unittest.TestCase):
    def test_injected_security_fields_are_absent_from_model_schema(self) -> None:
        schema = search_knowledge_base.tool_call_schema.model_json_schema()
        self.assertEqual(set(schema["properties"]), {"query"})

    @patch("src.tools.retrieval.get_retriever")
    def test_missing_identity_fails_before_factory_or_backend(self, mock_get: Mock) -> None:
        self.assertEqual(search_scored("remote work", 6, "enterprise"), [])
        mock_get.assert_not_called()

    @patch("src.tools.retrieval.get_retriever")
    def test_valid_identity_becomes_bounded_request(self, mock_get: Mock) -> None:
        retriever = _ProtectedRetriever()
        mock_get.return_value = retriever
        hits = search_scored(
            "remote work",
            99,
            "enterprise",
            identity=_identity(),
            as_of=AS_OF,
        )
        self.assertEqual(len(hits), 1)
        request = retriever.requests[0]
        self.assertEqual(request.top_k, 8)
        self.assertEqual(request.identity, _identity())
        self.assertEqual(request.as_of, AS_OF)


class EnterpriseAgentBoundaryTests(unittest.TestCase):
    @patch("src.agents.retriever.get_llm")
    def test_missing_identity_skips_llm_and_stops_rewrite_loop(
        self,
        mock_get_llm: Mock,
    ) -> None:
        result = retriever_node(
            {
                "query": "remote work",
                "snippets": [],
                "report": "",
                "search_mode": "enterprise",
            }
        )
        mock_get_llm.assert_not_called()
        self.assertTrue(result["authorization_failed"])
        self.assertEqual(result["snippets"], [])
        self.assertEqual(result["search_attempts"], ["remote work"])

    @patch("src.tools.retrieval.search_scored")
    @patch("src.agents.retriever.get_llm", return_value=_FakeLLM())
    def test_model_claims_cannot_override_trusted_identity_or_time(
        self,
        _mock_get_llm: Mock,
        mock_search: Mock,
    ) -> None:
        mock_search.return_value = [
            ScoredChunk(Chunk("Allowed", "Evidence", 1), 1.0, "enterprise")
        ]
        identity = _identity()
        retriever_node(
            {
                "query": "remote work",
                "snippets": [],
                "report": "",
                "search_mode": "enterprise",
                "identity": identity,
                "retrieval_as_of": AS_OF,
            }
        )
        mock_search.assert_called_once_with(
            "remote work",
            top_k=6,
            mode="enterprise",
            identity=identity,
            as_of=AS_OF,
        )

    @patch("src.tools.retrieval.search_scored")
    @patch("src.agents.retriever.get_llm")
    def test_rewritten_attempt_keeps_exact_identity_and_as_of(
        self,
        mock_get_llm: Mock,
        mock_search: Mock,
    ) -> None:
        mock_search.return_value = []
        identity = _identity()
        result = retriever_node(
            {
                "query": "quit job",
                "snippets": [],
                "report": "",
                "search_mode": "enterprise",
                "identity": identity,
                "retrieval_as_of": AS_OF,
                "search_attempts": ["quit job"],
                "rewritten_query": "resignation process",
            }
        )
        mock_get_llm.assert_not_called()
        mock_search.assert_called_once_with(
            "resignation process",
            top_k=6,
            mode="enterprise",
            identity=identity,
            as_of=AS_OF,
        )
        self.assertEqual(result["retrieval_as_of"], AS_OF)


class EnterpriseFactoryTests(unittest.TestCase):
    def setUp(self) -> None:
        factory._build_retriever.cache_clear()
        self.addCleanup(factory._build_retriever.cache_clear)

    @patch("src.retrievers.factory._keyword_retriever")
    @patch("src.ingestion.qdrant_store.build_qdrant_client")
    def test_enterprise_initialization_never_loads_global_keyword_fallback(
        self,
        mock_client: Mock,
        mock_keyword: Mock,
    ) -> None:
        mock_client.return_value.collection_exists.side_effect = RuntimeError("offline")
        retriever = factory.get_retriever("enterprise")
        self.assertIsInstance(retriever, UnavailableEnterpriseRetriever)
        mock_keyword.assert_not_called()
        mock_client.return_value.close.assert_called_once_with()

    @patch("src.retrievers.enterprise.EnterpriseHybridRetriever")
    @patch("src.ingestion.qdrant_store.build_qdrant_client")
    def test_enterprise_factory_uses_the_hybrid_specific_dense_gate(
        self,
        mock_client: Mock,
        mock_retriever: Mock,
    ) -> None:
        """Do not reuse the stricter Phase 1 dense-only Qdrant threshold."""
        with patch.object(config, "RERANKER_ENABLED", False), patch.object(
            config,
            "ENTERPRISE_DENSE_MIN_SCORE",
            0.21,
        ):
            factory._build_enterprise_retriever()

        self.assertEqual(
            mock_retriever.call_args.kwargs["min_dense_score"],
            0.21,
        )
        mock_client.assert_called_once()


if __name__ == "__main__":
    unittest.main()
