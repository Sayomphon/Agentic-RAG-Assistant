# Enterprise Track Phase 2 — Retrieval Quality & Access Control

**Status:** engineering-complete and project-corpus real-model verified on
2026-08-22; anonymized enterprise-query business acceptance pending
**Baseline:** `main` at `ffed94e`; Phase 1 implementation commit `85e1579`;
Track A release `track-a-v1.0.0`
**Scope:** P2-01 through P2-11 in
`ENTERPRISE_AGENTIC_RAG_IMPLEMENTATION_PLAN.md`

## 1. Current-state assessment

The repository is healthy before Phase 2: all 281 discovered unit tests pass,
with only the explicitly opt-in Qdrant server integration test skipped. Track A
already provides Thai-aware BM25, local dense retrieval, RRF fusion,
multilingual primary/secondary reranking, bounded context construction,
answerability controls, citation validation, and immutable evaluation evidence.
Enterprise Phase 1 adds deterministic incremental ingestion, rich Qdrant
payload metadata, dense Qdrant retrieval, and tenant/lifecycle/effective-time
filtering.

Phase 2 is not yet complete because the runtime has no request-scoped identity,
classification or ACL-group authorization, protected hybrid mode, stable
`chunk_id` fusion key, per-source rank/score explanation, or ACL-specific
evaluation dataset. The current Qdrant retriever also falls back to the global
local BM25 index on query failure. That behavior is correct for the Phase 1
compatibility mode but is unsafe for protected retrieval because that index is
not authorization-aware.

## 2. Objectives and non-goals

Phase 2 will add an opt-in, fail-closed `enterprise` retrieval path:

```text
trusted IdentityContext + query + as_of
→ validate request and authorization policy
→ build one Qdrant authorization filter
→ authorized lexical candidates + authorized dense candidates
→ deterministic RRF fusion by stable chunk_id
→ existing multilingual reranker cascade
→ existing ContextBuilder and answerability/grounding guardrails
→ generator
```

The phase intentionally does not add OIDC/JWT validation, FastAPI, distributed
sparse indexing, production telemetry export, or a multi-replica cache. Those
belong to later Enterprise phases. The identity adapter added here must make the
Phase 5 OIDC migration additive: downstream retrieval accepts only a validated
`IdentityContext`, not raw token claims.

## 3. Architecture decisions and impact controls

### 3.1 Request-scoped security contract

- Add an immutable `IdentityContext` with `user_id`, `tenant_id`, normalized
  `acl_groups`, and normalized `allowed_classifications`.
- Add an immutable `RetrievalRequest` carrying query, final `top_k`, identity,
  and timezone-aware `as_of`.
- Reject blank tenant/user, empty allowed classifications, control characters,
  malformed group/classification names, naive timestamps, and invalid limits.
- The application layer constructs identity. The LLM sees only the query;
  identity, mode, `top_k`, and `as_of` are injected trusted tool arguments.
- Missing identity in `enterprise` mode fails closed before embedding, Qdrant,
  reranking, or generation. Legacy modes remain backward compatible.

### 3.2 Authorization policy

A record is authorized only when every rule below is true:

```text
record.tenant_id == identity.tenant_id
AND record.is_deleted == false
AND record.classification IN identity.allowed_classifications
AND (record.acl_groups is empty
     OR record.acl_groups intersects identity.acl_groups)
AND record.effective_from <= request.as_of
AND (record.effective_to is null OR record.effective_to > request.as_of)
```

One policy implementation will serve both in-memory decisions and Qdrant
filters. The Qdrant builder may expose only a sanitized summary containing
counts and policy/config identity; it must not expose user ID or complete ACL
claims.

### 3.3 Pre-retrieval filtering and failure policy

- Dense search sends the complete filter to Qdrant with the vector query.
- The Phase 2 lexical implementation uses Qdrant `scroll` with the exact same
  filter and only then builds/scores a request-local BM25 pool. Unauthorized
  payload text therefore never becomes a lexical candidate.
- This is the plan's Option A boundary for the current small, single-replica
  lab. It avoids an unsynchronized second ACL index and prioritizes correctness.
  Its O(N authorized chunks) lexical read is explicitly not the production
  scale-out design; Phase 4 must replace it with a shared sparse index or a
  versioned, tenant-partitioned authorization-aware cache.
- Protected retrieval never falls back to the unfiltered legacy BM25 index.
  Backend, embedding, payload, or authorization errors return no evidence and
  increment sanitized failure telemetry.
- Empty authorized results use the existing exact not-found behavior. The
  response must not reveal whether a restricted record exists.

