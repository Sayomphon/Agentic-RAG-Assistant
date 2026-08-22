"""Shared application service over the existing compiled LangGraph runtime."""

from __future__ import annotations

from collections.abc import Iterator, Mapping
from datetime import datetime, timezone
from typing import Callable, Protocol

from src.application.models import (
    Citation,
    QueryCommand,
    QueryEvent,
    QueryResult,
    RetrievalRuntimeStatus,
    RetrievalSummary,
)
from src.graph import build_graph
from src.retrievers import EnterpriseScoredChunk, ScoredChunk, get_retriever

_NODE_STAGES = {
    "router": "routing",
    "direct_responder": "answer",
    "data_retriever": "retrieval",
    "query_rewriter": "rewrite",
    "report_generator": "answer",
}
_UNPROTECTED_MODES = frozenset(
    {"semantic", "semantic_local", "hybrid", "hybrid_local", "qdrant"}
)


class GraphRuntime(Protocol):
    """Small graph surface required by the application service."""

    def invoke(self, state: dict[str, object]) -> Mapping[str, object]:
        """Run a graph to completion."""
        ...

    def stream(
        self,
        state: dict[str, object],
        *,
        stream_mode: str,
    ) -> Iterator[Mapping[str, object]]:
        """Yield node updates for one graph run."""
        ...


class ApplicationResultError(RuntimeError):
    """Raised when the trusted graph returns a malformed application result."""


