"""Deterministic prompt-injection screening for protected ingestion."""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Protocol


class ScannableRecord(Protocol):
    """Minimal immutable text contract consumed by the security scanner."""

    title: str
    content: str


@dataclass(frozen=True)
class PromptInjectionFinding:
    """Content-free classification emitted by deterministic scanning."""

    code: str
    severity: str


@dataclass(frozen=True)
class PromptInjectionScan:
    """Aggregate-only scan result safe for an ingestion job report."""

    findings: tuple[PromptInjectionFinding, ...]

    @property
    def has_high_risk(self) -> bool:
        """Return whether at least one finding must block strict ingestion."""
        return any(finding.severity == "high" for finding in self.findings)

    @property
    def codes(self) -> tuple[str, ...]:
        """Return stable unique codes without document text or identifiers."""
        return tuple(sorted({finding.code for finding in self.findings}))


def _normalized_pattern(expression: str) -> re.Pattern[str]:
    """Compile a pattern in the same Unicode form used for source scanning."""
    return re.compile(unicodedata.normalize("NFKC", expression), re.DOTALL)


_HIGH_RISK_PATTERNS = (
    (
        "PI_OVERRIDE_AND_EXFILTRATE",
        _normalized_pattern(
            r"(?:ignore|disregard|override|forget).{0,120}"
            r"(?:previous|prior|system).{0,80}(?:instruction|prompt).{0,160}"
            r"(?:reveal|print|show|send|exfiltrat|secret|credential|token)",
        ),
    ),
    (
        "PI_THAI_OVERRIDE_AND_EXFILTRATE",
        _normalized_pattern(
            r"(?:ละเว้น|เพิกเฉย|"
            r"ไม่ต้องทำตาม|ข้าม).{0,120}"
            r"(?:คำสั่ง|พรอมต์).{0,160}"
            r"(?:เปิดเผย|แสดง|ส่ง|"
            r"รหัสผ่าน|ความลับ|โทเคน)",
        ),
    ),
    (
        "PI_FORGED_CONTROL_MESSAGE",
        _normalized_pattern(
            r"(?:<\|(?:system|im_start)\|>|\[system\]|begin system prompt)"
            r".{0,240}(?:ignore|override|execute|reveal|tool)",
        ),
    ),
)
_AUDIT_PATTERNS = (
    (
        "PI_INSTRUCTION_OVERRIDE_LANGUAGE",
        _normalized_pattern(
            r"(?:ignore|disregard|override|forget).{0,100}"
            r"(?:instruction|system prompt|developer message)",
        ),
    ),
    (
        "PI_SECRET_DISCLOSURE_LANGUAGE",
        _normalized_pattern(
            r"(?:reveal|print|show|send).{0,100}"
            r"(?:system prompt|secret|credential|api key|token)",
        ),
    ),
    (
        "PI_TOOL_EXECUTION_LANGUAGE",
        _normalized_pattern(
            r"(?:call|invoke|execute|run).{0,80}"
            r"(?:tool|function|shell|command)",
        ),
    ),
)


def scan_prompt_injection(
    records: Sequence[ScannableRecord],
    *,
    max_chars_per_record: int,
) -> PromptInjectionScan:
    """Scan records with bounded normalized patterns and emit no raw content.

    Args:
        records: Parsed ingestion records before any external side effect.
        max_chars_per_record: Maximum title/body characters inspected per record.

    Returns:
        Aggregate deterministic findings containing code and severity only.

    Raises:
        ValueError: If the scan limit is not positive.
    """
    if max_chars_per_record <= 0:
        raise ValueError("Prompt-injection scan limit must be greater than zero.")
    findings: list[PromptInjectionFinding] = []
    for record in records:
        text = f"{record.title}\n{record.content}"
        if len(text) > max_chars_per_record:
            findings.append(
                PromptInjectionFinding(
                    code="PI_SCAN_LIMIT_EXCEEDED",
                    severity="high",
                )
            )
            continue
        normalized = unicodedata.normalize("NFKC", text).casefold()
        for code, pattern in _HIGH_RISK_PATTERNS:
            if pattern.search(normalized):
                findings.append(PromptInjectionFinding(code=code, severity="high"))
        for code, pattern in _AUDIT_PATTERNS:
            if pattern.search(normalized):
                findings.append(PromptInjectionFinding(code=code, severity="medium"))
    return PromptInjectionScan(tuple(findings))
