# Track B — Enterprise Phase 4: Observability & Continuous Evaluation Plan

**Plan version:** 1.0
**Prepared:** 2026-08-22
**Starting commit:** `cc013521521f54233a8986094a82cff189a8fe47`
**Execution status:** `APPROVED_BY_OWNER_REQUEST`

## 1. Executive Summary

Phase 4 ทำให้ Enterprise Agentic RAG ตรวจสอบได้ทั้งด้าน Reliability, Retrieval
Quality, Cost Proxy และ Security โดยต่อยอดจาก Phase 3 API runtime ที่ merge แล้ว
โดยไม่เปลี่ยน `Retriever` protocol, LangGraph routing/rewrite behavior, API v1
response schema หรือ protected retrieval policy

Target flow:

```text
FastAPI request
  -> W3C trace context + content-free request span
  -> bounded QueryRuntime (context propagated into worker thread)
  -> LangGraph component spans
  -> retrieval / reranker / context / generation spans
  -> OTLP trace export -> OpenTelemetry Collector -> Tempo

FastAPI /metrics
  -> bounded Prometheus metrics without business identifiers
  -> Prometheus -> Grafana dashboards

Versioned evaluation catalog
  -> deterministic retrieval/security/API gates on every PR
  -> provider-backed and Human review only through explicit data-boundary gates
  -> aggregate-only release report
  -> sanitized production feedback candidate -> Human triage -> new dataset version
```

Phase นี้ส่งมอบ Enterprise-style observability lab และ continuous quality gate
ไม่ใช่ Production approval: OIDC, TLS/private networking, Secrets Manager, shared
multi-replica state, retention enforcement และ organization incident process ยังเป็น
Phase 5

## 2. Verified Starting Point

### 2.1 Completed foundations

- Track A release `track-a-v1.0.0` และ approved profile
  `track_a_balanced_v2` ถูก freeze แล้ว
- Phase 1 มี deterministic incremental ingestion, Qdrant, content hash,
  tombstone และ sanitized job report
- Phase 2 มี `enterprise` mode, trusted `IdentityContext`, pre-retrieval
  tenant/ACL/classification/lifecycle filtering และ fail-closed behavior
- Phase 3 มี shared `RagApplicationService`, FastAPI v1, request/trace IDs,
  bounded executor, timeout/retry/circuit/rate controls, ingestion job manager,
  content-free counters และ `/metrics`
- Provider-free baseline บน starting commit: 368 tests ผ่าน, 1 live Qdrant test
  ถูก skip ตาม opt-in contract

### 2.2 Confirmed gaps

- `trace_id` เป็น correlation ID แต่ยังไม่มี OpenTelemetry spans/export
- `ThreadPoolExecutor` ยังไม่ copy `contextvars`; distributed trace context จะขาด
  ระหว่าง HTTP request กับ graph worker
- Metrics ปัจจุบันมีเฉพาะ fixed Phase 3 counters และไม่มี latency histogram,
  retrieval/guardrail/token/ingestion dimensions
- ไม่มี central redaction/telemetry allowlist
- ไม่มี Collector, Prometheus, Tempo, Grafana provisioning หรือ dashboards
- Evaluation datasets มี 40 Track A cases และ 55 Phase 2 security cases แต่ยังไม่มี
  Phase 4 catalog/manifest และ continuous release gate เดียว
- ไม่มี sanitized feedback intake contract และ documented Human triage workflow
- ไม่มี repository CI workflow

## 3. Constraints and Non-goals

### 3.1 Contracts that must remain unchanged

1. `Retriever.search(query, top_k) -> list[ScoredChunk]`
2. Protected `enterprise` retrieval fails closed; telemetry failure must never
   activate unfiltered BM25 fallback
3. LangGraph routes, bounded rewrite loop และ byte-exact not-found response
4. Existing `/v1/query` and ingestion request/response schemas
5. Existing Phase 3 metric names remain available during the compatibility window
6. Frozen Track A artifacts, manifests, decisions และ historical reports are immutable
7. Keyword-only tests and runtime remain provider-free

