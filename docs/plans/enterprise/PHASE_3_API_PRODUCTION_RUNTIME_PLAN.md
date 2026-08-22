# Track B — Enterprise Phase 3: API & Production Runtime Plan

**Status:** `IMPLEMENTED — CONTAINER_RUNTIME_GATE_PENDING`
**Plan version:** `phase3-v1`
**Prepared:** 2026-08-22
**Owner trigger:** ต้องแยก backend จาก CLI/Streamlit เพื่อรองรับ client อื่นและการ scale runtime
**Scope source:** `ENTERPRISE_AGENTIC_RAG_IMPLEMENTATION_PLAN.md`, Section 15 (`P3-01`–`P3-11`)

## 1. Executive Summary

Phase 3 จะเพิ่ม production-style FastAPI runtime ครอบ application core เดิม โดยไม่รื้อ
LangGraph pipeline, `Retriever` protocol, ingestion algorithm หรือ Phase 2 authorization
filter จุดเปลี่ยนสำคัญคือทุก client จะเข้าถึงระบบผ่าน application service contract เดียวกัน
และ API จะเป็น trust boundary ที่รับเฉพาะ business input จาก request body ส่วน identity,
tenant และ ACL ต้องมาจาก dependency ที่ระบบเชื่อถือเท่านั้น

เป้าหมายของ phase นี้ไม่ใช่การเปลี่ยน retrieval quality แต่เป็นการทำให้ runtime มี contract
ชัดเจน, จำกัด resource ได้, fail safely, scale presentation layer แยกจาก backend ได้ และมี
deployment artifact ที่ตรวจสอบซ้ำได้

ลำดับการทำงานเป้าหมาย:

```text
HTTP client / Streamlit / CLI
        -> validated QueryCommand
        -> shared RAG application service
        -> existing compiled LangGraph
        -> existing ACL-aware Retriever boundary
        -> validated QueryResult

FastAPI request
        -> request/trace context
        -> rate + concurrency controls
        -> trusted identity dependency
        -> overall timeout + provider circuit breaker
        -> shared RAG application service
        -> structured, sanitized response/error
```

## 2. Verified Starting Point

### 2.1 Work already complete

- Track A is frozen and approved at release `track-a-v1.0.0`; the approved runtime
  profile is `track_a_balanced_v2`.
- Enterprise Phase 1 is merged: deterministic source parsing, incremental diff,
  batch embedding, Qdrant schema/upsert, tombstone deletion and sanitized job reports.
- Enterprise Phase 2 is merged: immutable `IdentityContext`, pre-retrieval tenant/ACL/
  classification/lifecycle filtering, protected lexical+dense fusion, fail-closed
  `enterprise` mode and provider-free security evaluation.
- CLI and Streamlit use the same compiled graph, but both still import low-level graph
  and retriever modules directly.
- Qdrant timeout and reranker timeout already exist. Ingestion embedding already has
  explicit transient-only bounded retry with exponential backoff and jitter.
- Current committed Phase 2 verification records 321 passing tests and one opt-in
  Qdrant server test skipped when the service is unavailable. A fresh read-only full
  suite completed successfully before this plan was written.

### 2.2 Phase 3 gaps confirmed in the repository

- No FastAPI application or versioned HTTP contract exists.
- No central HTTP error model, request ID or trace-context propagation exists.
- API identity injection does not exist; only the explicit Phase 2 local process fixture
  exists for CLI/Streamlit.
- Query length, API `top_k`, request concurrency, user rate and overall request time are
  not bounded at a network boundary.
- There is no API-level provider circuit breaker.
- Ingestion is synchronous CLI work; there is no background job submission/status API.
- Streamlit exposes raw exception text and calls low-level runtime objects directly.
- There is no API container image or non-root API service in Compose.
- FastAPI is not a pinned direct dependency.

## 3. Constraints and Non-goals

### 3.1 Contracts that must not change

1. `Retriever.search(query, top_k) -> list[ScoredChunk]` remains version `1.0.0`.
2. Protected retrieval continues to use `RetrievalRequest` and applies authorization
   before lexical and dense candidate creation.
3. `enterprise` mode must never fall back to the unfiltered local BM25 corpus.
4. The LangGraph flow and deterministic not-found sentence remain unchanged.
5. Existing Track A release artifacts, dataset manifests and historical reports are
   immutable.
