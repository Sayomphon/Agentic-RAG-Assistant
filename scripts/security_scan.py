"""Scan tracked text files for high-confidence credential material."""

from __future__ import annotations

import argparse
import re
import subprocess
import sys
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from pathlib import Path

_MAX_FILE_BYTES = 2 * 1024 * 1024
_PATTERNS = (
    (
        "OPENAI_SECRET",
        re.compile(r"\bsk-(?:proj-)?[A-Za-z0-9_-]{20,}\b"),
    ),
    (
        "PRIVATE_KEY",
        re.compile(r"-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----"),
    ),
    (
        "AWS_ACCESS_KEY",
        re.compile(r"\b(?:AKIA|ASIA)[A-Z0-9]{16}\b"),
    ),
    (
        "GITHUB_TOKEN",
        re.compile(r"\bgh(?:p|o|u|s|r)_[A-Za-z0-9]{36,}\b"),
    ),
)


@dataclass(frozen=True)
class SecretFinding:
    """Content-free secret finding safe for CI output."""

    path: str
    code: str


def scan_text(text: str, *, path: str) -> tuple[SecretFinding, ...]:
    """Return finding codes without returning or printing matched values."""
    return tuple(
        SecretFinding(path=path, code=code)
        for code, pattern in _PATTERNS
        if pattern.search(text)
    )


def tracked_paths(root: Path) -> tuple[Path, ...]:
    """Return tracked plus non-ignored new paths for pre-commit review."""
    result = subprocess.run(
        ["git", "ls-files", "--cached", "--others", "--exclude-standard", "-z"],
        cwd=root,
        check=True,
        capture_output=True,
    )
    return tuple(
        root / item.decode("utf-8")
        for item in result.stdout.split(b"\x00")
        if item
    )


def scan_paths(paths: Iterable[Path], *, root: Path) -> tuple[SecretFinding, ...]:
    """Scan bounded UTF-8 tracked files while skipping binaries safely."""
    findings: list[SecretFinding] = []
    for path in paths:
        try:
            if not path.is_file() or path.stat().st_size > _MAX_FILE_BYTES:
                continue
            raw = path.read_bytes()
            if b"\x00" in raw:
                continue
            text = raw.decode("utf-8")
        except (OSError, UnicodeDecodeError):
            continue
        findings.extend(
            scan_text(text, path=path.relative_to(root).as_posix())
        )
    return tuple(findings)


def main(argv: Sequence[str] | None = None) -> int:
    """Scan the current tracked tree and emit content-free finding codes."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=Path.cwd())
    arguments = parser.parse_args(argv)
    root = arguments.root.resolve()
    try:
        findings = scan_paths(tracked_paths(root), root=root)
    except (OSError, subprocess.SubprocessError):
        print("Secret scan failed to inspect the tracked tree.", file=sys.stderr)
        return 2
    for finding in findings:
        print(f"{finding.code}: {finding.path}", file=sys.stderr)
    return 1 if findings else 0


if __name__ == "__main__":
    raise SystemExit(main())