### 3.4 Ranking and explanation contract

- Starting candidate limits are lexical 30, dense 30, fusion 40, reranker 20,
  final 6. All are validated, configurable bounds rather than hidden constants.
- RRF remains the default because BM25 and cosine scores are incomparable.
- Fusion deduplicates with stable `chunk_id`, not process-local `Chunk.index`.
- Every hit can carry additive optional `RetrievalMetadata`: stable identity,
  document/version provenance, BM25/dense rank and raw score, fusion and
  reranker score, sanitized filter summary, and config identity.
- Legacy `ScoredChunk` construction and `Retriever.search(query, top_k)` remain
  valid. Snippet formatting remains exactly `[Title]\nBody`; security metadata
  is never inserted into generator-visible text.
- Tie-breaking is deterministic: descending score, then stable `chunk_id`.

### 3.5 Reuse of Track A controls

P2-08 through P2-10 reuse the verified Track A primary/secondary reranker,
context builder, score gates, reporter grounding, and citation validation. The
Phase 2 work is to connect them after authorization and prove by tests that an
unauthorized candidate cannot cross that boundary. Existing Track A defaults
and frozen release artifacts must not change.

## 4. Implementation gates

### Gate 1 — Identity, request, and policy foundation (P2-01, P2-02)

Implementation:

- Add `src/security/identity.py` and `src/security/policy.py`.
- Normalize names with Unicode NFKC, trim, case-fold, deduplicate, and sort.
- Keep identity values immutable and hashable for safe policy fingerprints.
- Add `RetrievalRequest` and typed optional retrieval explanation metadata.
- Implement pure `is_payload_authorized` behavior for parity testing.

Impact boundary:

- Additive types only; no mode or runtime path changes.
- No Qdrant or model calls.

Verify before Gate 2:

- Valid Thai/English identifiers normalize deterministically.
- Blank/malformed/missing identity fails closed without reflecting raw claims.
- Public records (empty `acl_groups`) and intersecting groups pass.
- denied group, cross-tenant, denied classification, deleted, future, and
  expired records fail.
- Boundary time semantics are exact: `effective_from <= as_of < effective_to`.

### Gate 2 — Qdrant authorization filter and payload adapter (P2-03, P2-04)

Implementation:

- Add a pure Qdrant filter builder using trusted `IdentityContext` only.
- Require tenant, active state, allowed classifications, ACL empty/intersection,
  and effective-time predicates.
- Centralize strict Qdrant payload validation and conversion to rich hits.
- Validate filter parity against the pure authorization policy using in-memory
  Qdrant fixtures.

Impact boundary:

- Legacy `qdrant` remains Phase 1 compatible.
- No protected mode is exposed until all pre-filter security tests pass.

Verify before Gate 3:

- Every authorization branch is exercised through actual Qdrant filtering.
- Cross-tenant/denied/deleted/expired/future payloads are never returned.
- Empty group records are public within the tenant/classification boundary.
- Invalid payload fails closed with sanitized errors.
- No raw identity claims or document content enters log messages.

### Gate 3 — Secure lexical/dense candidates and RRF fusion (P2-05–P2-07, P2-11)

Implementation:

- Add an `EnterpriseHybridRetriever` that accepts `RetrievalRequest`.
- Run authorized Qdrant scroll for lexical input and filtered Qdrant vector
  search for dense candidates.
- Reuse the existing BM25 tokenizer/ranker over authorized chunks only.
- Cap candidate pools and fusion pool before the reranker.
- Deduplicate by `chunk_id`; preserve raw score/rank/source provenance.
- Apply deterministic RRF and a sanitized policy/config summary.
- Add bounded, aggregate-only counters and latency fields.

Impact boundary:

- The new retriever cannot call the legacy global keyword fallback.
- Payload content exists in memory only after Qdrant authorization filtering.
- Qdrant pagination and candidate bounds prevent unbounded response objects;
  the Option A lexical scan limitation remains documented for Phase 4.

Verify before Gate 4:

- Unauthorized text never appears in lexical/dense/fused candidate lists.
- A malicious unauthorized payload is never passed to the reranker spy.
- Same `chunk_id` from both sources becomes one hit with both ranks/scores.
- Duplicate `stable_index` values cannot merge different chunks.
- Ties and repeated runs return identical order and metadata.
- Backend/embedding/payload failure produces zero evidence, never unfiltered
  fallback, and emits content-free telemetry.

### Gate 4 — Runtime integration and trusted injection (P2-04, P2-09, P2-10)

Implementation:

- Add opt-in `SEARCH_MODE=enterprise` factory wiring.
- Extend `search_scored` and `search_knowledge_base` with injected identity and
  `as_of`; they must be absent from the LLM-visible schema.
- Extend `PipelineState` with optional trusted identity/time fields and pass
  them through every first/rewrite attempt.
- Supply a clearly marked POC identity adapter from trusted environment config
  for CLI/Streamlit, while keeping legacy modes unchanged.
- Wrap enterprise fusion with the existing reranker cascade and then the
  existing ContextBuilder/answerability/reporter path.
- Preserve document version in hit metadata through reranking and context
  selection.

Impact boundary:

- `enterprise` is opt-in and fails closed without identity.
- Existing `keyword`, `semantic`, `hybrid`, and Phase 1 `qdrant` behavior and
  model-visible tool schema remain stable.
- POC environment identity is not authentication and must be disabled/replaced
  when Phase 3/5 adds a real API/OIDC boundary.

Verify before Gate 5:

- LLM-supplied identity/mode/limit attempts cannot override trusted state.
- Missing enterprise identity produces zero hits before external calls.
- Rewriter retries retain the exact same identity and `as_of`.
- Unauthorized hits never reach `ContextBuilder` or generator snippets.
- ACL-empty and ordinary not-found responses are indistinguishable.
- Legacy Retriever contract and agent tests remain green.

### Gate 5 — Security and retrieval-quality evaluation (P2-04, P2-08–P2-11)

Implementation:

- Add a deterministic, synthetic, content-safe Phase 2 security dataset with
  at least 55 cases: allowed 10, denied group 10, cross-tenant 10,
  classification denied 5, expired 5, deleted 5, source prompt injection 5,
  and Thai sensitive queries 5.
- Add an offline evaluation harness for Recall@10, Precision@10, MRR,
  nDCG@10, context precision, ACL/cross-tenant leakage, not-found precision,
  reranker fallback, and retrieval p50/p95.
- Compare enterprise hybrid against an authorized lexical baseline using the
  same corpus, identities, query set, and top-k.
- Write a versioned aggregate-only report; do not store raw restricted text,
  raw identity claims, credentials, or production queries.

Impact boundary:

- Evaluation fixtures are synthetic and never call external providers.
- A measured quality regression blocks declaring Phase 2 complete but does not
  change the Track A production profile.

Verify before closure:

- Dataset category counts and IDs are deterministic and unique.
- Metrics are recomputed from case-level ranks, not trusted from report input.
- ACL leakage and cross-tenant leakage both equal zero.
- Citation validity remains 100% in end-to-end guarded fixtures.
- Enterprise hybrid is non-regressive versus the authorized lexical baseline
  on the agreed primary metric; any unmeasured live-model gain remains stated
  as pending rather than inferred.

## 5. File-level delivery map

Expected new files:

```text
src/security/__init__.py
src/security/identity.py
src/security/policy.py
src/retrievers/enterprise.py
src/evaluation/enterprise_phase2.py
src/evaluation/datasets/enterprise_phase2_security_v1.json
tests/test_enterprise_identity_policy.py
tests/test_enterprise_qdrant_filter.py
tests/test_enterprise_hybrid.py
tests/test_enterprise_runtime.py
tests/test_enterprise_phase2_evaluation.py
docs/plans/enterprise/PHASE_2_RETRIEVAL_QUALITY_ACCESS_CONTROL_PLAN.md
```

Expected minimal edits:

```text
src/config.py
src/graph.py
src/retrievers/base.py
src/retrievers/factory.py
src/retrievers/__init__.py
src/tools/retrieval.py
src/agents/retriever.py
.env.example
README.md
docs/RETRIEVER_CONTRACT.md
```

The implementation may consolidate a file when that reduces duplication, but
must not broaden edits outside this boundary without a documented impact check.

## 6. Verification matrix and exit criteria

Phase 2 is complete only when all of the following are evidenced:

1. Unit and in-memory Qdrant tests cover every authorization branch.
2. ACL leakage count is zero and cross-tenant leakage count is zero.
3. Unauthorized text never reaches candidate, reranker, context, generator,
   trace, or log capture fixtures.
4. Hybrid fusion is deterministic, uses stable `chunk_id`, and preserves
   BM25/dense raw scores and ranks plus reranker/fusion scores.
5. The existing reranker cascade retains its bounded failure behavior.
6. Context still deduplicates, enforces its budget, preserves citation headers,
   and retains document-version metadata on selected hits.
7. No-candidate and ACL-denied paths return the same not-found result.
8. Thai and English security cases pass their declared thresholds.
9. Full unit suite, keyword regression, Retriever contract, Python compile,
   Compose validation, and secret/diff scans pass.
