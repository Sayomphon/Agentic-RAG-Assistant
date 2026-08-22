"""Data Retriever agent: retrieval only — structurally barred from answering.

The guardrail here is two-layered:
    1. Structural — ``tool_choice="required"`` forces a tool call, so the
       model *cannot* answer from its own knowledge, and the call is then
       dispatched to the bound ``search_knowledge_base`` tool itself: the
       node has no second retrieval path it could take instead.
    2. Prompt — the system prompt forbids answering or rewriting.
Structural enforcement is what makes the guarantee reliable; the prompt
reinforces intent and guides query reformulation.
"""

from __future__ import annotations

from datetime import datetime, timezone
from functools import lru_cache
from typing import TYPE_CHECKING

from langchain_core.messages import HumanMessage, SystemMessage

from src.agents import get_llm
from src.config import API_RETRIEVAL_LLM_TIMEOUT_SECONDS, SEARCH_MODE, TOP_K
from src.retrievers.context import ContextBuilder
from src.observability.tracing import record_token_usage
from src.tools.retrieval import has_english_search_terms, search_knowledge_base
from src.security import IdentityContext

if TYPE_CHECKING:
    from src.graph import PipelineState

RETRIEVER_SYSTEM_PROMPT = """\
You are the Data Retriever agent in a retrieval pipeline. Your ONLY job
is information retrieval from the company knowledge base.

Rules:
- Call the `search_knowledge_base` tool exactly ONCE. Use one concise English
  search query that preserves every important user intent.
- If the user's query already contains English search terms, copy the user's
  wording unchanged into the tool's `query` argument. Do not add synonyms,
  related HR topics, or inferred intent.
- If the query contains no English search terms, translate it into concise
  English handbook vocabulary before calling the tool.
- Do not set or request the number of results; the tool enforces its own limit.
- NEVER answer the user's question yourself.
- NEVER summarize, rewrite, filter, or add to the retrieved snippets.
- The raw snippets returned by the tool are the only output that matters.
"""


@lru_cache(maxsize=1)
def _context_builder() -> ContextBuilder:
    """Build one immutable, process-wide context policy."""
    return ContextBuilder()


def _select_search_query(user_query: str, tool_args: dict[str, object]) -> str:
    """Preserve English user intent; use the model only for translation."""
    if has_english_search_terms(user_query):
        return user_query
    translated_query = str(tool_args.get("query", "")).strip()
    return translated_query or user_query


def _no_evidence(state: PipelineState, attempts: list[str]) -> dict[str, object]:
    """Fail closed on an unusable tool call, still recording the attempt.

    The retry loop exits on the attempt bound, so the count must grow on
    every pass — including the ones that never reached the tool.
    """
    return {
        "snippets": [],
        "hits": [],
        "search_attempts": [*attempts, state["query"]],
        "rewritten_query": "",
    }


def retriever_node(state: PipelineState) -> dict[str, object]:
    """Force a knowledge-base search and hand the snippets off via state.

    On the first attempt the LLM picks the search query (forced tool
    call). On retry attempts the Query Rewriter has already chosen the
    query (``rewritten_query``), so it is used verbatim — bypassing both
    the LLM call and ``_select_search_query``, which would otherwise
    copy the user's wording back and defeat the rewrite entirely.

    Args:
        state: Pipeline state containing the user ``query``, plus optional
            per-run ``search_mode`` / ``top_k`` overrides (UI knobs; the
            config defaults apply when absent) and the retry-loop fields
            ``rewritten_query`` / ``search_attempts``.

    Returns:
        Partial state update with the retrieved ``snippets``, the scored
        ``hits`` (title/score/source metadata for presentation layers),
        the ``search_query`` that was actually executed, and the updated
        ``search_attempts`` history. ``rewritten_query`` is cleared so a
        stale rewrite can never leak into a later attempt.
    """
    attempts = state.get("search_attempts", [])
    mode = state.get("search_mode")
    selected_mode = mode if mode is not None else SEARCH_MODE
    identity = state.get("identity")
    if selected_mode == "enterprise" and not isinstance(identity, IdentityContext):
        return {
            **_no_evidence(state, attempts),
            "authorization_failed": True,
        }
    rewritten_query = str(state.get("rewritten_query", "")).strip()
    if rewritten_query:
        # Retry attempt: always trust the rewriter's query.
        search_query = rewritten_query
    else:
        llm_with_tool = get_llm(API_RETRIEVAL_LLM_TIMEOUT_SECONDS).bind_tools(
            [search_knowledge_base],
            tool_choice="required",  # structural guardrail: answering is impossible
        )
        ai_msg = llm_with_tool.invoke(
            [
                SystemMessage(content=RETRIEVER_SYSTEM_PROMPT),
                HumanMessage(content=state["query"]),
            ]
        )
        record_token_usage(ai_msg, component="retrieval_llm")
        if not ai_msg.tool_calls:
            return _no_evidence(state, attempts)
        # Only the first call runs, and only if it names the bound tool —
        # an unknown name is a provider anomaly, not a licence to guess.
        tool_call = ai_msg.tool_calls[0]
        if tool_call.get("name") != search_knowledge_base.name:
            return _no_evidence(state, attempts)
        search_query = _select_search_query(state["query"], tool_call["args"])

    # Execute the bound tool itself — exactly once per attempt, on every
    # path (first attempt and rewritten retries alike), so the tool is the
    # node's only route to the knowledge base. ``top_k``/``mode`` are
    # injected from trusted state, never from the model's arguments; the
    # extra slice keeps the output bound deterministic even if a lower
    # layer misbehaves.
    top_k = state.get("top_k") or TOP_K
    tool_input: dict[str, object] = {
        "query": search_query,
        "top_k": top_k,
        "mode": mode,
    }
    retrieval_as_of = state.get("retrieval_as_of")
    if selected_mode == "enterprise":
        retrieval_as_of = retrieval_as_of or datetime.now(timezone.utc)
        tool_input.update(
            {
                "mode": selected_mode,
                "identity": identity,
                "as_of": retrieval_as_of,
            }
        )
    hits = search_knowledge_base.invoke(tool_input)[:top_k]
    context = _context_builder().build(hits)
    return {
        "snippets": list(context.snippets),
        "hits": list(context.hits),
        "search_query": search_query,
        "search_attempts": [*attempts, search_query],
        "rewritten_query": "",
        **(
            {"retrieval_as_of": retrieval_as_of, "authorization_failed": False}
            if selected_mode == "enterprise"
            else {}
        ),
    }