### 3.2 Data boundary

Telemetry must never capture by default:

- raw query, answer, prompt, snippet or document body
- user ID, tenant ID, ACL group list, conversation ID or source URI
- credential, OIDC token, provider request/response or traceback

Allowed attributes are finite and code-owned: service/environment/version,
request/trace IDs, normalized route and retrieval mode, counts, duration, bounded
reason/error codes, model/config/prompt versions และ token counts

`OTEL_CAPTURE_CONTENT=true` is deliberately unsupported in this phase. Production
configuration that attempts content capture must fail fast rather than silently
exporting sensitive data.

### 3.3 Non-goals

- Loki or raw centralized log storage
- automatic OpenAI/LangChain instrumentation that may capture prompt content
- user/tenant labels in Prometheus metrics
- OIDC, TLS, Secrets Manager, external queue/rate-limit backend
- production SLO approval from synthetic latency
- automatic conversion of raw feedback into a golden case without Human review

## 4. Architecture Decisions and Impact Controls

### 4.1 Manual instrumentation over auto-instrumentation

Use OpenTelemetry API/SDK with manual spans at reviewed boundaries. This provides
exact control over attribute content and avoids prompt/query capture defaults from
third-party instrumentations. Tracing remains optional and no-op when disabled.

### 4.2 One content-free metric registry

Extend the Phase 3 registry behind its existing import path. Metric names, label
names, label values and histogram buckets are declared centrally. Dynamic labels
from query/user/document input are rejected. Existing Phase 3 callers continue to
use `increment`, `snapshot` and `render_prometheus`.

### 4.3 Context propagation across worker threads

Capture `contextvars.copy_context()` immediately before executor submission and run
the application service inside that copied context. This carries request/trace
context and the process-scoped observability runtime into the worker without storing
identity or request content.

### 4.4 Trace failure policy

Exporter failure never fails a user request. Batch OTLP export is bounded and
content-free. Invalid observability configuration fails at startup; runtime export
outage degrades to dropped telemetry with a safe warning.

### 4.5 Versioned evaluation composition

Do not copy or modify the 40-case Track A and 55-case Phase 2 datasets. A new Phase 4
catalog references their immutable identities and adds a new versioned extension
dataset. The combined catalog must contain 100–300 unique cases and meet declared
language, negative, multi-section, ACL, temporal and adversarial quotas.

### 4.6 Provider-backed evaluation is opt-in

Every PR runs deterministic tests only. A model-based evaluation requires all
existing explicit query/answer/snippet transfer flags. CI and local runners must not
infer permission from the presence of `OPENAI_API_KEY`.

### 4.7 Stack versions

Pin reviewed versions rather than mutable `latest` tags:

- OpenTelemetry Python API/SDK/OTLP exporter `1.44.0`
- OpenTelemetry Collector `0.156.0`
- Prometheus `3.13.1`
- Tempo `2.10.7` (bounded local single-binary profile; avoids an unplanned Tempo 3
  architecture migration in this application phase)
- Grafana `13.1.0`

Image digests and vulnerability acceptance remain Phase 5 supply-chain work.

## 5. Implementation Gates

Every gate begins with an impact check, changes one bounded concern, and must pass its
focused verification before the next gate starts.

### Gate 0 — Baseline and immutable boundary

**Actions**

- Record commit/status, dependency state and frozen release digest
- Run provider-free full unit suite, keyword regression, Retriever contract and
  Phase 2 security suite
- Confirm no Phase 4 file exists and no frozen artifact is modified

**Verification**

- 368 existing tests pass (live Qdrant integration may remain skipped)
- ACL leakage and cross-tenant leakage remain zero
- Track A release digest is recorded and unchanged

### Gate 1 — Telemetry contracts and redaction (`P4-01`–`P4-03`)

**Actions**

- Add `src/observability/` with immutable settings, redaction utilities,
  content-free attribute allowlist and optional OTLP trace runtime