6. Tests remain standard-library `unittest`; FastAPI test utilities may be used only as
   a client library inside unittest cases.
7. No request, snippet, prompt, document body, credential or raw provider error may be
   written to logs, metrics or published artifacts.

### 3.2 Explicit non-goals

- OIDC/JWT verification and production claim mapping are Phase 5. Phase 3 provides only
  a dependency seam plus a local server-side development fixture.
- OpenTelemetry collector, distributed traces, Prometheus backend and dashboards are
  Phase 4. Phase 3 exposes request/trace IDs and bounded content-free counters only.
- Multi-replica shared rate limiting, distributed circuit state and durable workflow
  orchestration are not implemented here. The POC implementations are process-local and
  their scale boundary must be documented.
- Phase 2 request-local O(N) authorized lexical scan is not redesigned in this phase.
- The API does not persist conversation history; `conversation_id` is correlation
  metadata only.
- The API will not accept raw document content or arbitrary identity/authorization claims.

## 4. Architecture Decisions

### 4.1 Shared application service

Add `src/application/` as the only presentation-facing core seam. It owns immutable
`QueryCommand`, `QueryResult`, citation and retrieval-summary contracts, builds the
initial `PipelineState`, invokes/streams the existing graph and maps graph state into a
content-safe result.

- FastAPI uses the synchronous service through a bounded executor.
- CLI uses the same service for normal invocation.
- Streamlit uses the service streaming surface to preserve its stage-by-stage UI.
- The service does not know HTTP, Streamlit or terminal formatting.
- Low-level graph/retriever contracts remain untouched.

### 4.2 API trust boundary

The query body may contain only:

- `query`
- optional `conversation_id`
- retrieval `mode` and `top_k`

Pydantic schemas use `extra="forbid"`. Fields named `identity`, `user_id`, `tenant_id`,
`acl_groups` or `allowed_classifications` therefore fail validation rather than being
ignored. API mode selection is allowlisted by server configuration; the secure default
is protected `enterprise` only.

For local development, identity is constructed solely from the existing server-side
`ENTERPRISE_POC_*` fixture. If enterprise mode is requested and that fixture is absent,
the API fails closed with a structured authentication error. The fixture can run only
when `API_ENVIRONMENT=development`; startup validation rejects it in staging/production.

### 4.3 Timeout and retry ownership

Timeouts are separated by component:

- Router/direct response LLM timeout
- Retrieval-query/rewriter LLM timeout
- Embedding provider timeout
- Existing Qdrant timeout
- Existing reranker timeout
- Report generation/repair timeout
- Overall HTTP request timeout

Retries stay at provider adapters, never around the whole graph. Retrying the whole graph
could duplicate token spend and non-idempotent model work. OpenAI chat/query embedding
clients receive a bounded transient retry count; ingestion keeps its existing explicit
retry loop. Authentication, validation, ACL denial, deterministic not-found and malformed
source errors are never retried.

### 4.4 Circuit breaker and fallback

The API runtime owns a small thread-safe provider circuit breaker:

- only provider connectivity, timeout, rate-limit and 5xx failures count;
- validation/authentication/not-found results do not count;
- the breaker opens after a configurable consecutive failure threshold;
- after the recovery interval, one half-open probe is allowed;
- an open breaker returns a sanitized retryable `503` without invoking the graph.

Retrieval fallback continues to be owned by existing retrievers:

- semantic/qdrant unprotected modes may degrade to keyword;
- hybrid may use the surviving side;
- enterprise fails closed for retrieval/provider/Qdrant failure;
- enterprise reranker failure may use already-authorized fusion order only;
- LLM failure returns a controlled provider error and never fabricates an answer.

### 4.5 Rate, concurrency and cost controls

- Query and conversation ID lengths are bounded in the schema.
- `top_k` is bounded by an API maximum and by `ENTERPRISE_MAX_TOP_K` in protected mode.
- Allowed modes are server-controlled.
- Overall concurrent query execution uses a bounded executor and semaphore.
- Per-user requests use a bounded in-memory fixed-window limiter after trusted identity
  resolution. Legacy development modes fall back to a content-free client-host key.
