"""Enterprise Phase 5 mounted-secret boundary tests."""

from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from src.config import openai_api_key, openai_credential_configured
from src.security.secrets import load_secret


class SecretLoadingTests(unittest.TestCase):
    """Pin unambiguous, bounded and content-free secret loading."""

    def test_direct_and_mounted_values_are_supported_independently(self) -> None:
        self.assertEqual(
            load_secret("SERVICE_TOKEN", environ={"SERVICE_TOKEN": "direct-value"}),
            "direct-value",
        )
        with tempfile.TemporaryDirectory() as directory:
            secret_file = Path(directory) / "service-token"
            secret_file.write_text("mounted-value\n", encoding="utf-8")
            self.assertEqual(
                load_secret(
                    "SERVICE_TOKEN",
                    environ={"SERVICE_TOKEN_FILE": str(secret_file)},
                ),
                "mounted-value",
            )

    def test_ambiguous_or_malformed_configuration_fails_fast(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            secret_file = Path(directory) / "service-token"
            secret_file.write_text("never-reflected-value", encoding="utf-8")
            cases = (
                {
                    "SERVICE_TOKEN": "direct-value",
                    "SERVICE_TOKEN_FILE": str(secret_file),
                },
                {"SERVICE_TOKEN_FILE": "relative/path"},
                {"SERVICE_TOKEN": " surrounding-whitespace "},
            )
            for environment in cases:
                with self.subTest(environment=tuple(environment)), self.assertRaises(
                    (OSError, ValueError)
                ) as caught:
                    load_secret("SERVICE_TOKEN", environ=environment)
                self.assertNotIn("never-reflected-value", str(caught.exception))
                self.assertNotIn("direct-value", str(caught.exception))

    def test_symlink_control_characters_and_oversized_files_are_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            target = root / "target"
            target.write_text("safe-value", encoding="utf-8")
            link = root / "link"
            link.symlink_to(target)
            control = root / "control"
            control.write_bytes(b"unsafe\x00value")
            oversized = root / "oversized"
            oversized.write_bytes(b"x" * 17)
            cases = (
                (link, 65_536),
                (control, 65_536),
                (oversized, 16),
            )
            for path, limit in cases:
                with self.subTest(path=path.name), self.assertRaises(
                    (OSError, ValueError)
                ):
                    load_secret(
                        "SERVICE_TOKEN",
                        environ={"SERVICE_TOKEN_FILE": str(path)},
                        max_bytes=limit,
                    )

    def test_openai_helper_uses_existing_key_or_file_without_network(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            secret_file = Path(directory) / "openai-key"
            secret_file.write_text("existing-test-key\n", encoding="utf-8")
            with patch.dict(
                os.environ,
                {"OPENAI_API_KEY_FILE": str(secret_file)},
                clear=True,
            ):
                self.assertEqual(openai_api_key(), "existing-test-key")
                self.assertTrue(openai_credential_configured())


if __name__ == "__main__":
    unittest.main()
