"""Strict UTF-8 parser and conservative normalizer for handbook sections."""

from __future__ import annotations

import hashlib
import re

from src.ingestion.schemas import ParsedDocument, ParsedSection, SourceRecord

SECTION_PATTERN = re.compile(r"^--- (?P<title>.+?) ---$", re.MULTILINE)


class SourceEncodingError(ValueError):
    """Raised when a source is not valid UTF-8."""


class SourceParseError(ValueError):
    """Raised when a source contains no usable titled sections."""


def normalize_text(text: str) -> str:
    """Normalize line endings and trailing whitespace, preserving structure."""
    normalized = text.replace("\r\n", "\n").replace("\r", "\n")
    lines = [line.rstrip() for line in normalized.split("\n")]
    while lines and not lines[0].strip():
        lines.pop(0)
    while lines and not lines[-1].strip():
        lines.pop()
    return "\n".join(lines)


def parse_source(source: SourceRecord) -> ParsedDocument:
    """Read and parse one source without logging or returning raw failures."""
    try:
        raw = source.path.read_text(encoding="utf-8")
    except UnicodeDecodeError as exc:
        raise SourceEncodingError(
            f"Source '{source.source_file}' must be valid UTF-8."
        ) from exc
    return parse_source_text(source, raw)


def parse_source_text(source: SourceRecord, raw: str) -> ParsedDocument:
    """Parse source text into normalized sections with stable warning codes."""
    normalized = normalize_text(raw)
    parts = SECTION_PATTERN.split(normalized)
    warnings: list[str] = []
    if parts and parts[0].strip():
        warnings.append("ignored_nonempty_preamble")

    sections: list[ParsedSection] = []
    title_occurrences: dict[str, int] = {}
    for title, body in zip(parts[1::2], parts[2::2]):
        clean_title = title.strip()
        clean_body = normalize_text(body)
        occurrence = title_occurrences.get(clean_title, 0)
        title_occurrences[clean_title] = occurrence + 1
        if occurrence:
            warnings.append(f"duplicate_section_title:{clean_title}")
        if not clean_body:
            warnings.append(f"empty_section:{clean_title}")
            continue
        sections.append(
            ParsedSection(
                title=clean_title,
                body=clean_body,
                source_file=source.source_file,
                source_uri=source.source_uri,
                section_path=(clean_title,),
                logical_order=len(sections),
                path_occurrence=occurrence,
            )
        )

    if not sections:
        raise SourceParseError(
            f"No '--- Section Title ---' sections found in {source.source_file}."
        )

    digest = hashlib.sha256(normalized.encode("utf-8")).hexdigest()
    return ParsedDocument(
        source=source,
        content_hash=f"sha256:{digest}",
        document_version=f"sha256:{digest[:16]}",
        sections=tuple(sections),
        warnings=tuple(warnings),
    )