10. Existing Track A and Enterprise Phase 0/1 immutable artifacts are unchanged.

Live OpenAI or Qdrant-server benchmarks are not silently substituted with
offline results. If infrastructure or approval is unavailable, the report must
mark those measurements pending while all deterministic security gates remain
blocking and fully tested.

## 7. Rollout, rollback, and scale boundary

- Rollout is opt-in with `SEARCH_MODE=enterprise` and a trusted identity.
- Runtime rollback is switching back to the approved Track A profile or
  `SEARCH_MODE=keyword`; no storage migration is required.
- Phase 1 payloads already contain the required metadata, so rollback does not
  lose data and Phase 2 performs no destructive re-ingestion.
- Never enable enterprise mode with a public/shared static identity in a real
  multi-user deployment. Phase 3 must inject identity at the API boundary and
  Phase 5 must validate OIDC claims and authorization mappings.
- Before multiple API replicas, replace the request-local lexical scan with a
  shared sparse index or a versioned tenant-partitioned index and rerun the same
  filter-parity and leakage suites.

## 8. Completion record

All five implementation gates are complete:

- Immutable identity/request contracts, normalization, pure authorization
  policy, and Qdrant filter parity are implemented.
- Protected lexical and dense candidates use the same pre-retrieval filter;
  the factory never loads or falls back to the unfiltered global BM25 corpus.
- RRF deduplicates by stable `chunk_id` and preserves BM25/dense ranks, raw
  scores, fusion score, reranker score, document version, and aggregate-only
  filter/config metadata.
- Trusted identity/time fields are injected outside the LLM-visible tool
  schema and remain stable through query-rewriter retries.
- The Track A reranker cascade, score answerability gate, ContextBuilder,
  deterministic not-found behavior, citation controls, and prompt-injection
  instruction boundary are connected after authorization.
- The 55-case versioned synthetic evaluation meets every required category
  quota. Dataset SHA-256 is
  `c602c476ade7bf4019a6f8f8b8e39546e09c334a2d4a1e6de69b159a55a75413`.

Verification evidence:

- Original implementation gate: 321 tests passed; 1 opt-in Qdrant server test
  was skipped because `QDRANT_INTEGRATION_URL` was not supplied.
- Current-HEAD re-verification: 458 tests passed with the Qdrant server test
  enabled and no skips. The provider-free 120-case continuous evaluation also
  passed every quality and security gate.
- Keyword regression: 15/15 exact matches, 100% macro precision and recall.
- Frozen Retriever contract: 9/9 tests passed.
- Python compilation, Docker Compose validation, and `git diff --check` passed.
- Offline Phase 2 evaluation: ACL leakage 0, cross-tenant leakage 0,
  citation-header validity 100%, Recall@10 0.750 → 1.000, MRR 0.750 → 1.000,
  nDCG@10 0.750 → 1.000, Thai recall 1.000, not-found precision 1.000,
  and reranker fallback rate 0.
- Aggregate evidence is published in
  `artifacts/evaluation/enterprise_phase2_security_v1.{json,md}` and is checked
  against the dataset hash plus recomputed non-latency gates in tests.
- The server-backed real-model runner verifies the protected path against the
  frozen 40-case Thai/English dataset and exact 54-chunk Qdrant corpus. It uses
  real `text-embedding-3-small` query vectors and the pinned Primary reranker;
  corpus vectors stay in the exact local cache.
- A controlled failed run showed that inheriting the Phase 1 dense-only
  `QDRANT_MIN_SCORE=0.38` reduced direct Thai recall to 0.10. The additive
  `ENTERPRISE_DENSE_MIN_SCORE=0.20` restores the measured Hybrid boundary while
  leaving Phase 1 unchanged.
- Project-corpus results: Recall@6 0.639 → 0.900, MRR 0.650 → 0.900,
  not-found discipline 0.300 → 0.800, English/mixed recall 1.000, Thai recall
  0.700, citation validity 1.000, query failures 0, and reranker fallback 0.
  Versioned aggregate evidence is published in
  `artifacts/evaluation/enterprise_phase2_project_corpus_v1.{json,md}`.
- Frozen Track A release and Enterprise Phase 0/1 evidence were not modified.

The remaining item is deliberately not represented as completed business
evidence: quality and p50/p95 must be remeasured on a representative enterprise
corpus and real anonymized Thai/English query distribution with owner-approved
thresholds. The project-corpus run closes the engineering gate but is one warm,
sequential Darwin arm64 measurement; it is not a production SLO, concurrent
capacity result, or rollout approval.
