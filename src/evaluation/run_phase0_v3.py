"""Create and verify the approved-source Enterprise Phase 0 v3 checkpoint."""

from __future__ import annotations

from collections.abc import Sequence

from src.evaluation.phase0 import PHASE0_V3_SPEC
from src.evaluation.run_phase0 import main as run_phase0


def main(argv: Sequence[str] | None = None) -> int:
    """Run Phase 0 with immutable v3 identities and output paths."""
    return run_phase0(argv, spec=PHASE0_V3_SPEC)


if __name__ == "__main__":
    raise SystemExit(main())
