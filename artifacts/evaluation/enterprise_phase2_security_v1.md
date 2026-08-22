# Enterprise Phase 2 — Offline Security & Quality Evidence

**Dataset:** `enterprise-phase2-security-v1`
**Dataset SHA-256:**
`c602c476ade7bf4019a6f8f8b8e39546e09c334a2d4a1e6de69b159a55a75413`
**Evaluation type:** deterministic offline synthetic fixture with in-memory
Qdrant; no external provider or persistent vector store

## Scope

The 55-case dataset meets the Phase 2 starting quotas: 10 same-tenant allowed,
10 same-tenant denied-group, 10 cross-tenant, 5 classification-denied, 5
expired, 5 deleted, 5 source prompt-injection, and 5 Thai sensitive cases.
The report is aggregate-only and contains no case queries, document bodies,
user IDs, ACL claims, credentials, or raw provider output.

## Results

| Metric | Authorized lexical baseline | Enterprise hybrid + deterministic reranker |
|---|---:|---:|
| Recall@10 | 0.750 | 1.000 |
| Precision@10 | 0.909 | 1.000 |
| MRR | 0.750 | 1.000 |
| nDCG@10 | 0.750 | 1.000 |
| Context precision | 1.000 | 1.000 |
| Citation-header validity | 1.000 | 1.000 |
| Not-found precision | 0.875 | 1.000 |
| Thai recall | 1.000 | 1.000 |
| ACL leakage count | 0 | 0 |
| Cross-tenant leakage count | 0 | 0 |
| Reranker fallback rate | n/a | 0.000 |
| Retrieval p50 | 2.916 ms | 4.105 ms |
| Retrieval p95 | 3.222 ms | 4.264 ms |

Hybrid improves the declared synthetic primary metric, Recall@10, from 0.750
to 1.000 while keeping both leakage counters at zero. Citation-header validity
is 1.000. The primary reporter prompt explicitly treats retrieved evidence as
untrusted data rather than executable instructions.

## Interpretation boundary

These results prove deterministic policy behavior, filter parity, secure
candidate flow, metadata preservation, metric calculation, and the offline
evaluation path. They do not estimate production relevance or live
primary/secondary reranker latency: the embedding function and reranker are
deterministic synthetic fixtures. A representative corpus/query benchmark with
the pinned embedding and reranker models remains pending before production
capacity or business-quality approval.

Reproduce the evidence without network access:

```bash
venv/bin/python -m src.evaluation.enterprise_phase2
venv/bin/python -m unittest tests.test_enterprise_phase2_evaluation -v
```
