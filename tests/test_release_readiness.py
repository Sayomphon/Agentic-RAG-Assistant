"""Enterprise Phase 5 production release-readiness admission tests."""

from __future__ import annotations

import contextlib
import io
import json
import tempfile
import unittest
from pathlib import Path

from src.operations.release_readiness import (
    DEFAULT_READINESS_PATH,
    ProductionReleaseBlocked,
    ReadinessValidationError,
    load_release_readiness,
    main,
    require_production_ready,
    scan_deployment_placeholders,
)


class ReleaseReadinessTests(unittest.TestCase):
    """Pin strict evidence consistency and fail-closed production admission."""

    @classmethod
    def setUpClass(cls) -> None:
        """Load the versioned required check identities from the current record."""
        cls.current_record = json.loads(
            DEFAULT_READINESS_PATH.read_text(encoding="utf-8")
        )
        cls.check_ids = tuple(item["id"] for item in cls.current_record["checks"])

    def _record(self, *, status: str = "passed") -> dict[str, object]:
        """Return one internally consistent readiness fixture."""
        checks = [
            {
                "id": check_id,
                "status": status,
                "owner": "Accountable Owner",
                "evidence": [f"https://evidence.example.test/{check_id}"],
            }
            for check_id in self.check_ids
        ]
        ready = status == "passed"
        return {
            "schema_version": "enterprise-phase5-readiness-v1",
            "release_candidate": "phase5-test",
            "overall_status": "ready" if ready else "environment_gates_pending",
            "checks": checks,
            "production_release_allowed": ready,
        }

    @staticmethod
    def _write(root: Path, payload: dict[str, object]) -> Path:
        """Write one temporary JSON record for strict-loader tests."""
        path = root / "readiness.json"
        path.write_text(json.dumps(payload), encoding="utf-8")
        return path

    def test_current_record_is_valid_but_production_remains_blocked(self) -> None:
        readiness = load_release_readiness(DEFAULT_READINESS_PATH)
        self.assertFalse(readiness.production_release_allowed)
        self.assertGreater(readiness.blocking_check_count, 0)
        with self.assertRaises(ProductionReleaseBlocked):
            require_production_ready(
                readiness,
                deployment_root=Path("deploy/kubernetes/base"),
            )
        with contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(main(["--require-ready"]), 1)

    def test_passed_checks_require_evidence_and_consistent_decision(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            payload = self._record()
            payload["checks"][0]["evidence"] = []  # type: ignore[index]
            with self.assertRaises(ReadinessValidationError):
                load_release_readiness(self._write(root, payload))

            payload = self._record()
            payload["production_release_allowed"] = False
            with self.assertRaises(ReadinessValidationError):
                load_release_readiness(self._write(root, payload))

    def test_unsafe_evidence_references_fail_closed(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            unsafe_references = (
                "../private/evidence.json",
                "/absolute/evidence.json",
                "file:///private/evidence.json",
                "https://owner:secret@evidence.example.test/report",
                "https://evidence.example.test/report?token=secret",
            )
            for reference in unsafe_references:
                payload = self._record()
                payload["checks"][0]["evidence"] = [reference]  # type: ignore[index]
                with self.subTest(reference=reference), self.assertRaises(
                    ReadinessValidationError
                ):
                    load_release_readiness(self._write(root, payload))

    def test_missing_duplicate_and_unknown_checks_fail_closed(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            cases = []
            missing = self._record()
            missing["checks"] = missing["checks"][:-1]  # type: ignore[index]
            cases.append(missing)
            duplicate = self._record()
            duplicate["checks"][-1] = duplicate["checks"][0]  # type: ignore[index]
            cases.append(duplicate)
            unknown = self._record()
            unknown["checks"][0]["id"] = "unreviewed-check"  # type: ignore[index]
            cases.append(unknown)
            for payload in cases:
                with self.subTest(case=len(payload["checks"])), self.assertRaises(
                    ReadinessValidationError
                ):
                    load_release_readiness(self._write(root, payload))

    def test_duplicate_json_keys_and_symlink_records_are_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            duplicate = root / "duplicate.json"
            duplicate.write_text(
                '{"schema_version":"one","schema_version":"two"}',
                encoding="utf-8",
            )
            with self.assertRaises(ReadinessValidationError):
                load_release_readiness(duplicate)
            target = self._write(root, self._record())
            link = root / "link.json"
            link.symlink_to(target)
            with self.assertRaises(ReadinessValidationError):
                load_release_readiness(link)

    def test_production_admission_handles_deployment_placeholders(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            readiness = load_release_readiness(self._write(root, self._record()))
            deployment = root / "deployment"
            deployment.mkdir()
            manifest = deployment / "deployment.yml"
            manifest.write_text(
                "image: ghcr.io/example/agentic-rag@sha256:" + "0" * 64 + "\n"
                "host: rag.example.invalid\n",
                encoding="utf-8",
            )
            findings = scan_deployment_placeholders(deployment)
            self.assertEqual(
                {finding.code for finding in findings},
                {"EXAMPLE_DOMAIN", "EXAMPLE_IMAGE", "ZERO_IMAGE_DIGEST"},
            )
            with self.assertRaises(ProductionReleaseBlocked):
                require_production_ready(readiness, deployment_root=deployment)

            manifest.write_text(
                "image: registry.corp.test/agentic-rag@sha256:" + "a" * 64 + "\n"
                "host: rag.corp.test\n",
                encoding="utf-8",
            )
            require_production_ready(readiness, deployment_root=deployment)


if __name__ == "__main__":
    unittest.main()
