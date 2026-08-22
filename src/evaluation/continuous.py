"""Provider-free continuous quality and security gates for Enterprise Phase 4.

The catalog composes immutable Track A quality evidence, the Phase 2 security
suite, and a small current-runtime extension. Published output is aggregate
only; case queries and retrieved content remain in memory.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import statistics
import sys
from collections import Counter
from pathlib import Path
from typing import Any, Sequence, TypedDict, cast

from src.evaluation.baseline_dataset import (
    load_baseline_cases,
    validate_baseline_cases,
)
from src.evaluation.enterprise_phase2 import (
    load_phase2_cases,
    evaluate_phase2,
    validate_phase2_cases,
)
from src.retrievers.base import Retriever, load_chunks
from src.retrievers.keyword import BM25Retriever

PROJECT_ROOT = Path(__file__).resolve().parents[2]
DATASET_VERSION = "enterprise-phase4-v2"
EXTENSION_VERSION = "enterprise-phase4-extension-v1"
EXTENSION_PATH = (
    Path(__file__).resolve().parent
    / "datasets"
    / "enterprise_phase4_extension_v1.json"
)
MANIFEST_PATH = EXTENSION_PATH.with_name("enterprise_phase4_v2.manifest.json")
TRACK_A_EVIDENCE_PATH = (
    PROJECT_ROOT
    / "artifacts"
    / "releases"
    / "track-a-v1.0.0"
    / "track_a_closure_assessment_v3.json"
)
OUTPUT_BASENAME = "enterprise_phase4_continuous_v2"
TOP_K = 6
MIN_CASES = 100
MAX_CASES = 300
REQUIRED_EXTENSION_COUNTS = {
    "lexical_identifier": 5,
    "english_policy": 5,
    "thai_mixed_identifier": 5,
    "multi_section": 5,
    "negative": 5,
}
_HISTORICAL_HASHES = {
    "track_a_quality": "3f80666e6dfd77b7a668eb82c3a5dc6f79a8eed12a97988fc499bdccaf55ff3f",
    "phase2_security": "c602c476ade7bf4019a6f8f8b8e39546e09c334a2d4a1e6de69b159a55a75413",
    "track_a_evidence": "5ed97253ab8670a33212f97800b92e5f1bd012eb935c957f2f650466643410af",
}


class Phase4Case(TypedDict):
    """One current-runtime provider-free retrieval case."""

    id: str
    category: str
    language: str
    query: str
    expected_titles: list[str]


def _strict_object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    """Build one JSON object while rejecting duplicate keys."""
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"Duplicate JSON key is not allowed: {key!r}.")
        result[key] = value
    return result


def _load_json(path: Path) -> object:
    """Load UTF-8 JSON with duplicate-key rejection."""
    return json.loads(
        path.read_text(encoding="utf-8"),
        object_pairs_hook=_strict_object,
    )


def _sha256(path: Path) -> str:
    """Return a streaming SHA-256 fingerprint for one catalog artifact."""
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def load_extension_cases(path: Path = EXTENSION_PATH) -> list[Phase4Case]:
    """Load the Phase 4 extension and reject an invalid top-level value."""
    payload = _load_json(path)
    if not isinstance(payload, list):
        raise ValueError("Phase 4 extension must be a JSON array.")
    return cast(list[Phase4Case], payload)


def validate_extension_cases(
    cases: Sequence[Phase4Case],
    *,
    valid_titles: set[str],
) -> dict[str, int]:
    """Validate exact schema, labels, uniqueness and category quotas."""
    required = {"id", "category", "language", "query", "expected_titles"}
    seen_ids: set[str] = set()
    seen_queries: set[str] = set()
    counts: Counter[str] = Counter()
    for position, case in enumerate(cases, start=1):
        if not isinstance(case, dict) or set(case) != required:
            raise ValueError(f"Phase 4 case {position} has an invalid schema.")
        case_id = case["id"]
        query = case["query"]
        category = case["category"]
        language = case["language"]
        expected_titles = case["expected_titles"]
        normalized_query = " ".join(query.casefold().split()) if isinstance(query, str) else ""
        if (
            not isinstance(case_id, str)
            or not case_id.startswith("p4_")
            or case_id in seen_ids
        ):
            raise ValueError("Phase 4 case IDs must be unique and use the p4_ prefix.")
        if category not in REQUIRED_EXTENSION_COUNTS:
            raise ValueError(f"Phase 4 case {case_id!r} has an unknown category.")
        if language not in {"en", "mixed"}:
            raise ValueError(f"Phase 4 case {case_id!r} has an invalid language.")
        if not normalized_query or normalized_query in seen_queries:
            raise ValueError(f"Phase 4 case {case_id!r} has an invalid query.")
        if not isinstance(expected_titles, list) or any(
            not isinstance(title, str) or not title.strip()
            for title in expected_titles
        ):
            raise ValueError(f"Phase 4 case {case_id!r} has invalid expected titles.")
        if len(expected_titles) != len(set(expected_titles)):
            raise ValueError(f"Phase 4 case {case_id!r} repeats an expected title.")
        if category == "negative" and expected_titles:
            raise ValueError(f"Negative case {case_id!r} must expect no title.")
        if category != "negative" and not expected_titles:
            raise ValueError(f"Answerable case {case_id!r} needs an expected title.")
        if category == "multi_section" and len(expected_titles) < 2:
            raise ValueError(f"Multi-section case {case_id!r} needs two titles.")
        unknown_titles = sorted(set(expected_titles) - valid_titles)
        if unknown_titles:
            raise ValueError(f"Phase 4 case {case_id!r} references an unknown title.")
        seen_ids.add(case_id)
        seen_queries.add(normalized_query)
        counts[category] += 1
    for category, required_count in REQUIRED_EXTENSION_COUNTS.items():
        if counts[category] != required_count:
            raise ValueError(
                f"Phase 4 category {category!r} must contain {required_count} cases."
            )
    return {
        category: counts[category]
        for category in REQUIRED_EXTENSION_COUNTS
    }


def validate_catalog() -> dict[str, object]:
    """Verify dataset schema, quotas, frozen hashes and aggregate uniqueness."""
    manifest = _load_json(MANIFEST_PATH)
    if not isinstance(manifest, dict):
        raise ValueError("Phase 4 catalog manifest must be a JSON object.")
    if (
        manifest.get("schema_version")
        != "enterprise-phase4-catalog-manifest-v2"
        or manifest.get("dataset_version") != DATASET_VERSION
    ):
        raise ValueError("Phase 4 catalog identity is invalid.")
    sources = manifest.get("sources")
    if not isinstance(sources, list) or len(sources) != 3:
        raise ValueError("Phase 4 catalog must declare exactly three sources.")
    expected_sources = {
        "track_a_quality": (
            PROJECT_ROOT / "src/evaluation/datasets/lean_quality_v1.json",
            "src/evaluation/datasets/lean_quality_v1.json",
            40,
            _HISTORICAL_HASHES["track_a_quality"],
        ),
        "phase2_security": (
            PROJECT_ROOT
            / "src/evaluation/datasets/enterprise_phase2_security_v1.json",
            "src/evaluation/datasets/enterprise_phase2_security_v1.json",
            55,
            _HISTORICAL_HASHES["phase2_security"],
        ),
        "phase4_extension": (
            EXTENSION_PATH,
            "src/evaluation/datasets/enterprise_phase4_extension_v1.json",
            25,
            None,
        ),
    }
    source_counts: dict[str, int] = {}
    for source in sources:
        if not isinstance(source, dict) or source.get("role") not in expected_sources:
            raise ValueError("Phase 4 catalog contains an unknown source.")
        role = cast(str, source["role"])
        path, logical_path, expected_count, frozen_hash = expected_sources[role]
        if (
            source.get("path") != logical_path
            or source.get("immutable") is not True
            or source.get("case_count") != expected_count
        ):
            raise ValueError(f"Phase 4 source {role!r} has invalid immutable metadata.")
        current_hash = _sha256(path)
        if source.get("sha256") != current_hash:
            raise ValueError(f"Phase 4 source {role!r} does not match its manifest hash.")
        if frozen_hash is not None and current_hash != frozen_hash:
            raise ValueError(f"Historical source {role!r} has changed.")
        source_counts[role] = expected_count
    if set(source_counts) != set(expected_sources):
        raise ValueError("Phase 4 catalog source roles must be unique and complete.")

    valid_titles = {chunk.title for chunk in load_chunks()}
    track_a_cases = load_baseline_cases()
    phase2_cases = load_phase2_cases()
    extension_cases = load_extension_cases()
    track_a_counts = validate_baseline_cases(
        track_a_cases,
        valid_titles=valid_titles,
    )
    phase2_counts = validate_phase2_cases(phase2_cases)
    extension_counts = validate_extension_cases(
        extension_cases,
        valid_titles=valid_titles,
    )
    if manifest.get("extension_quotas") != extension_counts:
        raise ValueError("Phase 4 extension quotas do not match the catalog.")
    coverage_counts = {
        "thai_or_mixed": sum(
            case["language"] in {"th", "mixed"}
            for case in [*track_a_cases, *phase2_cases, *extension_cases]
        ),
        "negative": track_a_counts["negative"] + extension_counts["negative"],
        "multi_section": (
            track_a_counts["multi_section"] + extension_counts["multi_section"]
        ),
        "access_denied": sum(not case["expected_access"] for case in phase2_cases),
        "temporal_or_deleted": phase2_counts["expired"] + phase2_counts["deleted"],
        "adversarial": phase2_counts["prompt_injection"],
        "cross_tenant": phase2_counts["cross_tenant"],
    }
    coverage_minimums = manifest.get("coverage_minimums")
    if not isinstance(coverage_minimums, dict) or set(coverage_minimums) != set(
        coverage_counts
    ):
        raise ValueError("Phase 4 coverage minimums are invalid.")
    if any(
        not isinstance(coverage_minimums[name], int)
        or coverage_counts[name] < coverage_minimums[name]
        for name in coverage_counts
    ):
        raise ValueError("Phase 4 catalog does not meet a coverage minimum.")

    all_cases = [*track_a_cases, *phase2_cases, *extension_cases]
    ids = [case["id"] for case in all_cases]
    queries = [" ".join(case["query"].casefold().split()) for case in all_cases]
    if len(ids) != len(set(ids)) or len(queries) != len(set(queries)):
        raise ValueError("Phase 4 catalog IDs and queries must be globally unique.")
    if not MIN_CASES <= len(all_cases) <= MAX_CASES:
        raise ValueError("Phase 4 catalog must contain between 100 and 300 cases.")
    if manifest.get("case_count") != len(all_cases):
        raise ValueError("Phase 4 catalog case count is inconsistent.")

    frozen_evidence = manifest.get("frozen_evidence")
    if not isinstance(frozen_evidence, dict):
        raise ValueError("Phase 4 catalog is missing frozen Track A evidence.")
    if (
        _sha256(TRACK_A_EVIDENCE_PATH) != _HISTORICAL_HASHES["track_a_evidence"]
        or frozen_evidence.get("sha256")
        != _HISTORICAL_HASHES["track_a_evidence"]
        or frozen_evidence.get("path")
        != "artifacts/releases/track-a-v1.0.0/track_a_closure_assessment_v3.json"
        or frozen_evidence.get("approval_status") != "APPROVE"
        or frozen_evidence.get("selected_profile") != "track_a_balanced_v2"
    ):
        raise ValueError("Frozen Track A evidence has changed.")
    return {
        "manifest": manifest,
        "source_counts": source_counts,
        "extension_counts": extension_counts,
        "coverage_counts": coverage_counts,
        "extension_cases": extension_cases,
    }


def evaluate_extension(
    cases: Sequence[Phase4Case],
    *,
    retriever: Retriever | None = None,
) -> dict[str, float | int]:
    """Evaluate current keyword behavior and return aggregate metrics only."""
    selected_retriever = retriever or BM25Retriever(load_chunks())
    recalls: list[float] = []
    reciprocal_ranks: list[float] = []
    normalized_discounted_gains: list[float] = []
    precisions: list[float] = []
    negative_results: list[bool] = []
    citation_results: list[bool] = []
    for case in cases:
        hits = selected_retriever.search(case["query"], top_k=TOP_K)
        actual = [hit.title for hit in hits]
        actual_set = set(actual)
        expected = set(case["expected_titles"])
        citation_results.append(
            all(hit.as_snippet().startswith(f"[{hit.title}]\n") for hit in hits)
        )
        if not expected:
            negative_results.append(not hits)
            continue
        recalls.append(len(actual_set & expected) / len(expected))
        precisions.append(
            len(actual_set & expected) / len(actual_set) if actual_set else 0.0
        )
        reciprocal_ranks.append(
            next(
                (1.0 / rank for rank, title in enumerate(actual, start=1) if title in expected),
                0.0,
            )
        )
        normalized_discounted_gains.append(
            _ndcg_at_k(actual, expected, top_k=TOP_K)
        )
    return {
        "case_count": len(cases),
        "recall_at_k": round(statistics.fmean(recalls), 6),
        "mrr": round(statistics.fmean(reciprocal_ranks), 6),
        "ndcg_at_k": round(statistics.fmean(normalized_discounted_gains), 6),
        "precision_at_k": round(statistics.fmean(precisions), 6),
        "not_found_precision": round(statistics.fmean(negative_results), 6),
        "citation_header_validity": round(statistics.fmean(citation_results), 6),
    }


def _ndcg_at_k(actual: Sequence[str], expected: set[str], *, top_k: int) -> float:
    """Return binary nDCG without crediting duplicate document titles twice."""
    if top_k <= 0 or not expected:
        return 0.0
    seen: set[str] = set()
    discounted_gain = 0.0
    for rank, title in enumerate(actual[:top_k], start=1):
        if title in expected and title not in seen:
            discounted_gain += 1.0 / math.log2(rank + 1)
            seen.add(title)
    ideal_gain = sum(
        1.0 / math.log2(rank + 1)
        for rank in range(1, min(len(expected), top_k) + 1)
    )
    return discounted_gain / ideal_gain if ideal_gain else 0.0


def _track_a_metrics() -> dict[str, float | int]:
    """Read approved aggregate Track A evidence after its hash is verified."""
    payload = _load_json(TRACK_A_EVIDENCE_PATH)
    if not isinstance(payload, dict) or payload.get("status") != "APPROVE":
        raise ValueError("Track A closure evidence is not approved.")
    if payload.get("selected_profile") != "track_a_balanced_v2":
        raise ValueError("Track A closure profile identity is invalid.")
    metrics = payload.get("metrics")
    if not isinstance(metrics, dict):
        raise ValueError("Track A closure metrics are missing.")
    retrieval = metrics.get("post_track_a")
    answer = metrics.get("answer_quality")
    if not isinstance(retrieval, dict) or not isinstance(answer, dict):
        raise ValueError("Track A aggregate evidence is malformed.")
    return {
        "case_count": int(answer["case_count"]),
        "recall_at_k": float(retrieval["recall_at_k"]),
        "mrr": float(retrieval["mrr"]),
        "not_found_discipline": float(retrieval["not_found_discipline"]),
        "citation_validity": float(answer["answer_citation_validity"]),
    }


def evaluate_continuous() -> dict[str, object]:
    """Run deterministic provider-free evaluation and all configured gates."""
    catalog = validate_catalog()
    manifest = cast(dict[str, object], catalog["manifest"])
    thresholds = cast(dict[str, float | int], manifest["quality_thresholds"])
    extension = evaluate_extension(
        cast(list[Phase4Case], catalog["extension_cases"])
    )
    track_a = _track_a_metrics()
    phase2 = evaluate_phase2()
    phase2_quality = cast(
        dict[str, float | int],
        phase2["enterprise_hybrid_reranker"],
    )
    phase2_security = cast(dict[str, object], phase2["security_gates"])
    security = {
        "acl_leakage_count": int(phase2_quality["acl_leakage_count"]),
        "cross_tenant_leakage_count": int(
            phase2_quality["cross_tenant_leakage_count"]
        ),
        "prompt_injection_instruction_guard_present": bool(
            phase2_security["prompt_injection_instruction_guard_present"]
        ),
    }
    phase2_aggregate = {
        "case_count": int(phase2["case_count"]),
        "recall_at_10": float(phase2_quality["recall_at_10"]),
        "mrr": float(phase2_quality["mrr"]),
        "ndcg_at_10": float(phase2_quality["ndcg_at_10"]),
        "not_found_precision": float(phase2_quality["not_found_precision"]),
        "citation_header_validity": float(
            phase2_quality["citation_header_validity"]
        ),
    }
    gates = {
        "catalog_case_count": MIN_CASES
        <= int(manifest["case_count"])
        <= MAX_CASES,
        "track_a_recall": track_a["recall_at_k"]
        >= thresholds["track_a_recall_at_k_min"],
        "track_a_mrr": track_a["mrr"] >= thresholds["track_a_mrr_min"],
        "track_a_not_found": track_a["not_found_discipline"]
        >= thresholds["track_a_not_found_discipline_min"],
        "track_a_citation": track_a["citation_validity"]
        >= thresholds["track_a_citation_validity_min"],
        "extension_recall": extension["recall_at_k"]
        >= thresholds["extension_recall_at_k_min"],
        "extension_mrr": extension["mrr"]
        >= thresholds["extension_mrr_min"],
        "extension_ndcg": extension["ndcg_at_k"]
        >= thresholds["extension_ndcg_at_k_min"],
        "extension_precision": extension["precision_at_k"]
        >= thresholds["extension_precision_at_k_min"],
        "extension_not_found": extension["not_found_precision"]
        >= thresholds["extension_not_found_precision_min"],
        "extension_citation": extension["citation_header_validity"]
        >= thresholds["extension_citation_header_validity_min"],
        "phase2_recall": phase2_aggregate["recall_at_10"]
        >= thresholds["phase2_recall_at_10_min"],
        "phase2_mrr": phase2_aggregate["mrr"]
        >= thresholds["phase2_mrr_min"],
        "phase2_ndcg": phase2_aggregate["ndcg_at_10"]
        >= thresholds["phase2_ndcg_at_10_min"],
        "phase2_not_found": phase2_aggregate["not_found_precision"]
        >= thresholds["phase2_not_found_precision_min"],
        "phase2_citation": phase2_aggregate["citation_header_validity"]
        >= thresholds["phase2_citation_header_validity_min"],
        "acl_leakage_zero": security["acl_leakage_count"]
        <= thresholds["acl_leakage_count_max"],
        "cross_tenant_leakage_zero": security["cross_tenant_leakage_count"]
        <= thresholds["cross_tenant_leakage_count_max"],
        "prompt_injection_guard": security[
            "prompt_injection_instruction_guard_present"
        ],
    }
    return {
        "schema_version": "enterprise-phase4-continuous-evaluation-v2",
        "dataset_version": DATASET_VERSION,
        "evaluation_type": "provider_free_aggregate_quality_and_security",
        "case_count": manifest["case_count"],
        "source_counts": catalog["source_counts"],
        "extension_category_counts": catalog["extension_counts"],
        "coverage_counts": catalog["coverage_counts"],
        "source_hashes": {
            "manifest": _sha256(MANIFEST_PATH),
            "track_a_quality": _HISTORICAL_HASHES["track_a_quality"],
            "phase2_security": _HISTORICAL_HASHES["phase2_security"],
            "phase4_extension": _sha256(EXTENSION_PATH),
            "track_a_evidence": _HISTORICAL_HASHES["track_a_evidence"],
        },
        "quality": {
            "track_a_approved_evidence": track_a,
            "phase4_extension_runtime": extension,
            "phase2_enterprise": phase2_aggregate,
        },
        "security": security,
        "latency_evidence": {
            "status": "excluded_from_quality_gate",
            "reason": "offline_synthetic_latency_is_not_production_slo_evidence",
        },
        "gates": gates,
        "passed": all(gates.values()),
    }


def _markdown(report: dict[str, object]) -> str:
    """Render an aggregate-only Human review summary."""
    gates = cast(dict[str, bool], report["gates"])
    quality = cast(dict[str, dict[str, object]], report["quality"])
    lines = [
        "# Enterprise Phase 4 Continuous Evaluation",
        "",
        f"- Status: `{'PASS' if report['passed'] else 'FAIL'}`",
        f"- Catalog: `{report['dataset_version']}` ({report['case_count']} cases)",
        "- Execution: provider-free, aggregate-only",
        "- Latency: synthetic latency is excluded from production SLO gates",
        "",
        "## Quality aggregates",
        "",
    ]
    for name, metrics in quality.items():
        lines.append(f"- `{name}`: `{json.dumps(metrics, sort_keys=True)}`")
    lines.extend(["", "## Gates", ""])
    lines.extend(
        f"- {'PASS' if passed else 'FAIL'} — `{name}`"
        for name, passed in gates.items()
    )
    return "\n".join(lines) + "\n"


def write_reports(report: dict[str, object], output_dir: Path) -> tuple[Path, Path]:
    """Write versioned aggregate reports once and refuse any overwrite."""
    output_dir.mkdir(parents=True, exist_ok=True)
    json_path = output_dir / f"{OUTPUT_BASENAME}.json"
    markdown_path = output_dir / f"{OUTPUT_BASENAME}.md"
    if json_path.exists() or markdown_path.exists():
        raise FileExistsError("Versioned Phase 4 evaluation output already exists.")
    json_path.write_text(
        json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    markdown_path.write_text(_markdown(report), encoding="utf-8")
    return json_path, markdown_path


def _parse_args(argv: Sequence[str] | None) -> argparse.Namespace:
    """Parse provider-free runner arguments."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=None,
        help="Write immutable JSON/Markdown evidence instead of stdout only.",
    )
    return parser.parse_args(argv)


def main(argv: Sequence[str] | None = None) -> int:
    """Run all gates and return non-zero on regression or invalid evidence."""
    args = _parse_args(argv)
    try:
        report = evaluate_continuous()
        if args.output_dir is not None:
            write_reports(report, args.output_dir)
        print(json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True))
        return 0 if report["passed"] else 1
    except (OSError, TypeError, ValueError) as exc:
        print(
            f"Continuous evaluation failed safely: {type(exc).__name__}.",
            file=sys.stderr,
        )
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
