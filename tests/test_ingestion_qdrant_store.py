from __future__ import annotations

import tempfile
import unittest
import warnings
from pathlib import Path

from qdrant_client import QdrantClient, models

from src.ingestion.diff import compute_incremental_diff
from src.ingestion.qdrant_store import QdrantStore, QdrantStoreError
from src.ingestion.records import build_chunk_records


def _build(path: Path, root: Path):
    return build_chunk_records(path, tenant_id="tenant-a", project_root=root)


class IncrementalDiffTests(unittest.TestCase):
    def test_new_unchanged_changed_and_deleted_are_classified(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            path = root / "kb.txt"
            path.write_text("--- A ---\none\n--- B ---\ntwo", encoding="utf-8")
            initial = _build(path, root)
            store = QdrantStore(QdrantClient(":memory:"), "test")
            with warnings.catch_warnings():
                warnings.simplefilter("ignore", UserWarning)
                store.apply(
                    compute_incremental_diff(initial.records, ()),
                    ([1.0, 0.0, 0.0], [0.0, 1.0, 0.0]),
                    vector_size=3,
                    batch_size=2,
                    delete_mode="tombstone",
                    timestamp="2026-08-11T00:00:00Z",
                )
            existing = store.load_existing(
                tenant_id="tenant-a", ingestion_scope=initial.ingestion_scope
            )
            self.assertEqual(compute_incremental_diff(initial.records, existing).counts(), {
                "new": 0, "changed": 0, "unchanged": 2, "deleted": 0
            })

            path.write_text("--- A ---\nchanged", encoding="utf-8")
            updated = _build(path, root)
            diff = compute_incremental_diff(updated.records, existing)
            self.assertEqual(diff.counts(), {
                "new": 0, "changed": 1, "unchanged": 0, "deleted": 1
            })

            with warnings.catch_warnings():
                warnings.simplefilter("ignore", UserWarning)
                counts = store.apply(
                    diff,
                    ([0.0, 0.0, 1.0],),
                    vector_size=3,
                    batch_size=2,
                    delete_mode="tombstone",
                    timestamp="2026-08-11T01:00:00Z",
                )
            self.assertEqual(counts["updated"], 1)
            after = store.load_existing(
                tenant_id="tenant-a", ingestion_scope=initial.ingestion_scope
            )
            self.assertEqual(sum(item.is_deleted for item in after), 1)

    def test_scope_filter_prevents_cross_source_deletion(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            first_path = root / "first.txt"
            second_path = root / "second.txt"
            first_path.write_text("--- A ---\none", encoding="utf-8")
            second_path.write_text("--- B ---\ntwo", encoding="utf-8")
            first = _build(first_path, root)
            second = _build(second_path, root)
            store = QdrantStore(QdrantClient(":memory:"), "test")
            with warnings.catch_warnings():
                warnings.simplefilter("ignore", UserWarning)
                store.apply(
                    compute_incremental_diff(first.records, ()),
                    ([1.0, 0.0],),
                    vector_size=2,
                    batch_size=1,
                    delete_mode="tombstone",
                )
                store.apply(
                    compute_incremental_diff(second.records, ()),
                    ([0.0, 1.0],),
                    vector_size=2,
                    batch_size=1,
                    delete_mode="tombstone",
                )
            first_existing = store.load_existing(
                tenant_id="tenant-a", ingestion_scope=first.ingestion_scope
            )
            second_existing = store.load_existing(
                tenant_id="tenant-a", ingestion_scope=second.ingestion_scope
            )
            self.assertEqual(len(first_existing), 1)
            self.assertEqual(len(second_existing), 1)
            self.assertNotEqual(first_existing[0].chunk_id, second_existing[0].chunk_id)


class QdrantSchemaTests(unittest.TestCase):
    def test_collection_is_cosine_and_rejects_dimension_mismatch(self) -> None:
        client = QdrantClient(":memory:")
        store = QdrantStore(client, "test")
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", UserWarning)
            self.assertTrue(store.ensure_collection(3))
            self.assertFalse(store.ensure_collection(3))
        info = client.get_collection("test")
        self.assertEqual(info.config.params.vectors.size, 3)
        self.assertEqual(info.config.params.vectors.distance, models.Distance.COSINE)
        with self.assertRaisesRegex(QdrantStoreError, "dimension mismatch"):
            store.ensure_collection(4)

    def test_vector_validation_fails_before_qdrant_write(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            path = root / "kb.txt"
            path.write_text("--- A ---\none", encoding="utf-8")
            result = _build(path, root)
            store = QdrantStore(QdrantClient(":memory:"), "test")
            with warnings.catch_warnings():
                warnings.simplefilter("ignore", UserWarning)
                with self.assertRaisesRegex(ValueError, "finite"):
                    store.apply(
                        compute_incremental_diff(result.records, ()),
                        ([float("nan"), 0.0],),
                        vector_size=2,
                        batch_size=1,
                        delete_mode="tombstone",
                    )
            self.assertFalse(store.client.collection_exists("test"))


if __name__ == "__main__":
    unittest.main()
