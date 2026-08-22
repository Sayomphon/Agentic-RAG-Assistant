"""Opt-in structured logging with redaction at the output boundary."""

from __future__ import annotations

import json
import logging
import sys
from datetime import datetime, timezone
from typing import TextIO

from src.observability.redaction import redact_text

_HANDLER_MARKER = "_agentic_rag_structured_handler"


class RedactingJsonFormatter(logging.Formatter):
    """Render a bounded JSON record without traceback or arbitrary extras."""

    def __init__(self, *, max_chars: int = 256) -> None:
        """Initialize one formatter with a bounded message length."""
        super().__init__()
        if max_chars <= 0:
            raise ValueError("max_chars must be greater than zero.")
        self._max_chars = max_chars

    def format(self, record: logging.LogRecord) -> str:
        """Return one sanitized JSON log line."""
        try:
            message = record.getMessage()
        except Exception:
            message = "Log message formatting failed."
        payload: dict[str, str] = {
            "timestamp": datetime.fromtimestamp(
                record.created,
                tz=timezone.utc,
            ).isoformat(),
            "severity": record.levelname,
            "logger": redact_text(
                record.name,
                max_chars=self._max_chars,
            ).text,
            "message": redact_text(
                message,
                max_chars=self._max_chars,
            ).text,
        }
        if record.exc_info and record.exc_info[0] is not None:
            payload["error_type"] = record.exc_info[0].__name__
        return json.dumps(payload, ensure_ascii=False, sort_keys=True)


def configure_structured_logging(
    *,
    enabled: bool,
    max_chars: int,
    stream: TextIO | None = None,
) -> bool:
    """Install one idempotent root JSON handler when explicitly enabled.

    Args:
        enabled: Whether structured output is explicitly enabled.
        max_chars: Maximum logger and message length.
        stream: Optional output stream for tests or embedding applications.

    Returns:
        Whether a new handler was installed.
    """
    if not enabled:
        return False
    root = logging.getLogger()
    if any(getattr(handler, _HANDLER_MARKER, False) for handler in root.handlers):
        return False
    handler = logging.StreamHandler(stream or sys.stderr)
    handler.setFormatter(RedactingJsonFormatter(max_chars=max_chars))
    setattr(handler, _HANDLER_MARKER, True)
    root.addHandler(handler)
    return True
