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
