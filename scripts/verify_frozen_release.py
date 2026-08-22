"""Verify that the immutable Track A release subtree has not drifted."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

FROZEN_RELEASE_PATH = "artifacts/releases/track-a-v1.0.0"
FROZEN_RELEASE_TREE = "a5f7426f0dca4fde8e7ed734c9eaa04c5aacc800"


def main() -> int:
    """Compare the current release subtree object with its approved identity."""
    try:
        result = subprocess.run(
            ["git", "rev-parse", f"HEAD:{FROZEN_RELEASE_PATH}"],
            cwd=Path.cwd(),
            check=True,
            capture_output=True,
            text=True,
        )
    except subprocess.SubprocessError:
        print("Frozen release integrity check could not run.", file=sys.stderr)
        return 2
    if result.stdout.strip() != FROZEN_RELEASE_TREE:
        print("Frozen Track A release subtree has drifted.", file=sys.stderr)
        return 1
    print("Frozen Track A release subtree verified.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
