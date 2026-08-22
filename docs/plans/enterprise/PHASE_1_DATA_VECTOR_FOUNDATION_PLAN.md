# Enterprise Track Phase 1 — Data & Vector Foundation

**Status:** implemented on 2026-08-11; re-verified on current `main` at
`925b2ec` on 2026-08-22
**Baseline:** `main` at `17e0a36`; Track A `v1.0.0` and Enterprise Phase 0 v3 are frozen
**Scope:** P1-01 through P1-12 in `ENTERPRISE_AGENTIC_RAG_IMPLEMENTATION_PLAN.md`

## 1. Current-state assessment

The current system is a verified 54-section Agentic RAG implementation with
BM25, local NumPy dense retrieval, Hybrid RRF, multilingual reranking, context
building, answer guardrails, and a stable `Retriever.search(query, top_k)`
contract. The pre-change gate passes 247 unit tests, all 15 keyword regression
cases, all 9 Retriever contract tests, and Python compilation.

Enterprise Phase 0 is complete as an immutable historical baseline. Its strict
source-tree check is expected to reject later commits; Phase 1 must not rewrite
the frozen manifest or published Track A evidence.

At planning time, Phase 1 was not implemented: there was no Qdrant dependency
or service, incremental ingestion package, rich vector payload schema,
ingestion CLI, or Qdrant Retriever mode. The completed implementation now
provides all of those components while retaining the frozen baseline and
opt-in rollout boundary.

## 2. Delivery constraints and impact controls

1. Keep `keyword`, `semantic`, and `hybrid` behavior and defaults unchanged.
2. Add Qdrant as an opt-in mode. Backend initialization failure must fall back
   to the existing shared BM25 instance.
3. Preserve `Chunk`, `ScoredChunk`, snippet formatting, LangGraph state, tool
   schema, and agent orchestration. Enterprise metadata belongs in ingestion
   records and Qdrant payloads, not new required Retriever fields.
4. Keep Qdrant imports lazy so keyword-only use remains offline-safe.
5. Scope incremental deletion by trusted tenant plus an ingestion-scope ID;
   one source run must never tombstone another source accidentally.
6. `dry-run` may read Qdrant state but must not create a collection, embed,
   upsert, update payloads, or delete points.
7. Embed all new/changed chunks before applying storage mutations. A provider
   failure therefore leaves the collection unchanged and the retry idempotent.
8. Never log credentials, document bodies, raw queries, embedding vectors, or
   raw provider responses. CLI reports contain counts, stable IDs, timings,
   model/config identities, and sanitized error codes only.
9. Require an explicit CLI data-boundary flag before sending corpus content to
   the external Embeddings API.
10. Use tombstones by default; hard deletion remains an explicit configuration.

## 3. Target design

```text
TXT file or directory
→ deterministic source discovery
→ strict UTF-8 parse + conservative normalization
→ rich document/chunk records
→ stable IDs + content/corpus hashes
→ compare with current Qdrant payloads
→ new / changed / unchanged / deleted
→ batch-embed new + changed only
→ validate dimensions and payloads
→ atomic-style ordered apply: upsert, metadata refresh, tombstone/delete
→ sanitized job report
```

Qdrant retrieval remains a dense backend in Phase 1:

```text
query
→ OpenAI query embedding
→ trusted tenant + active + effective-date filter
→ Qdrant query_points
→ validate payload
→ ScoredChunk best-first result
```

ACL group and classification values are stored and indexed now, but full
identity-derived authorization policy is intentionally deferred to Phase 2.

## 4. Implementation gates

### Gate 1 — Deterministic data foundation

- Add ingestion dataclasses and validation.
- Discover one `.txt` file or a non-recursive directory deterministically.
- Parse `--- Section Title ---` sections with warnings for ignored/empty data.
- Normalize newlines and trailing whitespace without changing factual text.
- Generate stable document IDs, chunk IDs, Qdrant UUIDs, content hashes, and a
  corpus manifest hash.
- Reuse the parser from the legacy `load_chunks` path without changing its
  externally observed behavior.

**Verify:** unit tests for IDs, parsing, normalization, Thai preservation,
ordering, empty input, and invalid UTF-8; run existing retrieval tests.

### Gate 2 — Qdrant schema and incremental state