- A per-tenant budget protocol is injected; Phase 3 default is a no-op hook so a shared
  quota backend can replace it without changing endpoints.
- Context size and search-attempt limits remain enforced by existing core configuration.
- `API_MAX_OUTPUT_TOKENS` caps every completion call. Together with bounded search
  attempts, query/context size and provider retry count, this creates a finite
  per-request model-work envelope without accepting a client-controlled token budget.

### 4.6 Ingestion job boundary

`POST /v1/ingestion/jobs` accepts a relative local source identifier and `dry_run` only.
Tenant, submitter, classification, ACL groups, external-transfer permission and Qdrant
target come from trusted server configuration/identity.

Source resolution must:

- resolve under configured `API_INGESTION_SOURCE_ROOT`;
- reject absolute paths, traversal, symlink escape, hidden paths and unsupported suffixes;
- reject sources outside the configured boundary before a worker starts.

The Phase 3 job manager uses a bounded background executor and an atomic, owner-readable,
sanitized JSON state store. Supported state names are `submitted`, `running`, `succeeded`,
`failed`, `partially_succeeded` and `cancelled`. The required endpoints submit and read;
cancellation is a future additive operation. A process restart marks interrupted
`submitted`/`running` records failed with a sanitized recovery code. Multi-replica
coordination requires an external queue/state backend before scale-out.

The HTTP request cannot opt into corpus transfer. External embedding is enabled only by
the server-side `API_ALLOW_CORPUS_EMBEDDINGS=true` deployment setting. The present user
approval to reuse the existing key authorizes development/verification but does not
implicitly publish corpus data; provider-backed verification still uses explicit data
boundary controls.

### 4.7 Health and metrics

- `/health/live`: process event loop is serving; never touches providers.
- `/health/ready`: verifies application service, credential presence for LLM paths,
  trusted identity availability for protected default mode and protected retriever
  readiness. It returns only component/status codes, never raw exceptions.
- `/metrics`: minimal Prometheus text exposition with content-free request totals,
  error totals, in-flight gauge, breaker state and ingestion job counts. No labels may
  include query, user, tenant, document or source identifiers.

## 5. Versioned API Contract

### 5.1 Query

`POST /v1/query`

```json
{
  "query": "What is the remote work approval process?",
  "conversation_id": "conv-001",
  "retrieval": {
    "mode": "enterprise",
    "top_k": 6
  }
}
```

Successful response:

```json
{
  "request_id": "req-...",
  "trace_id": "...32-hex...",
  "conversation_id": "conv-001",
  "answer": "Remote work requires ... [Remote Work Policy]",
  "route": "kb_query",
  "citations": [
    {
      "title": "Remote Work Policy",
      "document_id": "hr-handbook",
      "document_version": "2026-07-01",
      "source_uri": "knowledge_base.txt"
    }
  ],
  "retrieval": {
    "mode": "enterprise",
    "attempts": 1,
    "fallback": null
  }
}
```

Citation entries are deduplicated deterministically. Enterprise responses use immutable
metadata from authorized hits; legacy development modes may have nullable document ID/
version while retaining title and source file.

### 5.2 Ingestion jobs

`POST /v1/ingestion/jobs`

```json
{
  "source": "knowledge_base.txt",
  "dry_run": true
}
```

Returns `202 Accepted` with job ID, trusted tenant, sanitized source identifier, status
and submission timestamp. `GET /v1/ingestion/jobs/{job_id}` returns the same envelope plus
start/end timestamps, counts, error code and config version when available.

### 5.3 Error model

```json
{
  "request_id": "req-...",
  "error": {
    "code": "RETRIEVAL_UNAVAILABLE",
    "message": "The knowledge retrieval service is temporarily unavailable.",
    "retryable": true
  }
}
```

HTTP exception handlers must sanitize request validation, authentication, rate limit,
timeout, circuit-open, provider, ingestion and unexpected failures. Stack traces,
provider bodies, prompts, snippets and credentials are forbidden.

## 6. Implementation Gates

Each gate begins with an impact check, changes one bounded concern and must pass its
focused verification before the next gate starts.

### Gate 0 — Baseline and immutable boundary

**Actions**

- Record current commit/status and frozen release tree digest.
- Confirm dependencies and Python version.
- Use the already completed read-only baseline; do not run live evaluation.

