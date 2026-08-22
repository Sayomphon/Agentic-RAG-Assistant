"""Static platform-neutral Enterprise Phase 5 deployment tests."""

from __future__ import annotations

import json
import unittest
from pathlib import Path

import yaml


class Phase5DeploymentTests(unittest.TestCase):
    """Pin safe defaults without pretending platform gates are complete."""

    @classmethod
    def setUpClass(cls) -> None:
        base = Path("deploy/kubernetes/base")
        cls.deployment = yaml.safe_load((base / "deployment.yml").read_text())
        cls.service = yaml.safe_load((base / "service.yml").read_text())
        cls.network = yaml.safe_load((base / "network-policy.yml").read_text())
        cls.readiness = json.loads(
            Path("docs/operations/PHASE5_RELEASE_READINESS.json").read_text()
        )

    def test_workload_uses_digest_nonroot_readonly_and_no_service_token(self) -> None:
        pod = self.deployment["spec"]["template"]["spec"]
        container = pod["containers"][0]
        self.assertEqual(self.deployment["spec"]["replicas"], 1)
        self.assertRegex(container["image"], r"@sha256:[0-9a-f]{64}$")
        self.assertTrue(pod["securityContext"]["runAsNonRoot"])
        self.assertFalse(pod["automountServiceAccountToken"])
        self.assertTrue(container["securityContext"]["readOnlyRootFilesystem"])
        self.assertEqual(container["securityContext"]["capabilities"]["drop"], ["ALL"])
        self.assertIn("resources", container)
        self.assertIn("readinessProbe", container)

    def test_service_is_private_and_network_is_default_deny(self) -> None:
        self.assertEqual(self.service["spec"]["type"], "ClusterIP")
        self.assertEqual(self.network["spec"]["podSelector"], {})
        self.assertEqual(
            set(self.network["spec"]["policyTypes"]),
            {"Ingress", "Egress"},
        )
        self.assertNotIn("ingress", self.network["spec"])
        self.assertNotIn("egress", self.network["spec"])

    def test_machine_readiness_record_blocks_production(self) -> None:
        self.assertFalse(self.readiness["production_release_allowed"])
        statuses = {item["status"] for item in self.readiness["checks"]}
        self.assertIn("pending_environment", statuses)
        self.assertEqual(
            self.readiness["overall_status"],
            "environment_gates_pending",
        )


if __name__ == "__main__":
    unittest.main()
