"""Deny-by-default telemetry attribute validation and value redaction."""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import TypeAlias

AttributeScalar: TypeAlias = bool | int | float | str
AttributeValue: TypeAlias = AttributeScalar | tuple[AttributeScalar, ...]

# Attribute names are code-owned and finite. Business identifiers and content
# fields are intentionally absent, so a caller cannot accidentally export them.
SAFE_SPAN_ATTRIBUTES = frozenset(
    {
        "deployment.environment.name",
        "error.type",
        "http.request.method",
        "http.response.status_code",
        "http.route",
        "rag.attempts",
        "rag.api_call_count",
        "rag.authorized",
        "rag.batch_size",
        "rag.candidate_count",
        "rag.changed_count",
        "rag.citation_count",
        "rag.component",
        "rag.config_version",
        "rag.deleted_count",
        "rag.document_count",
        "rag.dry_run",
        "rag.duration_ms",
        "rag.embedding_count",
        "rag.fallback",
        "rag.input_tokens",
        "rag.model_name",
        "rag.new_count",
        "rag.output_tokens",
        "rag.prompt_version",
        "rag.reason_code",
        "rag.request_id",
        "rag.result_count",
        "rag.retry_count",
        "rag.retrieval_mode",
        "rag.rewrite_count",
        "rag.route",
        "rag.snippet_count",
        "rag.status",
        "rag.timeout_seconds",
        "rag.tombstoned_count",
        "rag.top_k",
        "rag.total_tokens",
        "rag.trace_id",
        "rag.unchanged_count",
        "rag.upserted_count",
        "service.name",
        "service.version",
    }
)

_REDACTION_PATTERNS = (
    (
        "bearer_token",
        re.compile(r"(?i)\bbearer\s+[a-z0-9._~+/=-]+"),
    ),
    (
        "jwt",
        re.compile(
            r"(?<![A-Za-z0-9_-])[A-Za-z0-9_-]{8,}\."
            r"[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}(?![A-Za-z0-9_-])"
        ),
    ),
    (
        "api_key",
        re.compile(
            r"(?<![A-Za-z0-9_-])(?:sk-(?:proj-)?|github_pat_|gh[op]_)[A-Za-z0-9_-]{8,}"
        ),
    ),
    (
        "email",
        re.compile(r"(?i)(?<![\w.+-])[\w.+-]+@[\w-]+(?:\.[\w-]+)+"),
    ),
    (
        "phone",
        re.compile(
            r"(?<!\w)(?:\+?66[\s-]?|0)(?:\d[\s-]?){8,9}\d(?!\w)"
        ),
    ),
)


@dataclass(frozen=True)
class RedactionResult:
    """Sanitized text and deterministic evidence of applied protections."""

    text: str
    redaction_kinds: tuple[str, ...]
    truncated: bool


def redact_text(value: object, *, max_chars: int = 256) -> RedactionResult:
    """Redact common secret/PII forms and bound an emitted text value.

    Args:
        value: Value whose string representation would be emitted.
        max_chars: Maximum length after redaction.

    Returns:
        Immutable sanitized output and applied protection metadata.

    Raises:
        ValueError: If ``max_chars`` is not greater than zero.
    """
    if max_chars <= 0:
        raise ValueError("max_chars must be greater than zero.")
    text = str(value)
    kinds: list[str] = []
    for kind, pattern in _REDACTION_PATTERNS:
        text, replacements = pattern.subn(f"[REDACTED:{kind}]", text)
        if replacements:
            kinds.append(kind)
    truncated = len(text) > max_chars
    if truncated:
        marker = "...[TRUNCATED]"
        text = text[: max(0, max_chars - len(marker))] + marker
    return RedactionResult(
        text=text,
        redaction_kinds=tuple(kinds),
        truncated=truncated,
    )


def sanitize_span_attributes(
    attributes: dict[str, AttributeValue] | None,
    *,
    max_chars: int = 256,
) -> dict[str, AttributeValue]:
    """Validate and sanitize span attributes against the finite schema.

    Args:
        attributes: Code-owned telemetry attributes, or ``None``.
        max_chars: Maximum emitted length for every string value.

    Returns:
        Detached attributes safe for export.

    Raises:
        TypeError: If an attribute value is not an accepted scalar or tuple.
        ValueError: If an attribute name is not explicitly allowlisted.
    """
    sanitized: dict[str, AttributeValue] = {}
    for name, value in (attributes or {}).items():
        if name not in SAFE_SPAN_ATTRIBUTES:
            raise ValueError(f"Span attribute {name!r} is not allowlisted.")
        sanitized[name] = _sanitize_attribute_value(value, max_chars=max_chars)
    return sanitized


def _sanitize_attribute_value(
    value: AttributeValue,
    *,
    max_chars: int,
) -> AttributeValue:
    """Sanitize one validated scalar or homogeneous tuple value."""
    if isinstance(value, str):
        return redact_text(value, max_chars=max_chars).text
    if isinstance(value, (bool, int, float)):
        return value
    if isinstance(value, tuple) and all(
        isinstance(item, (bool, int, float, str)) for item in value
    ):
        return tuple(
            redact_text(item, max_chars=max_chars).text
            if isinstance(item, str)
            else item
            for item in value
        )
    raise TypeError("Span attributes must use safe scalar or tuple values.")