**Verification**

- Existing full unittest suite exits zero.
- No tracked file is modified before the plan is accepted as the execution baseline.

### Gate 1 — Application service extraction

**Actions**

- Add immutable application command/result contracts.
- Add graph invocation and streaming adapter.
- Add deterministic citation/fallback mapping.
- Move CLI and Streamlit low-level calls behind the service without changing UI output
  or CLI exit behavior.

**Impact**

- Presentation imports change; graph/retriever contracts do not.
- Streaming state must remain compatible with the existing Streamlit stage renderer.

**Verification**

- Application service unit tests for direct, grounded, not-found, enterprise metadata,
  identity propagation, stable citation ordering and fallback reporting.
- Existing CLI, graph, router, retriever, rewriter and guardrail tests pass.

### Gate 2 — API foundation and schemas (`P3-01`–`P3-05`)

**Actions**

- Pin FastAPI/Uvicorn/HTTPX-compatible runtime dependencies.
- Add application factory, lifespan and dependency container.
- Add strict versioned request/response schemas.
- Add request/trace middleware and central errors.
- Add liveness/readiness and trusted development identity dependency.

**Impact**

- FastAPI remains lazy from CLI/keyword import paths.
- OpenAPI becomes a public compatibility contract.
- Protected mode is unavailable through API without a trusted identity.

**Verification**

- OpenAPI paths/schema snapshot assertions.
- Request validation including oversize/blank/unknown fields.
- Identity spoofing fields rejected.
- Fixture disabled outside development.
- Health/readiness success and failure paths.
- Error response contains no raw exception data.

### Gate 3 — Runtime controls (`P3-06`–`P3-09`)

**Actions**

- Add typed fail-fast timeout/retry/rate/concurrency settings.
- Set component provider timeouts and bounded retries.
- Add bounded query executor, overall timeout and provider circuit breaker.
- Add per-user rate limiter and tenant budget protocol.
- Add a server-controlled completion-token cap.
- Add content-free runtime metrics.

**Impact**

- Timed-out thread work cannot be force-killed safely; component provider timeouts keep
  abandoned work bounded and the executor prevents unbounded accumulation.
- In-memory controls are single-process only.

**Verification**

- Overall timeout returns `504` with sanitized body.
- Retry policy classifies transient and non-transient failures correctly and respects
  the configured attempt bound.
- Circuit closed/open/half-open transitions are deterministic under a fake clock.
- Rate limiting is per principal and returns `429`.
- Concurrent requests never exceed configured worker capacity.
- Metrics contain no business identifiers or request content.

### Gate 4 — Background ingestion API (`P3-10`)

**Actions**

- Add immutable job command/status contracts and bounded manager.
- Persist sanitized job state atomically.
- Adapt existing `run_ingestion()` without changing its algorithm.
- Add submit/status endpoints and safe source resolver.

**Impact**

- Job state writes only under a configured cache directory.
- Ingestion mutates Qdrant only after a validated, trusted submission.
- Tests use injected fake workers/stores; no external API or live Qdrant call.

**Verification**

- Valid lifecycle: submitted -> running -> succeeded.
- Failure stores only code/summary, not raw exception/source body.
- Tenant and submitted-by always come from trusted identity.
- Absolute/traversal/symlink/hidden/unsupported source attempts are rejected.
- Duplicate/concurrent status reads are safe.
- External corpus transfer cannot be enabled by request JSON.

### Gate 5 — Container runtime (`P3-11`)

**Actions**

- Add minimal Python 3.11 API image with pinned dependencies.
- Create non-root runtime user, health check and no baked secrets.
- Add API service to Compose with explicit cache/model volumes and Qdrant dependency.
- Document read-only filesystem deployment mode and writable mount requirements.

**Impact**

- Local Qdrant service remains backward compatible.
- API ports bind to localhost by default for safe development.
- Container build may download Python/model dependencies; no live model warmup occurs at
  image build time.

**Verification**

- `docker compose config --quiet` passes.
- Dockerfile static assertions cover non-root user, no secret copy and health check.
- If Docker daemon is available, build/start/liveness and effective UID are verified;
  otherwise the unavailable runtime check is reported explicitly, not treated as proof.

