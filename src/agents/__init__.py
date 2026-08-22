"""Agent definitions: Data Retriever and Report Generator nodes.

Also hosts :func:`get_llm`, the single place where the ChatOpenAI client
is constructed, so both agents share one configuration.
"""

from functools import lru_cache

from langchain_openai import ChatOpenAI

from src.config import (
    API_GENERATION_TIMEOUT_SECONDS,
    API_MAX_OUTPUT_TOKENS,
    API_PROVIDER_MAX_RETRIES,
    MODEL_NAME,
    TEMPERATURE,
    openai_api_key,
)


@lru_cache(maxsize=16)
def get_llm(
    timeout_seconds: float = API_GENERATION_TIMEOUT_SECONDS,
    max_output_tokens: int = API_MAX_OUTPUT_TOKENS,
) -> ChatOpenAI:
    """Build a shared ChatOpenAI client for one component timeout.

    gpt-5 family models accept only the default temperature, so the
    parameter is passed only to models that support setting it.

    Args:
        timeout_seconds: Component-specific provider timeout.
        max_output_tokens: Maximum completion tokens for one provider call.

    Returns:
        A cached chat client with bounded provider retries.
    """
    common = {
        "model": MODEL_NAME,
        "timeout": timeout_seconds,
        "max_retries": API_PROVIDER_MAX_RETRIES,
        "max_tokens": max_output_tokens,
        "api_key": openai_api_key(),
    }
    if MODEL_NAME.startswith("gpt-5"):
        return ChatOpenAI(**common)
    return ChatOpenAI(**common, temperature=TEMPERATURE)
