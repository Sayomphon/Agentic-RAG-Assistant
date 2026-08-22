"""Fail-fast environment and mounted-file secret loading."""

from __future__ import annotations

import os
import re
import stat
from collections.abc import Mapping
from pathlib import Path

_SECRET_NAME = re.compile(r"[A-Z][A-Z0-9_]*\Z")


def load_secret(
    name: str,
    *,
    environ: Mapping[str, str] | None = None,
    max_bytes: int = 65_536,
) -> str | None:
    """Load one secret from ``NAME`` or an absolute path in ``NAME_FILE``.

    Args:
        name: Uppercase environment variable name for the secret.
        environ: Injectable environment mapping; process environment by default.
        max_bytes: Maximum mounted-file size accepted before decoding.

    Returns:
        The non-blank secret, or ``None`` when neither source is configured.

    Raises:
        ValueError: If sources are ambiguous or a value is malformed.
        OSError: If the configured secret file is unsafe or unreadable.
    """
    if not _SECRET_NAME.fullmatch(name):
        raise ValueError("Secret names must use uppercase environment syntax.")
    if max_bytes <= 0:
        raise ValueError("Secret file size limit must be greater than zero.")
    source = os.environ if environ is None else environ
    direct = source.get(name, "")
    file_reference = source.get(f"{name}_FILE", "")
    if direct.strip() and file_reference.strip():
        raise ValueError(f"Configure only one of {name} or {name}_FILE.")
    if direct:
        return _validate_secret_value(direct, name=name)
    if not file_reference.strip():
        return None
    if file_reference != file_reference.strip():
        raise ValueError(f"{name}_FILE must not contain surrounding whitespace.")
    path = Path(file_reference)
    if not path.is_absolute():
        raise ValueError(f"{name}_FILE must reference an absolute path.")
    if path.is_symlink():
        raise OSError(f"{name}_FILE must not reference a symbolic link.")
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
    try:
        descriptor = os.open(path, flags)
    except OSError as exc:
        raise OSError(f"{name}_FILE is unavailable.") from exc
    try:
        metadata = os.fstat(descriptor)
        if not stat.S_ISREG(metadata.st_mode):
            raise OSError(f"{name}_FILE must reference a regular file.")
        if metadata.st_size > max_bytes:
            raise OSError(f"{name}_FILE exceeds the configured size limit.")
        with os.fdopen(descriptor, "rb") as handle:
            descriptor = -1
            raw = handle.read(max_bytes + 1)
    except OSError as exc:
        raise OSError(f"{name}_FILE is unreadable.") from exc
    finally:
        if descriptor >= 0:
            os.close(descriptor)
    if len(raw) > max_bytes:
        raise OSError(f"{name}_FILE exceeds the configured size limit.")
    try:
        value = raw.decode("utf-8").rstrip("\r\n")
    except UnicodeDecodeError as exc:
        raise ValueError(f"{name}_FILE must contain UTF-8 text.") from exc
    return _validate_secret_value(value, name=name)


def _validate_secret_value(value: str, *, name: str) -> str:
    """Return a bounded printable secret without exposing its content."""
    if not value or value != value.strip():
        raise ValueError(f"{name} must be non-blank without surrounding whitespace.")
    if len(value.encode("utf-8")) > 65_536:
        raise ValueError(f"{name} exceeds the configured size limit.")
    if any(ord(character) < 32 or ord(character) == 127 for character in value):
        raise ValueError(f"{name} must not contain control characters.")
    return value