- Add structured logging formatter/filter that sanitizes values before output
- Pin direct OpenTelemetry dependencies
- Add typed, fail-fast Phase 4 configuration in `src/config.py`

**Impact**

- Keyword import path gains only small OpenTelemetry API/SDK imports; no exporter
  connection or background thread starts when `OTEL_ENABLED=false`
- Logging format changes only when explicitly enabled

**Verification**

- Email, phone, bearer/JWT, API key and oversized values are redacted
- Unknown span attributes and content fields are rejected
- Disabled tracing performs no network action
- Exported test spans contain no forbidden content and use safe exception types only

### Gate 2 — Request, graph and component instrumentation (`P4-01`, `P4-04`)

**Actions**

- Upgrade request middleware from ID-only propagation to W3C parent-aware spans while
  preserving response IDs
- Propagate context into query worker threads
- Instrument graph nodes with fixed span names
- Add nested spans for authorized lexical search, query embedding, Qdrant search,
  RRF fusion, reranker, context build and ingestion jobs
- Capture provider usage counters only from numeric response metadata

**Impact**

- No prompt, query or evidence is added to state or spans
- Component wrappers must preserve exact return values and exception behavior
- Span creation must remain no-op and low-overhead when disabled

**Verification**

- One API request produces one trace with expected parent/child topology
- Supplied valid `traceparent` remains the trace root; invalid input is replaced
- Worker spans share the request trace ID
- Protected failure remains zero evidence
- Unit tests prove no raw content in span attributes/events

### Gate 3 — Production metrics and dashboards (`P4-04`, `P4-05`)

**Actions**

- Add bounded counters/histograms for request, retrieval, reranker, token,
  guardrail, security and ingestion signals
- Preserve Phase 3 metric exposition compatibility
- Add Prometheus scrape config, Tempo config, Collector config, Grafana datasources
  and four provisioned dashboards: Service Health, Retrieval Quality Proxy, Cost,
  Ingestion
- Add observability services behind a Compose profile so normal API/Qdrant startup
  remains lightweight

**Impact**

- Metric series count is statically bounded; no tenant/user/query/document labels
- Local observability adds CPU/RAM/disk only when the profile is enabled
- Grafana local anonymous access is development-only and bound to localhost

**Verification**

- Prometheus exposition is valid, deterministic and content-free
- Dashboard JSON and provisioning YAML parse
- `docker compose config --quiet` passes
- If Docker daemon/images are available: stack health, scrape target and trace export
  smoke tests pass; otherwise runtime proof is explicitly conditional

### Gate 4 — Versioned continuous evaluation (`P4-06`–`P4-08`)

**Actions**

- Add Phase 4 extension dataset, catalog manifest and strict validator
- Compose existing Track A/Phase 2 evidence without modifying it
- Add deterministic runner producing aggregate-only JSON/Markdown and refusing
  overwrite of a versioned artifact
- Add quality gates for regression, Recall/MRR/not-found/citation, ACL leakage and
  cross-tenant leakage
- Add GitHub Actions workflow using stdlib `unittest`

**Impact**

- Default runner must be provider-free and must not emit case query/body content
- Synthetic latency is reported as lab evidence, never production SLO proof
- New datasets are versioned; corrections require a new version

**Verification**

- Catalog contains 100–300 unique cases and meets every declared quota
- Aggregate result excludes raw queries, answers, snippets, identity and ACL lists
- Gate exits non-zero on a deterministic quality/security regression
- Existing datasets and frozen artifacts retain their SHA-256 digests

### Gate 5 — Sanitized production feedback loop (`P4-09`)

**Actions**

- Define immutable content-free feedback contract keyed by trace ID, bounded reason
  code, rating and safe runtime dimensions
- Persist feedback under an owner-readable local cache with atomic writes and bounded
  retention for the single-replica lab
- Add strict API endpoint and trusted-principal ownership checks
- Document Human triage and dataset-promotion workflow

**Impact**

- Feedback payload cannot contain query, answer, snippet, free-text comment, tenant,
  user or ACL data