### Gate 6 — Full regression and release evidence

**Actions**

- Run focused Phase 3 suite, full unittest discovery, keyword regression, Retriever
  contract, Phase 2 provider-free security suite, compile and Compose validation.
- Scan tracked diff for secrets, raw exception rendering and identity fields in bodies.
- Compare frozen release tree digest with Gate 0.
- Update README, `.env.example` and this plan completion record.

**Verification commands**

```bash
SEARCH_MODE=keyword venv/bin/python -m unittest tests.test_application_service -v
SEARCH_MODE=keyword venv/bin/python -m unittest tests.test_api_contract -v
SEARCH_MODE=keyword venv/bin/python -m unittest tests.test_api_runtime -v
SEARCH_MODE=keyword venv/bin/python -m unittest tests.test_api_ingestion_jobs -v
SEARCH_MODE=keyword venv/bin/python -m unittest discover -s tests -v
SEARCH_MODE=keyword venv/bin/python -m src.evaluation.regression
SEARCH_MODE=keyword venv/bin/python -m unittest tests.test_retriever_contract -v
SEARCH_MODE=keyword venv/bin/python -m src.evaluation.enterprise_phase2
venv/bin/python -m compileall -q src tests main.py app.py
docker compose config --quiet
```

No live OpenAI answer/retrieval evaluation or corpus embedding is required for the
deterministic Phase 3 contract gates. If a focused smoke test uses the existing Key, it
must be explicitly approved at the data boundary and its output must remain unpublished.

## 7. Planned File Changes

### New

- `src/application/__init__.py`
- `src/application/models.py`
- `src/application/service.py`
- `src/api/__init__.py`
- `src/api/app.py`
- `src/api/context.py`
- `src/api/dependencies.py`
- `src/api/errors.py`
- `src/api/jobs.py`
- `src/api/metrics.py`
- `src/api/runtime.py`
- `src/api/schemas.py`
- `tests/test_application_service.py`
- `tests/test_api_contract.py`
- `tests/test_api_runtime.py`
- `tests/test_api_ingestion_jobs.py`
- `Dockerfile`
- `.dockerignore`

### Modified

- `src/config.py`: typed Phase 3 settings only.
- `src/agents/__init__.py`, router/retriever/rewriter/reporter adapters: component timeout
  and bounded provider retry injection without prompt/behavior changes.
- `src/retrievers/dense.py`, `src/ingestion/embedder.py`: explicit provider transport
  timeout/retry ownership.
- `main.py`, `app.py`: use shared application service and sanitized errors.
- `requirements.txt`, `.env.example`, `docker-compose.yml`, `README.md`.

The exact module count may be reduced during implementation when two modules remain
clearer as one; this does not change the contracts or gates above.

## 8. Risk and Mitigation Register

| Risk | Impact | Mitigation / Gate |
|---|---|---|
| Identity spoofing through request JSON | Cross-tenant disclosure | `extra=forbid`, no identity fields in schema, dependency-only identity, negative tests |
| Client selects unprotected mode | ACL bypass | Server mode allowlist; secure default is enterprise only |
| Enterprise backend fails and global BM25 answers | Restricted-data disclosure | Preserve Phase 2 fail-closed factory; Phase 2 security suite blocks release |
| Timeout leaves thread running | Capacity exhaustion | Component transport timeouts + bounded executor/semaphore; document limit |
| Whole-graph retry duplicates spend | Unexpected cost/latency | Retry only provider adapters; never retry deterministic outcomes |
| Raw provider error leaks | Secret/query disclosure | Central content-free errors, no `str(exc)` in UI/API, sanitation tests |
| Arbitrary ingestion path | Local file disclosure | Root containment, suffix/hidden/symlink checks before worker submission |
| Request enables corpus transfer | Data-boundary violation | Server-only setting; request schema forbids the field |
| In-memory limiter/breaker across replicas | Inconsistent enforcement | One-replica Phase 3 boundary; shared backend required before scale-out |
| Local job state across replicas | Lost/duplicate jobs | Atomic single-process store; external queue/state required before replicas |
| Readiness calls expensive providers | Startup storm | Content-free local/config checks and cached retriever readiness; no live LLM probe |
| API dependency breaks CLI imports | Offline regression | Lazy FastAPI imports and existing keyword/full regression gates |
| Frozen evidence changes | Invalid approval trail | Before/after release-tree digest and git diff check |

