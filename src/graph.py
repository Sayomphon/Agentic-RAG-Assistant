"""LangGraph wiring for the agentic retrieval pipeline.

Orchestration pattern: handoff through shared state, with two agentic
decision points. A Router first classifies the query — pure small talk
is answered directly; anything informational takes the retrieval path.
There, the Data Retriever writes ``snippets`` into ``PipelineState``;
when snippets were found (or the attempt budget is spent) the state
flows to the Report Generator, which writes the final ``report``. When
an attempt finds nothing, the Query Rewriter proposes a new search
query and the retriever tries again — up to ``MAX_SEARCH_ATTEMPTS``
total attempts.
"""

from __future__ import annotations

from datetime import datetime
from typing import Callable

from langgraph.graph import END, START, StateGraph
from langgraph.graph.state import CompiledStateGraph
from typing_extensions import NotRequired, TypedDict

from src.agents.reporter import generator_node
from src.agents.retriever import retriever_node
from src.agents.rewriter import rewriter_node
from src.agents.router import ROUTE_DIRECT, direct_responder_node, router_node
from src.config import MAX_SEARCH_ATTEMPTS
from src.observability.tracing import current_tracing
from src.retrievers import ScoredChunk
from src.security import IdentityContext


class PipelineState(TypedDict):
    """Shared state carried across the pipeline — the whole data flow.

    The three required fields are the core contract (CLI and agents use
    only these). The ``NotRequired`` fields are optional per-run overrides
    and retrieval metadata consumed by presentation layers (Streamlit UI);
    they change nothing when absent.
    """

    query: str            # user question (input)
    snippets: list[str]   # Data Retriever output -> handoff to the Generator
    report: str           # Report Generator output (final answer)

    search_mode: NotRequired[str]   # per-run retrieval mode; config default if absent
    top_k: NotRequired[int]         # per-run result cap; config default if absent
    search_query: NotRequired[str]  # query the retriever agent actually searched
    hits: NotRequired[list[ScoredChunk]]  # scored snippets (title/score/source) for UIs
    identity: NotRequired[IdentityContext]  # trusted application/auth boundary only
    retrieval_as_of: NotRequired[datetime]  # fixed across rewritten attempts
    authorization_failed: NotRequired[bool]  # fail closed without query rewriting

    # Agentic decision fields (written by router/retriever/rewriter, read
    # by the edge functions below and by presentation layers).
    route: NotRequired[str]                  # router verdict: kb_query | direct
    search_attempts: NotRequired[list[str]]  # every query tried, in order
    rewritten_query: NotRequired[str]        # rewriter's query for the next attempt
    answer_decision: NotRequired[str]         # ANSWER | SAFE_PARTIAL | NOT_FOUND
    answer_repair_attempted: NotRequired[bool]
    answer_repair_dropped_claim_count: NotRequired[int]
    answer_guardrail_reason_codes: NotRequired[list[str]]


def _traced_node(
    span_name: str,
    node: Callable[[PipelineState], dict[str, object]],
) -> Callable[[PipelineState], dict[str, object]]:
    """Wrap one graph node in a fixed content-free component span."""

    def traced(state: PipelineState) -> dict[str, object]:
        """Execute the original node without changing its state contract."""
        with current_tracing().span(span_name):
            return node(state)

    return traced


def _after_routing(state: PipelineState) -> str:
    """Send small talk to the direct responder; everything else retrieves.

    The fail-safe default is retrieval: only an explicit ``direct``
    verdict skips the knowledge base.
    """
    if state.get("route") == ROUTE_DIRECT:
        return "direct_responder"
    return "data_retriever"


def _after_retrieval(state: PipelineState) -> str:
    """Decide the next node after a retrieval attempt.

    Snippets found -> synthesize. Attempt budget spent -> synthesize
    (the generator's deterministic not-found fallback fires on empty
    snippets). Otherwise -> rewrite the query and search again.
    """
    if state.get("authorization_failed"):
        return "report_generator"
    if state["snippets"]:
        return "report_generator"
    if len(state.get("search_attempts", [])) >= MAX_SEARCH_ATTEMPTS:
        return "report_generator"
    return "query_rewriter"


def build_graph() -> CompiledStateGraph:
    """Compile the pipeline: Router -> Retriever -> (retry loop) -> Generator."""
    builder = StateGraph(PipelineState)
    builder.add_node("router", _traced_node("rag.graph.router", router_node))
    builder.add_node(
        "direct_responder",
        _traced_node("rag.graph.direct_responder", direct_responder_node),
    )
    builder.add_node(
        "data_retriever",
        _traced_node("rag.graph.retriever", retriever_node),
    )
    builder.add_node(
        "query_rewriter",
        _traced_node("rag.graph.rewriter", rewriter_node),
    )
    builder.add_node(
        "report_generator",
        _traced_node("rag.graph.report_generator", generator_node),
    )
    builder.add_edge(START, "router")
    builder.add_conditional_edges(
        "router",
        _after_routing,
        ["data_retriever", "direct_responder"],
    )
    # <-- agentic handoff: found snippets travel to the generator via
    #     shared state; an empty attempt loops back through the rewriter
    #     until the MAX_SEARCH_ATTEMPTS budget is spent.
    builder.add_conditional_edges(
        "data_retriever",
        _after_retrieval,
        ["report_generator", "query_rewriter"],
    )
    builder.add_edge("query_rewriter", "data_retriever")
    builder.add_edge("report_generator", END)
    builder.add_edge("direct_responder", END)
    return builder.compile()