- Trace ID supports operations correlation but is not exposed as a Prometheus label
- Shared retention/state backend remains required before multi-replica deployment

**Verification**

- Unknown/free-text/identity fields are rejected
- Cross-principal feedback reads are not exposed (Phase 4 provides submit only)
- Files are atomic, owner-only and bounded
- Feedback cannot directly mutate a golden dataset

### Gate 6 — Full regression and completion evidence

**Actions**

- Run focused Phase 4 tests, complete unittest discovery, keyword regression,
  Retriever contract, Phase 2 and Phase 4 evaluations, compilation and Compose checks
- Scan tracked diff for secrets, raw content, dynamic metric labels and unsafe logging
- Compare frozen release and historical dataset hashes with Gate 0
- Update README, `.env.example`, artifact index and this completion record

**Verification commands**

```bash
SEARCH_MODE=keyword venv/bin/python -m unittest tests.test_observability_redaction -v
SEARCH_MODE=keyword venv/bin/python -m unittest tests.test_observability_tracing -v
SEARCH_MODE=keyword venv/bin/python -m unittest tests.test_observability_metrics -v
SEARCH_MODE=keyword venv/bin/python -m unittest tests.test_phase4_evaluation -v
SEARCH_MODE=keyword venv/bin/python -m unittest discover -s tests -v
SEARCH_MODE=keyword venv/bin/python -m src.evaluation.regression
SEARCH_MODE=keyword venv/bin/python -m unittest tests.test_retriever_contract -v
SEARCH_MODE=keyword venv/bin/python -m src.evaluation.enterprise_phase2
SEARCH_MODE=keyword venv/bin/python -m src.evaluation.continuous
venv/bin/python -m compileall -q src tests main.py app.py
docker compose config --quiet
```

No live OpenAI call or corpus/query/answer transfer is required for Phase 4 default
verification.

## 6. Planned File Changes

### New

- `src/observability/__init__.py`
- `src/observability/redaction.py`
- `src/observability/tracing.py`
- `src/observability/logging.py`
- `src/evaluation/continuous.py`
- `src/evaluation/feedback.py`
- `src/evaluation/datasets/enterprise_phase4_extension_v1.json`
- `src/evaluation/datasets/enterprise_phase4_v1.manifest.json`
- `config/otel-collector.yaml`
- `config/prometheus/prometheus.yml`
- `config/tempo.yaml`
- `config/grafana/provisioning/datasources/datasources.yml`
- `config/grafana/provisioning/dashboards/dashboards.yml`
- `config/grafana/dashboards/*.json`
- `.github/workflows/quality-gates.yml`
- focused Phase 4 tests

### Modified

- `requirements.txt`: exact OpenTelemetry direct pins
- `src/config.py`: typed Phase 4 settings only
- `src/api/context.py`: parent-aware request spans and safe status attributes
- `src/api/metrics.py`: expanded bounded registry with legacy compatibility
- `src/api/runtime.py`: context propagation and result/error measurements
- `src/api/app.py`, `dependencies.py`, `schemas.py`, `settings.py`: observability and
  feedback dependency wiring
- `src/api/jobs.py`: ingestion span/metric/feedback-safe wiring
- `src/graph.py`: fixed component span wrappers
- selected retriever/agent modules: nested spans and numeric usage only
- `docker-compose.yml`, `.env.example`, `README.md`, `artifacts/README.md`

The implementation may combine small modules when that reduces complexity without
weakening the contracts or gates.

## 7. Risk and Mitigation Register

