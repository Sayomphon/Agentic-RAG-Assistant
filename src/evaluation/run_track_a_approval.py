"""Publish or verify the versioned Track A M3 approval package.

Candidate approval JSON must be prepared under the owner-only ``.cache``
directory. The command validates it before creating aggregate-only documents
under ``docs`` and never overwrites an existing approval artifact.
"""

from __future__ import annotations

import argparse
import sys
from collections.abc import Sequence
from pathlib import Path

from src.evaluation.track_a_approval import (
    TRACK_A_APPROVAL_V1_SPEC,
    load_approval_artifact,
    publish_human_approval,
    publish_product_approval,
    publish_risk_acceptance,
    validate_human_approval,
    validate_product_approval,
    validate_risk_acceptance,
)
from src.evaluation.track_a_r3 import PROJECT_ROOT, R3ValidationError


def _parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    action = parser.add_mutually_exclusive_group(required=True)
    action.add_argument("--publish-human", type=Path)
    action.add_argument("--publish-product", type=Path)
    action.add_argument("--publish-risk", type=Path)
    action.add_argument("--verify-published", action="store_true")
    return parser.parse_args(argv)


def _private_candidate_path(path: Path) -> Path:
    candidate = path.resolve()
    cache_root = (PROJECT_ROOT / ".cache").resolve()
    if cache_root != candidate.parent and cache_root not in candidate.parents:
        raise R3ValidationError(
            "Approval candidates must stay under the owner-only .cache directory."
        )
    if not candidate.is_file() or candidate.is_symlink():
        raise R3ValidationError(
            "Approval candidate must be a regular, non-symlink file."
        )
    return candidate


def _verify_published() -> str:
    spec = TRACK_A_APPROVAL_V1_SPEC
    human = load_approval_artifact(spec.human_json_path, "Human approval")
    validate_human_approval(human)
    product = load_approval_artifact(spec.product_json_path, "Product approval")
    validate_product_approval(product)
    risk_id = product["risk_acceptance_id"]
    if risk_id == "none":
        if spec.risk_json_path.exists() or spec.risk_markdown_path.exists():
            raise R3ValidationError(
                "Risk artifacts exist but Product approval references none."
            )
        return "Verified Human and Product approval; accepted risk: none."
    risk = load_approval_artifact(spec.risk_json_path, "Risk acceptance")
    validate_risk_acceptance(risk)
    if risk["risk_id"] != risk_id:
        raise R3ValidationError(
            "Product approval and Risk acceptance IDs differ."
        )
    return f"Verified Human, Product, and Risk approval {risk_id}."


def main(argv: Sequence[str] | None = None) -> int:
    args = _parse_args(argv)
    try:
        if args.verify_published:
            print(_verify_published())
            return 0
        if args.publish_human:
            path = _private_candidate_path(args.publish_human)
            artifact = load_approval_artifact(path, "Human approval candidate")
            publish_human_approval(artifact)
            print("Published Track A Human/Domain approval V1.")
            return 0
        if args.publish_product:
            path = _private_candidate_path(args.publish_product)
            artifact = load_approval_artifact(path, "Product approval candidate")
            publish_product_approval(artifact)
            print("Published Track A Product/Business approval V1.")
            return 0
        path = _private_candidate_path(args.publish_risk)
        artifact = load_approval_artifact(path, "Risk acceptance candidate")
        publish_risk_acceptance(artifact)
        print("Published Track A Risk Acceptance V1.")
        return 0
    except (FileExistsError, FileNotFoundError, R3ValidationError) as exc:
        print(f"M3 approval failed: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
