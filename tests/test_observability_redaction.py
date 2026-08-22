"""Tests for content-free telemetry and structured-log redaction."""

from __future__ import annotations

import io
import json
import logging
import unittest

from src.observability.logging import RedactingJsonFormatter
from src.observability.redaction import redact_text, sanitize_span_attributes


class TelemetryRedactionTests(unittest.TestCase):
    def test_secret_and_thai_pii_shapes_are_redacted(self) -> None:
        cases = {
            "employee@example.com": "email",
            "+66 81-234-5678": "phone",
            "Bearer abc.def.ghi": "bearer_token",
            "abcdefgh.abcdefgh.abcdefgh": "jwt",
            "sk-proj-" + "abcdefghijklmnopqrstuvwxyz": "api_key",
        }

        for raw, kind in cases.items():
            with self.subTest(kind=kind):
                result = redact_text(f"value={raw}")
                self.assertNotIn(raw, result.text)
                self.assertIn(kind, result.redaction_kinds)

    def test_oversized_value_is_deterministically_bounded(self) -> None:
        result = redact_text("x" * 500, max_chars=64)

        self.assertEqual(len(result.text), 64)
        self.assertTrue(result.truncated)
        self.assertTrue(result.text.endswith("...[TRUNCATED]"))

    def test_unknown_or_content_attributes_are_rejected(self) -> None:
        for name in ("rag.query", "rag.answer", "tenant.id", "custom.label"):
            with self.subTest(name=name):
                with self.assertRaisesRegex(ValueError, "not allowlisted"):
                    sanitize_span_attributes({name: "sensitive"})

    def test_allowlisted_string_is_redacted_before_export(self) -> None:
        attributes = sanitize_span_attributes(
            {"rag.reason_code": "Bearer confidential-token"}
        )

        self.assertNotIn("confidential-token", attributes["rag.reason_code"])


class StructuredLoggingTests(unittest.TestCase):
    def test_json_output_redacts_message_and_omits_traceback(self) -> None:
        stream = io.StringIO()
        handler = logging.StreamHandler(stream)
        handler.setFormatter(RedactingJsonFormatter(max_chars=256))
        logger = logging.getLogger("test.observability.redaction")
        logger.handlers = [handler]
        logger.propagate = False
        logger.setLevel(logging.INFO)

        try:
            raise RuntimeError("provider leaked employee@example.com")
        except RuntimeError:
            logger.exception("Bearer abc.def.ghi")

        payload = json.loads(stream.getvalue())
        self.assertEqual(payload["error_type"], "RuntimeError")
        self.assertNotIn("employee@example.com", stream.getvalue())
        self.assertNotIn("abc.def.ghi", stream.getvalue())
        self.assertNotIn("Traceback", stream.getvalue())


if __name__ == "__main__":
    unittest.main()