## 9. Rollout and Rollback

### Rollout

1. Keep CLI/Streamlit operational through the shared service.
2. Start API on localhost with `API_ALLOWED_SEARCH_MODES=enterprise` and a development
   identity fixture only in the local environment.
3. Verify health/readiness and contract tests.
4. Submit only dry-run ingestion through API until Qdrant and data-boundary settings are
   explicitly confirmed.
5. Before staging/production, Phase 5 OIDC work must replace the development fixture.

### Rollback

- Stop/remove only the API service; CLI and Streamlit continue through the same core.
- Revert Phase 3 additive files/config without storage migration.
- Qdrant schema/data are unchanged by query API rollout.
- Any ingestion job already committed follows existing idempotent Phase 1 semantics;
  rerunning unchanged content makes zero embedding calls.
- Runtime can return to the approved Track A profile or Phase 2 `enterprise` CLI path.

## 10. Exit Criteria

Phase 3 is complete only when all conditions hold:

1. FastAPI service exposes every endpoint in Section 15.3 of the roadmap.
2. OpenAPI schema and structured error model are tested.
3. UI and CLI use the same application service as FastAPI.
4. Identity/tenant/ACL cannot enter through untrusted JSON.
5. Enterprise retrieval remains pre-filtered and fail closed.
6. Request/trace IDs are returned on success and error.
7. Query length, `top_k`, concurrent work, overall timeout and per-principal rate are
   bounded.
8. Provider failure does not crash the process or expose raw error details.
9. Retry and circuit transitions pass deterministic tests.
10. Ingestion submission/status works as a background job and persists sanitized state.
11. API container is configured non-root, contains no secret and has a health check.
12. Full unit/regression/contract/security/compile/Compose gates pass.
13. Track A frozen artifact digest is unchanged.
14. README and `.env.example` state security and scale limitations accurately.

## 11. Completion Record

**Implemented:** 2026-08-22
**Implementation result:** `COMPLETE`
**Release verification result:** `PASS` — local Docker build, effective identity and
live health gates were verified on 2026-08-22. Target-environment production approval
remains a separate Phase 5 gate.

### 11.1 Gate Results

| Gate | Result | Verified evidence |
|---|---|---|
| Gate 0 — baseline and impact | PASS | Track A release tree digest recorded before work; Phase 1/2 contracts and existing tests reviewed; no frozen file modified |
| Gate 1 — application seam | PASS | CLI, Streamlit and FastAPI use `RagApplicationService`; presentation-boundary test rejects direct graph/retriever imports |
| Gate 2 — API contract | PASS | Versioned endpoints, strict OpenAPI schemas, trusted identity injection, spoof rejection, sanitized errors, liveness/readiness and W3C trace validation covered offline |
| Gate 3 — runtime controls | PASS | Component/overall timeouts, bounded retries, output-token cap, real-worker capacity, rate limiting, tenant-budget seam and closed/open/half-open circuit transitions covered deterministically |
| Gate 4 — ingestion jobs | PASS | Safe source boundary, trusted tenant/submitter, bounded queue, atomic `0700` directory/`0600` files, lifecycle/restart recovery and sanitized failures covered offline |
| Gate 5 — container | PASS | Image `sha256:38a562b39df492f45ea51db2d706e16c001a214df42c60b04b311ac9d6953ea0` built; configured and effective UID/GID are `10001:10001`; API/Qdrant became healthy; live and ready endpoints returned HTTP 200 |
| Gate 6 — release evidence | PASS | Full suite, regression, Phase 2 security suite, compilation, dependency and integrity checks pass |

### 11.2 Final Verification Evidence

```text
SEARCH_MODE=keyword venv/bin/python -m unittest discover -s tests
Ran 368 tests in 6.157s
OK (skipped=1)

SEARCH_MODE=keyword venv/bin/python -m src.evaluation.regression
15 cases; exact_match=100.0%; macro_precision=100.0%; macro_recall=100.0%

SEARCH_MODE=keyword venv/bin/python -m src.evaluation.enterprise_phase2
55 cases; cross_tenant_leakage=0; acl_leakage=0
enterprise recall/MRR/nDCG/not-found precision=1.0

venv/bin/python -m compileall -q src tests main.py app.py
PASS

docker compose config --quiet
PASS

venv/bin/python -m pip check
No broken requirements found.
```

