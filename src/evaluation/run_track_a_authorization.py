"""Publish or verify the Track A M5 Decision Record v2."""

from __future__ import annotations

import argparse
import sys
from collections.abc import Sequence
from pathlib import Path

from src.evaluation.track_a_authorization import (
    load_decision_record_v2,
    publish_decision_record_v2,
)
from src.evaluation.track_a_r3 import (
    PROJECT_ROOT,
    R3ValidationError,
    load_json,
)


def _parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    action = parser.add_mutually_exclusive_group(required=True)
    action.add_argument(
        "--authorize",
        type=Path,
        help="Owner-approved aggregate authorization JSON under .cache.",
    )
    action.add_argument(
        "--verify-published",
        action="store_true",
        help="Rebuild R4 and verify the published Decision Record.",
    )
    return parser.parse_args(argv)


def _private_authorization_path(path: Path) -> Path:
    candidate = path.resolve()
    cache_root = (PROJECT_ROOT / ".cache").resolve()
    if cache_root != candidate.parent and cache_root not in candidate.parents:
        raise R3ValidationError(
            "M5 authorization input must stay under owner-only .cache."
        )
    if not candidate.is_file() or candidate.is_symlink():
        raise R3ValidationError(
            "M5 authorization input must be a regular, non-symlink file."
        )
    return candidate


def main(argv: Sequence[str] | None = None) -> int:
    args = _parse_args(argv)
    try:
        if args.verify_published:
            record = load_decision_record_v2()
            print(
                "Verified Decision Record v2; merge authorization is "
                f"{record['r4_closure_authorization']}."
            )
            return 0
        path = _private_authorization_path(args.authorize)
        authorization = load_json(path, max_bytes=1_000_000)
        record = publish_decision_record_v2(authorization)
        print(
            "Published Decision Record v2 with recommendation "
            f"{record['recommendation']}."
        )
        return 0
    except (
        FileExistsError,
        FileNotFoundError,
        R3ValidationError,
        ValueError,
    ) as exc:
        print(f"M5 authorization failed: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
