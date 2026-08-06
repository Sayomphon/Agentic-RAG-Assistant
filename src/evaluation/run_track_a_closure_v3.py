"""Build the versioned Track A R4 v3 closure assessment."""

from __future__ import annotations

import argparse
import sys
from collections.abc import Sequence

from src.evaluation.track_a_closure_v3 import (
    build_track_a_r4_v3_assessment,
    write_track_a_r4_v3,
)
from src.evaluation.track_a_r3 import R3ValidationError


def _parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--write-r4-report",
        action="store_true",
        required=True,
        help="Validate every input and publish R4 v3 JSON/Markdown evidence.",
    )
    return parser.parse_args(argv)


def main(argv: Sequence[str] | None = None) -> int:
    _parse_args(argv)
    try:
        assessment = build_track_a_r4_v3_assessment()
        write_track_a_r4_v3(assessment)
    except (
        FileExistsError,
        FileNotFoundError,
        R3ValidationError,
        ValueError,
    ) as exc:
        print(f"R4 v3 failed: {exc}", file=sys.stderr)
        return 1
    print(
        "Written Track A R4 v3 assessment with status "
        f"{assessment['status']}."
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