The single skipped test is the existing opt-in live Qdrant server integration test. The
provider-free Phase 2 suite still records its representative live-environment benchmark
as pending; that pre-existing evidence gap is not represented as live proof here.

### 11.3 Runtime Smoke Evidence

Uvicorn was started on `127.0.0.1:8765` through the application factory. Both endpoints
returned HTTP 200:

```text
/health/live  -> status=ok, process=serving
/health/ready -> status=ok, application=ready, credential=configured,
                 identity=not_required, retrieval=ready
```

The existing Key was reused only for credential-presence readiness verification. No
query, snippet, corpus, answer or embedding was sent to OpenAI during Phase 3
verification. The smoke-test process was stopped and the port was confirmed closed.

### 11.4 Integrity and Remaining Production Actions

- Track A frozen release digest after implementation:
  `b9b54b2853b32b8b4b501b3cee32a4c9de3bfb9622d7bb8fc28d7945f3bfb724`
  — identical to Gate 0.
- Protected enterprise behavior remains fail closed; the Phase 2 security suite reports
  zero cross-tenant and ACL leakage.
- Phase 5 OIDC, shared multi-replica limiter/job state, secrets manager, TLS and full
  observability remain intentional later-phase scope, not hidden Phase 3 completion.
- Local Docker evidence is recorded in Section 13. Every target environment must repeat
  the build or immutable-image verification, effective identity and live health checks;
  local Docker Desktop evidence does not replace the Phase 5 deployment approval.

```bash
docker compose build api
docker compose up -d api
curl --fail http://127.0.0.1:8000/health/live
docker compose exec -T api id -u
docker compose down
```

Expected UID is `10001`. Do not run `docker compose down` during a live verification
window unless the service owner explicitly requests teardown.

## 12. Independent Re-verification (2026-08-22)

Gap-closure review บน commit baseline
`c63667177928024fd015cef672e9c13601c826c5` ตรวจ Phase 3 ซ้ำโดยไม่เปลี่ยน
runtime contract:

- application/API/runtime/ingestion/container focused tests: 53/53 passed
- `/health/live`: HTTP 200; `/openapi.json`: HTTP 200 และมี versioned/operational
  paths ครบ; `/health/ready`: HTTP 503 แบบ fail closed ภายใต้ local config ปัจจุบัน
- `docker compose config --quiet`: passed
- Docker image build, effective UID และ live container health: `Not Verifiable`
  เพราะ Docker API socket ปฏิเสธการเชื่อมต่อ

ดังนั้น repository implementation ของ Phase 3 ยังคงผ่าน แต่ Gate 5 live-container
evidence ยังเป็น conditional ห้ามนับ static Dockerfile/Compose tests แทนผลรันจริง

สถานะข้างต้นเป็นหลักฐานก่อน Docker daemon พร้อม และถูก supersede ด้วย live evidence
ใน Section 13 โดยไม่ลบ historical record

## 13. Live Docker Verification (2026-08-22)

Docker Desktop 29.6.1 was used to close the local runtime gate:

- `docker compose build api`: passed; image ID
  `sha256:38a562b39df492f45ea51db2d706e16c001a214df42c60b04b311ac9d6953ea0`,
  configured user `10001:10001`
- `docker compose up -d qdrant api`: both services healthy
- effective container UID/GID: `10001:10001`
- `/health/live`: HTTP 200, `process=serving`
- `/health/ready`: HTTP 200, application/credential/identity/retrieval all ready

The first live start exposed PyThaiNLP attempting to create `/home/app` on the
read-only root filesystem. The image now sets `PYTHAINLP_DATA` to the existing
writable `/app/.cache/pythainlp` boundary and enables offline mode; a static
container regression test pins this contract. Readiness used a command-local,
development-only identity fixture. No query, corpus, snippet, answer, embedding or
provider request was used.

The local image size is 3,256,160,016 bytes because the shared dependency set includes
Streamlit, sentence-transformers and Linux Torch accelerator libraries. This is a
high-priority image-optimization backlog, not a failed runtime gate.