| Risk | Impact | Mitigation / Gate |
|---|---|---|
| Raw business content enters traces/logs | PDPA/confidentiality incident | deny-by-default attribute schema, manual instrumentation, redaction tests |
| Tenant/user becomes metric label | cardinality and identity leakage | no identity labels, static metric definitions |
| Trace context lost in executor | incomplete diagnosis | explicit `copy_context`, parent-child test |
| Exporter outage breaks requests | availability regression | Batch exporter, fail-soft runtime, disabled default |
| Auto-instrumentation captures prompts | sensitive content transfer | no auto-instrumentation packages |
| Telemetry changes answer behavior | quality/security regression | wrapper equivalence tests and full suite |
| Phase 4 runner sends data externally | data-boundary violation | provider-free default; provider runners retain all existing explicit transfer flags |
| Synthetic latency treated as SLO | bad capacity decision | mark evidence type and representative benchmark pending |
| Feedback becomes unreviewed truth | evaluation poisoning | content-free intake + mandatory Human promotion |
| Stack consumes excessive laptop resources | developer disruption | opt-in Compose profile, bounded retention |
| Dashboard/image version drift | unreproducible lab | exact tags and config validation |

## 8. Rollout and Rollback

### Rollout

1. Merge code with `OTEL_ENABLED=false` and metrics compatibility preserved
2. Enable tracing only in local/staging with Collector reachable
3. Start `observability` Compose profile and validate dashboards/trace topology
4. Enable deterministic CI gates
5. Enable sanitized feedback intake after storage/retention review
6. Do not enable production traffic until Phase 5 security and representative
   performance evidence complete

### Rollback

- Set `OTEL_ENABLED=false`; request path continues without trace export
- Stop only observability-profile services; API/Qdrant remain available
- Existing Phase 3 metric endpoint and counters remain compatible
- Disable feedback endpoint through server configuration without affecting queries
- Revert additive Phase 4 files; no Qdrant schema or source document migration occurs

## 9. Exit Criteria

Phase 4 is complete only when:

1. Every API request can produce one W3C-compatible trace
2. Query worker and retrieval spans retain the request trace identity
3. Telemetry captures no raw content or business identity by default
4. `/metrics` covers health, latency, retrieval, fallback, cost proxy, security and
   ingestion with bounded cardinality
5. Collector, Prometheus, Tempo and four Grafana dashboards are reproducibly configured
6. Versioned catalog contains 100–300 validated cases
7. Deterministic continuous gate blocks ACL/cross-tenant/citation/not-found regression
8. Provider/model evaluation remains explicit and data-boundary controlled
9. Feedback intake is content-free, owner-only, bounded and Human-triaged
10. Full regression, compile and Compose checks pass
11. Frozen Track A artifacts and historical datasets are unchanged
12. Remaining live-stack or representative-environment proof is stated explicitly and
    never represented as completed evidence

## 10. Completion Record

**Implementation result:** `COMPLETE`
**Verification result:** `PASS_WITH_DEFERRED_REPRESENTATIVE_GATES` — the local live
stack is verified; model-based evaluation, Human business review, representative SLO
and production feedback promotion remain deferred.

Execution completed from starting commit
`cc013521521f54233a8986094a82cff189a8fe47` on 2026-08-22.

- Gate 0: provider-free baseline passed 368 tests after restoring ignored,
  owner-only Track A Human-review fixtures to the worktree cache; frozen artifacts
  were not modified.
- Gate 1: deny-by-default attributes, redaction, structured logging, typed config
  and optional OTLP runtime passed focused redaction/tracing/config tests.
- Gate 2: W3C parent propagation, executor `copy_context`, graph/retrieval/context/
  ingestion spans and numeric-only provider usage passed API, graph, retriever,
  ingestion and Phase 2 security tests.
- Gate 3: bounded Prometheus registry, four dashboards and pinned local stack passed
  metric tests and `docker compose config --quiet`.
- Gate 4: `enterprise-phase4-v1` validates 120 globally unique cases. All 17
  continuous gates passed; extension Recall@K/MRR/Not-found/Citation are 1.0,
  Precision@K is 0.9875, and ACL/cross-tenant leakage are zero.
- Gate 5: feedback defaults disabled, accepts no free text, derives runtime
  dimensions server-side, enforces trace ownership and one submission per trace,
  persists mode `0600`, and applies count/age retention without mutating datasets.
- Gate 6: full discovery passed 401 tests with one expected live-Qdrant skip;
  keyword regression passed 15/15 exact; Retriever contract passed 9/9;
  compilation, `pip check`, Compose validation and `git diff --check` passed.

