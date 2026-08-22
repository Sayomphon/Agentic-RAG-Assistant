from __future__ import annotations

import unittest
from datetime import datetime, timezone

from qdrant_client import QdrantClient, models

from src.retrievers.qdrant_payload import (
    EnterprisePayloadError,
    authorized_payload_to_hit,
)
from src.security import IdentityContext, is_payload_authorized
from src.security.qdrant_filter import build_authorization_filter

AS_OF = datetime(2026, 8, 22, tzinfo=timezone.utc)


def _identity(*, groups: tuple[str, ...] = ("hr",)) -> IdentityContext:
    return IdentityContext(
        user_id="employee-1",
        tenant_id="tenant-a",
        acl_groups=groups,
        allowed_classifications=("public", "internal"),
    )


def _payload(title: str, **overrides: object) -> dict[str, object]:
    payload: dict[str, object] = {
        "chunk_id": f"chunk-{title.lower().replace(' ', '-')}",
        "document_id": f"document-{title.lower().replace(' ', '-')}",
        "document_version": "version-1",
        "source_uri": "file:///synthetic.txt",
        "source_file": "synthetic.txt",
        "title": title,
        "content": f"{title} evidence",
        "stable_index": 1,
        "tenant_id": "tenant-a",
        "classification": "internal",
        "acl_groups": ["hr"],
        "is_deleted": False,
        "effective_from": "2020-01-01T00:00:00Z",
        "effective_to": None,
    }
    payload.update(overrides)
    return payload


class QdrantAuthorizationFilterTests(unittest.TestCase):
    def setUp(self) -> None:
        self.client = QdrantClient(":memory:")
        self.client.create_collection(
            "protected",
            vectors_config=models.VectorParams(size=2, distance=models.Distance.COSINE),
        )
        payloads = (
            _payload("Allowed private", stable_index=1),
            _payload("Allowed public", acl_groups=[], stable_index=2),
            _payload("Denied group", acl_groups=["finance"], stable_index=3),
            _payload("Cross tenant", tenant_id="tenant-b", stable_index=4),
            _payload("Denied class", classification="secret", stable_index=5),
            _payload("Deleted", is_deleted=True, stable_index=6),
            _payload(
                "Expired",
                effective_to="2026-08-22T00:00:00Z",
                stable_index=7,
            ),
            _payload(
                "Future",
                effective_from="2030-01-01T00:00:00Z",
                stable_index=8,
            ),
            _payload("Malformed ACL", stable_index=9),
        )
        payloads[-1].pop("acl_groups")
        self.payloads = payloads
        self.client.upsert(
            "protected",
            points=[
                models.PointStruct(id=index, vector=[1.0, 0.0], payload=payload)
                for index, payload in enumerate(payloads, start=1)
            ],
        )

    def tearDown(self) -> None:
        self.client.close()

    def _filtered_titles(self, identity: IdentityContext) -> list[str]:
        records, _ = self.client.scroll(
            "protected",
            scroll_filter=build_authorization_filter(identity, as_of=AS_OF),
            limit=20,
            with_payload=True,
        )
        return [record.payload["title"] for record in records]

    def test_filter_enforces_every_policy_dimension_before_retrieval(self) -> None:
        self.assertEqual(
            self._filtered_titles(_identity()),
            ["Allowed private", "Allowed public"],
        )

    def test_identity_without_groups_sees_only_public_records(self) -> None:
        self.assertEqual(
            self._filtered_titles(_identity(groups=())),
            ["Allowed public"],
        )

    def test_qdrant_filter_matches_pure_policy_for_every_fixture(self) -> None:
        actual = set(self._filtered_titles(_identity()))
        expected = {
            payload["title"]
            for payload in self.payloads
            if is_payload_authorized(payload, _identity(), as_of=AS_OF)
        }
        self.assertEqual(actual, expected)

    def test_filter_rejects_unvalidated_identity_and_naive_time(self) -> None:
        with self.assertRaises(ValueError):
            build_authorization_filter(object(), as_of=AS_OF)  # type: ignore[arg-type]
        with self.assertRaises(ValueError):
            build_authorization_filter(_identity(), as_of=datetime(2026, 8, 22))


class AuthorizedPayloadAdapterTests(unittest.TestCase):
    def test_adapter_preserves_document_identity_without_exposing_acl(self) -> None:
        hit = authorized_payload_to_hit(
            _payload("Allowed", stable_index=17),
            score=0.9,
            source="dense",
            identity=_identity(),
            as_of=AS_OF,
            config_version="enterprise-v1",
        )
        self.assertEqual(hit.title, "Allowed")
        self.assertEqual(hit.chunk.index, 17)
        self.assertEqual(hit.metadata.document_version, "version-1")
        self.assertNotIn("hr", hit.metadata.applied_filter)

    def test_adapter_checks_authorization_before_materializing_content(self) -> None:
        marker = "NEVER_REACH_CANDIDATE"
        with self.assertRaises(EnterprisePayloadError) as captured:
            authorized_payload_to_hit(
                _payload(marker, tenant_id="tenant-b"),
                score=1.0,
                source="dense",
                identity=_identity(),
                as_of=AS_OF,
                config_version="enterprise-v1",
            )
        self.assertNotIn(marker, str(captured.exception))

    def test_adapter_rejects_invalid_score_and_incomplete_payload(self) -> None:
        with self.assertRaises(EnterprisePayloadError):
            authorized_payload_to_hit(
                _payload("Allowed"),
                score=float("nan"),
                source="dense",
                identity=_identity(),
                as_of=AS_OF,
                config_version="enterprise-v1",
            )
        incomplete = _payload("Allowed")
        incomplete.pop("document_version")
        with self.assertRaises(EnterprisePayloadError):
            authorized_payload_to_hit(
                incomplete,
                score=1.0,
                source="dense",
                identity=_identity(),
                as_of=AS_OF,
                config_version="enterprise-v1",
            )


if __name__ == "__main__":
    unittest.main()