class RagApplicationService:
    """Execute query commands through one injected compiled graph."""

    def __init__(
        self,
        graph: GraphRuntime,
        *,
        now: Callable[[], datetime] | None = None,
        retriever_factory: Callable[[str | None], object] = get_retriever,
    ) -> None:
        """Initialize a service around reusable runtime dependencies.

        Args:
            graph: Existing compiled graph or a contract-compatible test double.
            now: Time source used to freeze protected retrieval across rewrites.
            retriever_factory: Lazy retrieval factory used only for readiness/warmup.
        """
        self._graph = graph
        self._now = now or (lambda: datetime.now(timezone.utc))
        self._retriever_factory = retriever_factory

    def query(self, command: QueryCommand) -> QueryResult:
        """Run one command to completion and return a validated result.

        Args:
            command: Presentation-neutral query command.

        Returns:
            A stable result containing answer, citations and content-free metadata.

        Raises:
            ApplicationResultError: If the graph violates its trusted output contract.
        """
        state = self._initial_state(command)
        result = self._graph.invoke(state)
        return self._result(command, result)

    def stream_query(self, command: QueryCommand) -> Iterator[QueryEvent]:
        """Yield stable stage events followed by one completed result event.

        Args:
            command: Presentation-neutral query command.

        Yields:
            Stage updates and finally an event with ``stage="completed"``.

        Raises:
            ApplicationResultError: If a graph update or final state is malformed.
        """
        state = self._initial_state(command)
        collected: dict[str, object] = dict(state)
        for raw_update in self._graph.stream(state, stream_mode="updates"):
            if not isinstance(raw_update, Mapping):
                raise ApplicationResultError("Graph emitted an invalid update.")
            for node, raw_values in raw_update.items():
                if not isinstance(node, str) or not isinstance(raw_values, Mapping):
                    raise ApplicationResultError("Graph emitted an invalid node update.")
                values = dict(raw_values)
                collected.update(values)
                yield QueryEvent(
                    stage=_NODE_STAGES.get(node, "runtime"),
                    values=values,
                )
        yield QueryEvent(
            stage="completed",
            result=self._result(command, collected),
        )

    def prepare_retriever(self, mode: str) -> RetrievalRuntimeStatus:
        """Warm one retrieval mode and return only sanitized runtime status.

        Args:
            mode: Supported retrieval mode.

        Returns:
            Availability, active source and explicit unprotected fallback identity.
        """
        retriever = self._retriever_factory(mode)
        available = bool(getattr(retriever, "available", True))
        source = str(getattr(retriever, "SOURCE", type(retriever).__name__))
        fallback = "keyword" if mode in _UNPROTECTED_MODES and source == "bm25" else None
        return RetrievalRuntimeStatus(
            mode=mode,
            available=available,
            active_source=source,
            fallback=fallback,
        )

    def _initial_state(self, command: QueryCommand) -> dict[str, object]:
        """Build graph input without exposing trusted state to model schemas."""
        state: dict[str, object] = {
            "query": command.query,
            "snippets": [],
            "report": "",
            "search_mode": command.mode,
            "top_k": command.top_k,
        }
        if command.identity is not None:
            state["identity"] = command.identity
        if command.mode == "enterprise":
            state["retrieval_as_of"] = self._now()
        return state

    @staticmethod
    def _result(
        command: QueryCommand,
        raw_state: Mapping[str, object],
    ) -> QueryResult:
        """Validate and map trusted graph state into the application contract."""
        answer = raw_state.get("report")
        route = raw_state.get("route", "kb_query")
        raw_snippets = raw_state.get("snippets", [])
        raw_hits = raw_state.get("hits", [])
        raw_attempts = raw_state.get("search_attempts", [])
        if (
            not isinstance(answer, str)
            or not isinstance(route, str)
            or route not in {"kb_query", "direct"}
        ):
            raise ApplicationResultError("Graph result is missing answer metadata.")
        if not isinstance(raw_snippets, list) or any(
            not isinstance(snippet, str) for snippet in raw_snippets
        ):
            raise ApplicationResultError("Graph result contains invalid snippets.")
        if not isinstance(raw_hits, list) or any(
            not isinstance(hit, ScoredChunk) for hit in raw_hits
        ):
            raise ApplicationResultError("Graph result contains invalid retrieval hits.")
        if not isinstance(raw_attempts, list) or any(
            not isinstance(attempt, str) for attempt in raw_attempts
        ):
            raise ApplicationResultError("Graph result contains invalid search attempts.")
        search_query = raw_state.get("search_query", command.query)
        if not isinstance(search_query, str):
            raise ApplicationResultError("Graph result contains an invalid search query.")
        hits = tuple(raw_hits)
        return QueryResult(
            answer=answer,
            route=route,
            conversation_id=command.conversation_id,
            citations=RagApplicationService._citations(hits),
            retrieval=RetrievalSummary(
                mode=command.mode,
                attempts=len(raw_attempts),
                fallback=RagApplicationService._fallback(command.mode, hits),
            ),
            snippets=tuple(raw_snippets),
            hits=hits,
            search_query=search_query,
            search_attempts=tuple(raw_attempts),
            state=raw_state,
        )

    @staticmethod
    def _citations(hits: tuple[ScoredChunk, ...]) -> tuple[Citation, ...]:
        """Extract stable, first-seen source identities from retrieval hits."""
        citations: list[Citation] = []
        seen: set[tuple[str, str | None, str | None, str | None]] = set()
        for hit in hits:
            metadata = hit.metadata if isinstance(hit, EnterpriseScoredChunk) else None
            citation = Citation(
                title=hit.title,
                document_id=metadata.document_id if metadata else None,
                document_version=metadata.document_version if metadata else None,
                source_uri=(metadata.source_uri if metadata else hit.source_file or None),
            )
            identity = (
                citation.title,
                citation.document_id,
                citation.document_version,
                citation.source_uri,
            )
            if identity not in seen:
                seen.add(identity)
                citations.append(citation)
        return tuple(citations)

    @staticmethod
    def _fallback(mode: str, hits: tuple[ScoredChunk, ...]) -> str | None:
        """Infer only explicit legacy keyword degradation from returned sources."""
        if mode not in _UNPROTECTED_MODES or not hits:
            return None
        sources = {hit.source for hit in hits}
        return "keyword" if sources == {"bm25"} else None


def build_application_service() -> RagApplicationService:
    """Build the process-wide application seam around one compiled graph."""
    return RagApplicationService(build_graph())