Historical identities remained unchanged:

- `lean_quality_v1.json`:
  `3f80666e6dfd77b7a668eb82c3a5dc6f79a8eed12a97988fc499bdccaf55ff3f`
- `enterprise_phase2_security_v1.json`:
  `c602c476ade7bf4019a6f8f8b8e39546e09c334a2d4a1e6de69b159a55a75413`
- Track A closure assessment:
  `5ed97253ab8670a33212f97800b92e5f1bd012eb935c957f2f650466643410af`

The Docker CLI and Compose parser were available, but the local Docker daemon
was not running (`~/.docker/run/docker.sock` absent). Collector export, Prometheus
scrape, Tempo lookup and Grafana rendering therefore remain conditional runtime
proof and are not represented as completed. No OpenAI/provider call or
query/corpus/answer transfer was used for Phase 4 verification.

This paragraph records the original verification environment. Section 12 closes the
local live-stack condition with later runtime evidence.

## 11. Continuous Evaluation v2 Gap Closure (2026-08-22)

Independent review พบว่า catalog v1 วัด Recall, MRR, Precision, not-found และ
citation แล้ว แต่ยังไม่วัด `nDCG@K` ตาม parent plan P4-07 จึงเพิ่มแบบ additive:

- คง `enterprise_phase4_v1.manifest.json` และ source datasets เดิมแบบ immutable
- เพิ่ม `enterprise-phase4-v2` ที่อ้าง 120 cases และ source hashes ชุดเดิม
- เพิ่ม binary `nDCG@6` ที่ไม่ให้ credit ซ้ำกับ duplicate document title
- baseline ที่วัดได้ = 1.0 และ blocking floor = 0.95
- เพิ่ม regression test ที่พิสูจน์ว่า nDCG ต่ำกว่า floor ทำให้ gate fail
- archive ผล provider-free, aggregate-only ที่
  `artifacts/evaluation/enterprise_phase4_continuous_v2.{json,md}`

ผล focused verification: Phase 4 evaluation tests 9/9 passed และ continuous v2
ผ่าน 19/19 gates โดย extension `nDCG@6 = 1.0` และ protected Phase 2
`nDCG@10 = 1.0` ไม่มี query, answer, snippet หรือ business identity ใน published
report Synthetic latency ยังคงถูก exclude จาก Production SLO และ live
Collector/Prometheus/Tempo/Grafana proof is recorded separately in Section 12.

## 12. Live Observability Stack Verification (2026-08-22)

The opt-in Compose profile was started with OTLP enabled. Verification used only
content-free health traffic:

- API exported trace `b1b899e57b4d94bc6c03bcf679ee87bd` to Collector; Tempo
  `/api/traces/{trace_id}` returned HTTP 200 with service
  `enterprise-agentic-rag` and span `http.request`
- Collector reported the OTLP receiver and trace pipeline ready with no export error
- Prometheus target `agentic-rag-api` reported `health=up`, empty `lastError`, and
  `up{job="agentic-rag-api"}=1`
- Grafana 13.1.0 reported database health `ok`; Prometheus and Tempo datasources were
  provisioned read-only
- Grafana API and rendered UI loaded all four provisioned dashboards: Service Health
  (4 panels), Retrieval Quality Proxy (3), Cost (2), and Ingestion (3), with no panel,
  datasource or render error

Live verification exposed Prometheus receiving HTTP 400 because Compose DNS host
`api` was absent from the API trusted-host allowlist. Compose now allowlists that exact
internal hostname without using a wildcard, and a regression test pins the boundary.
Collector 0.156.0 also warns that exporter alias `otlp` is deprecated in favor of
`otlp_grpc`; this is a non-blocking cleanup item because trace export succeeded.

No business query, corpus, snippet, answer, identity, embedding or provider request was
sent during this verification. `No data` on traffic-dependent panels is expected until
representative traffic exists and is not counted as a rendering failure.
