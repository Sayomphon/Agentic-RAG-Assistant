"""Static Enterprise Phase 5 supply-chain policy tests."""

from __future__ import annotations

import re
import unittest
from pathlib import Path

from scripts.security_scan import scan_text
from scripts.verify_frozen_release import FROZEN_RELEASE_PATH, FROZEN_RELEASE_TREE


class SupplyChainPolicyTests(unittest.TestCase):
    """Pin dependency, workflow, secret and immutable-release controls."""

    def test_runtime_and_security_dependencies_are_pinned(self) -> None:
        runtime = Path("requirements.txt").read_text(encoding="utf-8").splitlines()
        tools = Path("requirements-security.txt").read_text(
            encoding="utf-8"
        ).splitlines()
        runtime_entries = [line for line in runtime if line and not line.startswith("#")]
        tool_entries = [
            line
            for line in tools
            if line and not line.startswith(("#", "-r "))
        ]
        self.assertTrue(runtime_entries)
        self.assertTrue(all("==" in line for line in runtime_entries))
        self.assertTrue(all("==" in line for line in tool_entries))
        self.assertIn("pip-audit==2.10.1", tool_entries)
        self.assertIn("cyclonedx-bom==7.3.1", tool_entries)

    def test_workflow_actions_use_full_commit_identifiers(self) -> None:
        workflows = sorted(Path(".github/workflows").glob("*.yml"))
        self.assertTrue(workflows)
        workflow_text = "\n".join(
            path.read_text(encoding="utf-8") for path in workflows
        )
        actions = re.findall(r"uses:\s*[^@\s]+@([^\s]+)", workflow_text)
        self.assertTrue(actions)
        self.assertTrue(all(re.fullmatch(r"[0-9a-f]{40}", item) for item in actions))
        self.assertIn("permissions:\n  contents: read", workflow_text)
        security_workflow = Path(
            ".github/workflows/quality-security.yml"
        ).read_text(encoding="utf-8")
        self.assertIn("fetch-depth: 0", security_workflow)

    def test_security_workflow_builds_scans_and_retains_image_evidence(self) -> None:
        workflow = Path(".github/workflows/quality-security.yml").read_text(
            encoding="utf-8"
        )
        required_controls = (
            "container-supply-chain:",
            "docker build --pull --tag agentic-rag-api:ci .",
            "venv/bin/python -m src.operations.release_readiness",
            "--read-only",
            "--cap-drop ALL",
            "--user 10001:10001",
            "--tmpfs /app/.cache:size=512m,uid=10001,gid=10001,mode=0755",
            "format: cyclonedx-json",
            "syft-version: v1.51.0",
            "severity: HIGH,CRITICAL",
            "ignore-unfixed: false",
            'exit-code: "0"',
            "version: v0.74.0",
            "Production admission remains controlled by the release-readiness gate.",
            "if-no-files-found: error",
            "retention-days: 30",
        )
        for control in required_controls:
            with self.subTest(control=control):
                self.assertIn(control, workflow)
        self.assertNotIn("push: true", workflow)

    def test_runtime_image_removes_install_only_packaging_tools(self) -> None:
        dockerfile = Path("Dockerfile").read_text(encoding="utf-8")
        self.assertIn("/usr/local/lib/python3.11/ensurepip", dockerfile)
        self.assertIn("/usr/local/lib/python3.11/site-packages/pip", dockerfile)

    def test_container_inputs_use_nonzero_immutable_digests(self) -> None:
        dockerfile = Path("Dockerfile").read_text(encoding="utf-8")
        compose = Path("docker-compose.yml").read_text(encoding="utf-8")
        references = [
            *re.findall(r"^FROM\s+(\S+)$", dockerfile, flags=re.MULTILINE),
            *re.findall(r"^\s+image:\s+(\S+)$", compose, flags=re.MULTILINE),
        ]
        self.assertGreaterEqual(len(references), 6)
        for reference in references:
            with self.subTest(reference=reference.split("@", 1)[0]):
                self.assertRegex(reference, r"@sha256:[0-9a-f]{64}$")
                self.assertNotRegex(reference, r"@sha256:0{64}$")

    def test_secret_scanner_emits_only_code_and_path(self) -> None:
        secret = "sk-proj-" + "A" * 32
        findings = scan_text(f"OPENAI_API_KEY={secret}", path="fixture.env")
        self.assertEqual(len(findings), 1)
        self.assertEqual(findings[0].code, "OPENAI_SECRET")
        self.assertNotIn(secret, repr(findings))

    def test_frozen_release_identity_is_explicit(self) -> None:
        self.assertEqual(FROZEN_RELEASE_PATH, "artifacts/releases/track-a-v1.0.0")
        self.assertRegex(FROZEN_RELEASE_TREE, r"^[0-9a-f]{40}$")


if __name__ == "__main__":
    unittest.main()
