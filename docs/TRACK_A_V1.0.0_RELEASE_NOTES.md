# Track A v1.0.0 Release Notes

- Release candidate: `track-a-v1.0.0`
- Status: approved; tag is created only after M7 merge and M8 post-merge verification
- Closure approval: 2026-08-06
- Approved profile: `track_a_balanced_v2`
- Approved source commit: `c04d1f5a7d07dc108e572658742b7ea8ee44a4db`
- Accepted risks: none

## What changed

- Promoted the Candidate 10 Hybrid profile with `TOP_K=6`, 128-token Primary
  reranking, bounded answer repair, and deterministic claim validation.
- Preserved the Primary-to-Secondary resiliency path while failing closed for
  unsafe Secondary use, exhausted repair, or both-reranker failure.
- Added versioned R3 v5, Human/Product approval, R4 closure v3, Decision Record
  v2, and Enterprise Phase 0 v3 evidence without overwriting historical v1/v2
  or failed v3/v4 artifacts.

## Quality, safety, and performance

The approved R3 v5 artifacts report:

| Gate | Approved result |
|---|---:|
| A5 Recall@6 / MRR | 90.0% / 0.900 |
| A5 not-found discipline / Thai recall | 80.0% / 70.0% |
| Citation validity / coverage | 100.0% / 100.0% |
| Faithfulness / relevance | 100.0% / 5.00 of 5 |
| Unsupported high-risk claims | 0 |
| Warm retrieval p95 / target | 2,726.5 ms / at most 3,000 ms |
| Primary reranker p95 / target | 849.1 ms / at most 2,000 ms |
| Maximum peak RSS / target | 2,215.6 MiB / at most 6,144 MiB |

All 12 performance and failure scenarios passed. Enterprise Phase 0 v3 also
passed 242 unit tests, 15 keyword regression cases, and 9 Retriever contract
tests, with zero query, Primary, Secondary, fail-closed, or fusion-fallback
events in the healthy baseline.

## Configuration and upgrade

This release does not change the checked-in `.env.example`, which remains on
the historical v1 profile for backward compatibility. Activate the approved
profile explicitly in the controlled enterprise pilot environment:

```bash
export RETRIEVAL_PROFILE=track_a_balanced_v2
export SEARCH_MODE=hybrid
```

The complete reviewed values are in
[`track_a_balanced_v2.json`](../src/evaluation/configs/track_a_balanced_v2.json).
Prefetch and validate both pinned local rerankers before serving Hybrid traffic:

```bash
venv/bin/python -m src.retrievers.reranker
```

## Data boundary

Published evidence contains no raw query, answer, snippet, prompt, document
body, credential, or raw provider error. Semantic/Hybrid evaluation transfers
only evaluation queries after explicit approval. Answer evaluation and
knowledge-snippet transfer require separate explicit flags. The private Human
Review bundle remains owner-readable (`0600`) and Git-ignored under `.cache`.

## Known limitations

- Approval covers the frozen 40-case dataset and 54-section corpus, not other
  knowledge sources or use cases.
- Candidate 30 is stress-only and exceeds the production warm-latency target;
  Candidate 10 is the approved production profile.
- The Secondary reranker is a resiliency path with lower multi-section quality
  and is not quality-equivalent to the Primary.
- Insufficient evidence or an unverifiable repaired claim must fail closed.

## Verification

Run offline gates without regenerating or overwriting official evidence:

```bash
SEARCH_MODE=keyword venv/bin/python -m unittest discover -s tests -v
SEARCH_MODE=keyword venv/bin/python -m src.evaluation.regression
SEARCH_MODE=keyword venv/bin/python -m unittest tests.test_retriever_contract -v
venv/bin/python -m compileall -q src tests
git diff --check
```

Strict Phase 0 v3 verification requires the exact approved runtime profile;
the command is documented in the README. M5 verification additionally
requires `HEAD` at the Decision Record's approved source commit, the published
evidence snapshot, and the owner-only private review bundle. This prevents a
later documentation or release commit from being mistaken for evaluated
source.

## Rollback

Do not rewrite `main` or force-push. If post-merge verification fails, do not
create the tag and revert the merge through a reviewed Pull Request. After the
approved tag exists, use it as the recovery anchor:

```bash
git switch -c fix/track-a-closure-recovery track-a-v1.0.0
```

Rollback is triggered by any unsupported high-risk claim or restricted-data
leak, a hard quality gate falling below R3 v5, warm retrieval p95 above 3,000
ms, Primary reranker p95 above 2,000 ms, peak RSS above 6,144 MiB, an unhandled
failure path, bypassed fail-closed behavior, or any approved identity/hash
mismatch.

## Evidence and approvals

| Artifact | SHA-256 |
|---|---|
| [`track_a_closure_assessment_v3.json`](../artifacts/releases/track-a-v1.0.0/track_a_closure_assessment_v3.json) | `5ed97253ab8670a33212f97800b92e5f1bd012eb935c957f2f650466643410af` |
| [`track_a_closure_report_v3.md`](../artifacts/releases/track-a-v1.0.0/track_a_closure_report_v3.md) | `fc3fc8fdc915ce3dd96b90b7d930bd14552845b931d110163801e5ede5775a1a` |
| [`TRACK_A_DECISION_RECORD_V2.json`](TRACK_A_DECISION_RECORD_V2.json) | `bb4c85c25488915e038c2c35b509f469e4330891bc9a9527765c48ebe2c4946b` |
| [`enterprise_phase0_v3.manifest.json`](../src/evaluation/datasets/enterprise_phase0_v3.manifest.json) | `0c77cfe88e21f973feca4a32b65344b7574ec8796d9fbe939af3e114fab39fbd` |
| [`phase0_v3_baseline_results.json`](../artifacts/releases/track-a-v1.0.0/phase0_v3_baseline_results.json) | `6f0379d888d947c3226f6bbce31366c795624f737800084b96c24770cc5d4130` |
| [`track_a_ablation_results_v5.json`](../artifacts/releases/track-a-v1.0.0/track_a_ablation_results_v5.json) | `a76c0651182d86929cf2608c276c646c2b781d37b6671d4667c591fc8de2f8b3` |
| [`track_a_answer_results_v5.json`](../artifacts/releases/track-a-v1.0.0/track_a_answer_results_v5.json) | `99c8d7a557eae993ebdb1522cf4c1524dafc155a87c67a441288c30bc877f875` |
| [`track_a_performance_results_v5.json`](../artifacts/releases/track-a-v1.0.0/track_a_performance_results_v5.json) | `eeb9ae86035ab026e64fcc644c772d569ecfe2b8ebae045bedbf04ebe8405fe8` |
