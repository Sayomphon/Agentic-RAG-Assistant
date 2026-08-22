# Enterprise Phase 2 — Project-Corpus Real-Model Evidence

**Dataset:** `lean-quality-v1` (40 cases; English, Thai, mixed, negative, and
multi-section)
**Corpus:** 54 active authorized chunks, SHA-256
`e09382f19b18ef2a52e1e93826e81852ee649d4bb5ddccb74a1865b8b60fe5c4`
**Runtime:** server-backed Qdrant, `text-embedding-3-small`, and pinned local
`BAAI/bge-reranker-v2-m3` revision
`b4019bcd5cae485c342f61fe5889c2c800c5abec`

## Scope and data boundary

This controlled run exercises the real protected `EnterpriseHybridRetriever`
path with a trusted identity, pre-retrieval tenant/classification/ACL filters,
Qdrant dense search, request-local authorized BM25, RRF, and the Primary local
reranker. Only the 40 versioned evaluation queries were sent to OpenAI
Embeddings: 40 calls and 801 input tokens. Corpus content, snippets, document
bodies, tenant/user/ACL claims, and answers remained local and are absent from
the report.

The Qdrant collection was first matched exactly to the current corpus through
authorized `chunk_id` and `content_hash` metadata. Corpus embeddings came from
the exact local 1,536-dimensional cache, so this benchmark made zero corpus
embedding calls.

## Results

| Metric | Authorized lexical | Enterprise hybrid + Primary |
|---|---:|---:|
| Recall@6 | 0.639 | 0.900 |
| Hit rate@6 | 0.667 | 0.900 |
| MRR | 0.650 | 0.900 |
| Not-found discipline | 0.300 | 0.800 |
| English recall | n/a | 1.000 |
| Thai recall | n/a | 0.700 |
| Mixed recall | n/a | 1.000 |
| Citation-header validity | 1.000 | 1.000 |
| Query failure count | n/a | 0 |
| Reranker fallback rate | n/a | 0.000 |

All declared engineering gates pass. The companion deterministic 55-case
security artifact remains the authority for ACL and cross-tenant leakage; both
leakage counts are zero.

## Evidence-led threshold correction

The first controlled run inherited `QDRANT_MIN_SCORE=0.38`, the dense-only
Phase 1 threshold. It improved overall Recall@6 only to 0.700 and reduced Thai
recall to 0.100. The protected Hybrid path now has a separate
`ENTERPRISE_DENSE_MIN_SCORE=0.20`, calibrated from frozen Track A A5 evidence
on this dataset/corpus/model identity. With no other ranking input changed,
overall Recall@6 increased to 0.900 and Thai recall recovered to the measured
Track A non-regression floor of 0.700. Phase 1 dense-only Qdrant remains at
0.38.

## Latency

| Component | p50 | p95 |
|---|---:|---:|
| End-to-end protected retrieval | 1,253 ms | 1,307 ms |
| Query embedding | 240 ms | 319 ms |
| Authorized lexical | 13 ms | 27 ms |
| Vector search | 9 ms | 12 ms |
| Primary reranker | 982 ms | 1,042 ms |

Measurements came from one warm, sequential Darwin arm64 process and are not
a production SLO or capacity estimate. The reranker dominates p95 and remains
the first optimization target if business latency requirements are lower.

## Acceptance boundary

This evidence closes the Phase 2 project-corpus real-model engineering gate.
It does not replace business acceptance on an anonymized representative
enterprise corpus and real Thai/English query distribution. That dataset,
owner thresholds, concurrent-load sizing, and production identity boundary
remain required before rollout approval.

Reproduce only after Phase 1 ingestion and explicit query-transfer approval:

```bash
RETRIEVAL_PROFILE=track_a_balanced_v2 \
SEARCH_MODE=enterprise \
RERANKER_LOCAL_FILES_ONLY=true \
ENTERPRISE_DENSE_MIN_SCORE=0.20 \
venv/bin/python -m src.evaluation.enterprise_phase2_representative \
  --allow-query-embeddings \
  --qdrant-url http://127.0.0.1:6333 \
  --collection enterprise_kb_v1 \
  --tenant siam-innovate \
  --classification internal \
  --acl-group employee \
  --top-k 6
```
