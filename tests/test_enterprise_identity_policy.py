from __future__ import annotations

import unittest
from datetime import datetime, timezone

from src.retrievers.base import Chunk, EnterpriseScoredChunk, RetrievalMetadata
from src.security import (
    IdentityContext,
    RetrievalRequest,
    authorization_filter_summary,
    is_payload_authorized,
)

AS_OF = datetime(2026, 8, 22, tzinfo=timezone.utc)


def _identity(**overrides: object) -> IdentityContext:
    values: dict[str, object] = {
        "user_id": "Employee-001",
        "tenant_id": "Tenant-A",
        "acl_groups": ("HR Managers", "พนักงาน"),
        "allowed_classifications": ("Internal", "Public"),
    }
    values.update(overrides)
    return IdentityContext(**values)  # type: ignore[arg-type]


def _payload(**overrides: object) -> dict[str, object]:
    values: dict[str, object] = {
        "tenant_id": "tenant-a",
        "classification": "internal",
        "acl_groups": ["hr managers"],
        "is_deleted": False,
        "effective_from": "2020-01-01T00:00:00Z",
        "effective_to": None,
    }
    values.update(overrides)
    return values


class IdentityContextTests(unittest.TestCase):
    def test_claims_are_normalized_deduplicated_sorted_and_immutable(self) -> None:
        identity = _identity(
            acl_groups=(" พนักงาน ", "HR  Managers", "hr managers"),
            allowed_classifications=("PUBLIC", " internal "),
            roles=(" RAG_INGESTOR ", "rag_ingestor"),
        )
        self.assertEqual(identity.user_id, "employee-001")
        self.assertEqual(identity.tenant_id, "tenant-a")
        self.assertEqual(identity.acl_groups, ("hr managers", "พนักงาน"))
        self.assertEqual(identity.allowed_classifications, ("internal", "public"))
        self.assertEqual(identity.roles, ("rag_ingestor",))
        self.assertIsInstance(hash(identity), int)

    def test_identity_rejects_blank_malformed_or_empty_required_claims(self) -> None:
        cases = (
            {"user_id": " "},
            {"tenant_id": "bad\nclaim"},
            {"allowed_classifications": ()},
            {"acl_groups": "hr"},
        )
        for override in cases:
            with self.subTest(override=override), self.assertRaises(ValueError):
                _identity(**override)

    def test_request_requires_valid_limit_identity_and_aware_time(self) -> None:
        request = RetrievalRequest("policy", 6, _identity(), AS_OF)
        self.assertEqual(request.as_of, AS_OF)
        with self.assertRaises(ValueError):
            RetrievalRequest("policy", 0, _identity(), AS_OF)
        with self.assertRaises(ValueError):
            RetrievalRequest("policy", 6, _identity(), datetime(2026, 8, 22))

    def test_filter_summary_contains_counts_but_no_claim_values(self) -> None:
        summary = authorization_filter_summary(_identity())
        self.assertIn("groups=2", summary)
        self.assertIn("classifications=2", summary)
        self.assertNotIn("employee-001", summary)
        self.assertNotIn("hr managers", summary)
        self.assertNotIn("tenant-a", summary)


class AuthorizationPolicyTests(unittest.TestCase):
    def test_public_or_intersecting_group_is_authorized(self) -> None:
        identity = _identity()
        self.assertTrue(is_payload_authorized(_payload(), identity, as_of=AS_OF))
        self.assertTrue(
            is_payload_authorized(_payload(acl_groups=[]), identity, as_of=AS_OF)
        )

    def test_security_dimensions_fail_closed(self) -> None:
        denied = (
            _payload(tenant_id="tenant-b"),
            _payload(classification="secret"),
            _payload(acl_groups=["finance"]),
            _payload(is_deleted=True),
            _payload(effective_from="2030-01-01T00:00:00Z"),
            _payload(effective_to="2026-08-22T00:00:00Z"),
        )
        for payload in denied:
            with self.subTest(payload=payload):
                self.assertFalse(is_payload_authorized(payload, _identity(), as_of=AS_OF))

    def test_effective_interval_is_start_inclusive_end_exclusive(self) -> None:
        self.assertTrue(
            is_payload_authorized(
                _payload(
                    effective_from="2026-08-22T00:00:00Z",
                    effective_to="2026-08-22T00:00:00.001Z",
                ),
                _identity(),
                as_of=AS_OF,
            )
        )

    def test_invalid_or_incomplete_payload_is_denied_without_exception(self) -> None:
        malformed = (
            {},
            _payload(acl_groups="hr managers"),
            _payload(effective_from="not-a-date"),
            _payload(is_deleted="false"),
        )
        for payload in malformed:
            with self.subTest(payload=payload):
                self.assertFalse(is_payload_authorized(payload, _identity(), as_of=AS_OF))

    def test_optional_metadata_preserves_legacy_scored_chunk_behavior(self) -> None:
        metadata = RetrievalMetadata(
            chunk_id="chunk-1",
            document_id="document-1",
            document_version="v1",
            source_uri="file:///kb.txt",
        )
        hit = EnterpriseScoredChunk(
            Chunk("Policy", "Evidence", 1),
            1.0,
            "bm25",
            metadata=metadata,
        )
        self.assertEqual(hit.as_snippet(), "[Policy]\nEvidence")
        self.assertEqual(hit.metadata, metadata)


if __name__ == "__main__":
    unittest.main()
