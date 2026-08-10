"""Verify preconditions or the completed versioned Track A R3 bundle."""

from __future__ import annotations

import argparse
import sys
from collections.abc import Sequence

from src.evaluation.track_a_r3 import (
    R3ValidationError,
    resolve_r3_spec,
    validate_r3_evidence_bundle,
    verify_r3_official_preconditions,
)


def _parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    action = parser.add_mutually_exclusive_group(required=True)
    action.add_argument(
        "--preflight",
        action="store_true",
        help="Verify clean source, historical evidence, profile, and output paths.",
    )
    action.add_argument(
        "--verify-bundle",
        action="store_true",
        help="Verify schemas, identities, gates, hashes, and review bundle.",
    )
    parser.add_argument(
        "--evidence-version",
        choices=("v2", "v3", "v4", "v5"),
        default="v5",
    )
    return parser.parse_args(argv)


def main(argv: Sequence[str] | None = None) -> int:
    args = _parse_args(argv)
    spec = resolve_r3_spec(args.evidence_version)
    try:
        if args.preflight:
            result = verify_r3_official_preconditions(spec)
            print(
                f"R3 {result['evidence_version']} preflight passed for "
                f"{result['profile_id']}."
            )
            return 0
        result = validate_r3_evidence_bundle(spec)
        print(
            f"R3 {result['evidence_version']} bundle passed all automated "
            f"gates; Human review remains {result['human_review_status']}."
        )
        return 0
    except (FileNotFoundError, R3ValidationError) as exc:
        print(f"R3 suite verification failed: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
