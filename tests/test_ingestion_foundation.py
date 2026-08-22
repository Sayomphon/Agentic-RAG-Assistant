from __future__ import annotations

import tempfile
import unittest
import uuid
from pathlib import Path

from src.ingestion.ids import (
    content_hash,
    corpus_manifest_hash,
    deterministic_chunk_id,
    deterministic_document_id,
    qdrant_point_id,
)
from src.ingestion.parser import SourceEncodingError, normalize_text, parse_source
from src.ingestion.records import build_chunk_records, detect_language
from src.ingestion.sources import SourceDiscoveryError, discover_text_sources


class SourceDiscoveryTests(unittest.TestCase):
    def test_single_file_and_directory_are_canonical_and_deterministic(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "b.txt").write_text("--- B ---\nbody", encoding="utf-8")
            (root / "a.txt").write_text("--- A ---\nbody", encoding="utf-8")
            nested = root / "nested"
            nested.mkdir()
            (nested / "ignored.txt").write_text("--- X ---\nbody", encoding="utf-8")

            records = discover_text_sources(root, project_root=root)

            self.assertEqual([record.source_uri for record in records], ["a.txt", "b.txt"])
            self.assertEqual({record.ingestion_scope for record in records}, {"."})
            self.assertEqual(
                discover_text_sources(root / "a.txt", project_root=root)[0].source_uri,
                "a.txt",
            )

    def test_missing_empty_and_unsupported_sources_fail_clearly(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            with self.assertRaises(FileNotFoundError):
                discover_text_sources(root / "missing.txt", project_root=root)
            with self.assertRaisesRegex(SourceDiscoveryError, "contains no .txt"):
                discover_text_sources(root, project_root=root)
            binary = root / "data.pdf"
            binary.write_bytes(b"pdf")
            with self.assertRaisesRegex(SourceDiscoveryError, "accepts .txt"):
                discover_text_sources(binary, project_root=root)


class ParserTests(unittest.TestCase):
    def test_normalization_preserves_thai_indentation_and_table_structure(self) -> None:
        text = "\r\n--- นโยบาย ---  \r\n  รายการ 1  \r\n\r\n| A | B |  \r\n"
        normalized = normalize_text(text)
        self.assertEqual(normalized, "--- นโยบาย ---\n  รายการ 1\n\n| A | B |")

    def test_parser_returns_sections_and_sanitized_warnings(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            path = root / "kb.txt"
            path.write_text(
                "preamble\n--- Policy ---\nfirst\n--- Empty ---\n\n"
                "--- Policy ---\nsecond",
                encoding="utf-8",
            )
            source = discover_text_sources(path, project_root=root)[0]

            parsed = parse_source(source)

            self.assertEqual([section.body for section in parsed.sections], ["first", "second"])
            self.assertEqual([section.path_occurrence for section in parsed.sections], [0, 1])
            self.assertEqual(
                parsed.warnings,
                (
                    "ignored_nonempty_preamble",
                    "empty_section:Empty",
                    "duplicate_section_title:Policy",
                ),
            )
            self.assertTrue(parsed.document_version.startswith("sha256:"))

    def test_invalid_utf8_is_rejected_without_echoing_content(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            path = root / "bad.txt"
            path.write_bytes(b"--- Bad ---\n\xffsecret")
            source = discover_text_sources(path, project_root=root)[0]
            with self.assertRaisesRegex(SourceEncodingError, "must be valid UTF-8") as caught:
                parse_source(source)
            self.assertNotIn("secret", str(caught.exception))


class DeterministicIdentityTests(unittest.TestCase):
    def test_ids_are_stable_scoped_and_qdrant_compatible(self) -> None:
        document_id = deterministic_document_id("tenant-a", "local_file", "kb.txt")
        self.assertEqual(
            document_id,
            deterministic_document_id("tenant-a", "local_file", "kb.txt"),
        )
        self.assertNotEqual(
            document_id,
            deterministic_document_id("tenant-b", "local_file", "kb.txt"),
        )
        chunk_id = deterministic_chunk_id(document_id, ("Policy",), 0)
        self.assertNotEqual(chunk_id, deterministic_chunk_id(document_id, ("Policy",), 1))
        self.assertEqual(str(uuid.UUID(qdrant_point_id(chunk_id))), qdrant_point_id(chunk_id))

    def test_content_hash_normalizes_line_endings_and_trailing_space(self) -> None:
        self.assertEqual(
            content_hash("Policy", "บรรทัดหนึ่ง\r\nบรรทัดสอง  \r\n"),
            content_hash("Policy", "บรรทัดหนึ่ง\nบรรทัดสอง"),
        )

    def test_record_build_is_stable_rich_and_order_independent_for_manifest(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            path = root / "kb.txt"
            path.write_text(
                "--- English Policy ---\nEnglish body\n"
                "--- นโยบาย ---\nข้อความภาษาไทย",
                encoding="utf-8",
            )
            first = build_chunk_records(
                path,
                tenant_id="tenant-a",
                acl_groups=(" employee ", "employee", "manager"),
                project_root=root,
            )
            second = build_chunk_records(path, tenant_id="tenant-a", project_root=root)

            self.assertEqual([r.chunk_id for r in first.records], [r.chunk_id for r in second.records])
            self.assertEqual(first.records[0].acl_groups, ("employee", "manager"))
            self.assertEqual([record.language for record in first.records], ["en", "th"])
            self.assertEqual(first.records[0].payload(ingested_at="now")["is_deleted"], False)
            self.assertEqual(
                corpus_manifest_hash(reversed(first.records)),
                corpus_manifest_hash(first.records),
            )

    def test_security_metadata_is_canonical_for_qdrant_filter_matching(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            path = root / "policy.txt"
            path.write_text("--- Policy ---\nEvidence", encoding="utf-8")
            built = build_chunk_records(
                path,
                tenant_id=" Tenant-A ",
                classification=" INTERNAL ",
                acl_groups=(" ฝ่ายบุคคล ", "HR  Managers", "hr managers"),
                project_root=root,
            )
        record = built.records[0]
        self.assertEqual(record.tenant_id, "tenant-a")
        self.assertEqual(record.classification, "internal")
        self.assertEqual(record.acl_groups, ("hr managers", "ฝ่ายบุคคล"))

    def test_language_detection_handles_mixed_and_unknown(self) -> None:
        self.assertEqual(detect_language("สิทธิ leave"), "mixed")
        self.assertEqual(detect_language("123"), "unknown")


if __name__ == "__main__":
    unittest.main()