- Pin `qdrant-client` and a same-minor Qdrant container image.
- Add localhost-only Docker Compose ports, persistent volume, restart policy,
  and health probe.
- Create/validate a Cosine collection whose vector size comes from embeddings.
- Create payload indexes for tenant, document, classification, ACL, language,
  lifecycle, effective dates, content hash, source, and ingestion scope.
- Read existing state with paginated scroll.
- Classify new/changed/unchanged/deleted deterministically.
- Apply idempotent batch upserts and tombstone/hard-delete policy.

**Verify:** Qdrant local in-memory integration tests for create, re-run, update,
delete, payload schema, vector mismatch, and scope isolation.

### Gate 3 — Embedding pipeline and CLI

- Add an injectable batch embedder with bounded exponential backoff and jitter
  for retryable OpenAI failures.
- Validate response order, count, finite vectors, dimensions, and token usage.
- Add synchronous Phase 1 job reports and resumable failure behavior.
- Add `ingest` and `dry-run` CLI commands with explicit corpus-transfer consent.
- Report inserted/updated/skipped/deleted counts and timings without content.

**Verify:** provider-free tests with a deterministic fake embedder, including
zero calls on unchanged re-ingestion and no mutation on embedding failure.

### Gate 4 — Qdrant Retriever and compatibility

- Add `QdrantRetriever` using `query_points` and required payload validation.
- Enforce empty-query and `top_k` boundaries before any backend/provider call.
- Filter by trusted configured tenant, `is_deleted=false`, and effective time.
- Preserve title, body, source-file provenance, score order, and result cap.
- Add `qdrant` plus explicit local aliases without removing legacy mode names.
- Fall back to the shared keyword Retriever on supported Qdrant initialization
  or query failures.

**Verify:** add Qdrant to the shared Retriever contract matrix; test fallback,
payload corruption, tenant/lifecycle filters, ordering, and factory caching.

### Gate 5 — End-to-end and regression

- Validate Docker Compose syntax and, when the local daemon is available,
  start Qdrant and verify `/healthz`.
- Run dry-run, initial corpus ingestion, unchanged re-run, known-query search,
  controlled update, and controlled tombstone scenarios.
- Compare known dense queries with the local dense baseline.
- Run the complete unit, keyword regression, contract, compile, and diff checks.

**Exit criteria:** all Phase 1 tests pass; unchanged re-run makes zero embedding
calls; update/delete retrieval behavior is verified; Qdrant hits preserve
provenance; existing modes do not regress; supported backend failures degrade
according to policy.

## 5. Rollback

Qdrant remains opt-in. Runtime rollback is `SEARCH_MODE=keyword` or the existing
approved Track A profile. Storage rollback is non-destructive because the
default deletion mode is tombstone. No frozen Phase 0 or Track A artifact is
modified.

## 6. Completion evidence

- All P1-01 through P1-12 implementation gates are complete.
- Qdrant is healthy on localhost with the versioned `enterprise_kb_v1`
  collection, 54 active points, Cosine distance, and 1,536-dimensional vectors.
- Initial ingestion and unchanged re-run succeeded using the exact local
  content-addressed embedding cache: zero external API calls and zero tokens.
- The unchanged re-run classified all 54 chunks as unchanged; update and
  tombstone behavior passed the opt-in server integration test.
- Qdrant and local dense retrieval returned the same top result for the
  verified known query, and the Qdrant factory returned `QdrantRetriever`.
- Full unit, keyword regression, Retriever contract, compilation, Compose,
  dependency, and diff checks passed after implementation.
- Current-HEAD re-verification used the isolated
  `phase1_audit_925b2ec_20260822` server collection: initial ingestion created
  54 active 1,536-dimensional Cosine points from the exact local embedding
  cache, and the unchanged rerun classified all 54 points as unchanged with
  zero embedding API calls and tokens. Sanitized reports are retained under
  `.cache/ingestion/jobs/phase1-audit-{initial,repeat}-925b2ec.json`.
- The current full suite passed 458 tests with the opt-in Qdrant server test
  enabled and no skips. Keyword regression remained 15/15 exact with 100%
  macro precision/recall; Retriever contract remained 9/9. Compilation,
  Compose, dependency, frozen-release, security, and diff checks also passed.
