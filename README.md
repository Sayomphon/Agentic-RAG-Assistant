# Agentic RAG System (LangGraph + OpenAI)

An **agentic RAG pipeline** on LangGraph that makes three decisions per query:
a **Router** decides whether the question needs the knowledge base at all
(small talk never touches it); a **Data Retriever** — structurally forced
through a search tool — retrieves evidence, and when a search comes back empty
a **Query Rewriter** reformulates the query (same intent, different wording)
and retries, up to `MAX_SEARCH_ATTEMPTS`; a **Report Generator** synthesizes a
grounded answer from the retrieved snippets only, falling back to a
deterministic not-found sentence when nothing clears the relevance gates.
Retrieval runs in **keyword** (BM25), **semantic** (local NumPy embeddings),
**hybrid** (local rank fusion), opt-in **qdrant** dense mode, or protected
**enterprise** mode — behind one `Retriever`
protocol, so the agents, tool, and graph never change when the strategy does.
A CLI, Streamlit UI, and versioned FastAPI service use the same application
service and compiled graph.

## Architecture

```mermaid
flowchart TB
    CLI["main.py — CLI<br/>staged text output"]
    UI["app.py — Streamlit UI<br/>live mode switch, per-stage telemetry"]
    API["FastAPI — /v1<br/>trusted identity + runtime controls"]
    CLI & UI & API --> APP["shared RAG application service"]
    APP -->|"build_graph()"| BG

    subgraph BG["LangGraph pipeline — shared core, both entry points call it"]
      direction TB
      Q[User Query] --> RT["Router<br/>classify: kb_query / direct (fail-safe → kb_query)"]
      RT -->|"direct — small talk only"| DIR["Direct Responder<br/>short reply, no retrieval, no facts"]
      RT -->|kb_query| R["Data Retriever Agent<br/>forced tool call (tool_choice=required)"]
      R -->|"snippets found, or attempts = MAX"| GEN["Report Generator Agent<br/>synthesizes from snippets only"]
      R -->|"empty & attempts < MAX"| RW["Query Rewriter<br/>new wording, same intent"]
      RW --> R
      GEN --> OUT["Grounded answer<br/>or deterministic not-found"]
      DIR --> OUT
    end

    R -->|"search_knowledge_base.invoke()<br/>query from LLM · top_k/mode injected"| T["custom tool<br/>search_knowledge_base"]
    T --> F{{"get_retriever(mode)"}}
    F --> K["keyword · BM25<br/>title boost + term/score gates"]
    F --> S["semantic · embeddings<br/>cosine ≥ MIN_COSINE, cached"]
    F --> H["hybrid · candidate expansion + RRF<br/>local reranker + context builder"]
    H -. "reuses both indexes" .-> K
    H -.-> S
    K & S & H --> KB[("knowledge_base.txt<br/>54 sections")]
    T -. "ranked, gated snippets" .-> R
```

**Orchestration pattern — handoff through shared state, with conditional
edges.** The data flow is a `TypedDict` whose three required fields are the
core contract:

```python
class PipelineState(TypedDict):
    query: str            # user question (input)
    snippets: list[str]   # Data Retriever output -> handoff to the Generator
    report: str           # final answer (Generator or Direct Responder)
    # + NotRequired fields: route, search_attempts, rewritten_query,
    #   search_mode, top_k, search_query, hits
```

The graph is `START -> router -> (direct_responder | data_retriever)`; after
each retrieval attempt a conditional edge sends the state to the generator
(snippets found, or the attempt budget is spent) or to the rewriter, which
loops back to the retriever. Two properties are guaranteed structurally: the
loop is bounded (`search_attempts` grows on *every* pass, including the
fail-closed one, and the edge condition checks it against
`MAX_SEARCH_ATTEMPTS`), and retry attempts use the rewriter's query verbatim —
the retriever's own LLM call and its English-copy heuristic are bypassed, so a
rewrite can never be silently overridden back to the original wording.

## Project Structure

```
├── main.py                   # CLI entry point: staged output per query
├── app.py                    # Streamlit UI (presentation layer only)
├── Dockerfile                # non-root FastAPI runtime image
├── docker-compose.yml        # API/Qdrant + opt-in local observability profile
├── config/                   # Collector, Prometheus, Tempo, Grafana provisioning
├── deploy/                   # production Compose + Kubernetes safe references
├── scripts/                  # frozen-release and tracked-secret verification
├── .github/workflows/        # pinned quality/security CI
├── .streamlit/config.toml    # UI theme tokens (colours, radius, fonts)
├── knowledge_base.txt        # the knowledge base: 54 handbook sections
├── requirements.txt          # pinned dependencies
├── artifacts/
│   ├── evaluation/legacy/    # pre-Track-A benchmark and sample reports
│   └── releases/track-a-v1.0.0/ # immutable Track A release evidence
├── docs/plans/track-a/       # historical Track A execution plans
└── src/
    ├── config.py             # every tunable, each overridable via env var
    ├── application/          # shared command/result/service boundary
    ├── api/                  # FastAPI, OIDC boundary, jobs and runtime controls
    ├── observability/        # content-free tracing, redaction and JSON logging
    ├── graph.py              # PipelineState + StateGraph wiring
    ├── tools/retrieval.py    # search_knowledge_base tool + search_scored
    ├── retrievers/
    │   ├── base.py           # Chunk, ScoredChunk, Retriever protocol, load_chunks
    │   ├── keyword.py        # title-aware BM25 + lexical gates
    │   ├── dense.py          # OpenAI embeddings + content-addressed disk cache
    │   ├── hybrid.py         # candidate expansion + rank fusion
    │   ├── qdrant.py         # tenant/lifecycle-filtered shared vector backend
    │   ├── reranker.py       # lazy local multilingual cross-encoder + fallback
    │   ├── context.py        # dedup, diversity, and strict context budget
    │   └── factory.py        # get_retriever(mode): cached, lazy, keyword-fallback
    ├── ingestion/            # deterministic source → incremental Qdrant pipeline
    ├── operations/           # bounded load and Qdrant snapshot tooling
    ├── security/             # identity, OIDC, secrets, policy and content scanning
    ├── agents/               # router, retriever, query rewriter, reporter nodes
    └── evaluation/           # versioned regression, security and continuous gates
```

## Setup & Run

Requires **Python 3.11+** and an OpenAI API key.

```bash
git clone https://github.com/Sayomphon/Agentic-RAG-Assistant.git
cd Agentic-RAG-Assistant
python3.11 -m venv venv && source venv/bin/activate   # Windows: venv\Scripts\activate
pip install -r requirements.txt
cp .env.example .env                                  # then put your OPENAI_API_KEY in .env
```

Runtime code defaults to the offline-safe `keyword_safe` retrieval profile.
Copying `.env.example` explicitly activates
`RETRIEVAL_PROFILE=track_a_balanced_v2`, whose mode is `hybrid`. Individual
environment variables override the named profile; a trusted per-request UI
`search_mode`/`top_k` override has highest priority:

```text
trusted request override > explicit env var > named profile > code fallback
```

Set `SEARCH_MODE=keyword|semantic|hybrid` only when an individual override is
required. The protected `enterprise` mode has additional identity and Qdrant
requirements documented below. **CLI** — single query or interactive:

```bash
python main.py "What is the policy on international travel?"
python main.py                    # interactive; empty line or 'exit' to quit
```

A provider failure (timeout, bad credential, rate limit, 5xx) prints one
actionable line on stderr and exits non-zero — no traceback, no request body,
so a failed run is distinguishable from a not-found answer in scripts. Set
`AGENTIC_RAG_DEBUG=1` to re-raise the original exception instead. The
interactive loop reports the same line but stays open: the next query is the
retry.

**Web UI** — same graph, with a live mode switch that overrides `SEARCH_MODE`
per query:

```bash
streamlit run app.py              # http://localhost:8501
```

**Versioned API** — protected `enterprise` mode is allowlisted by default:

```bash
venv/bin/uvicorn src.api.app:create_app --factory \
  --host 127.0.0.1 --port 8000 --no-server-header
```

The API needs the server-side development identity fixture shown in the Phase 2
section. `GET /health/live` is provider-free; `GET /health/ready` checks the
credential, protected identity, and default retrieval runtime without sending a
model prompt. OpenAPI is available at `http://127.0.0.1:8000/docs` only in the
development environment.

**Retrieval-only checks** (no LLM; keyword mode needs no API key):

```bash
python -m src.tools.retrieval       # sanity check on sample queries
python -m src.evaluation.regression # exact-match regression suite (exit 1 on regression)
python -m src.evaluation.run_eval   # comparative benchmark; see artifacts/evaluation/legacy/
python -m unittest discover -v
```

## Enterprise Track — Phase 1 Data & Vector Foundation

Phase 1 adds a version-pinned Qdrant service and an idempotent ingestion
pipeline without changing the approved Track A default answer path. Qdrant is
bound to localhost for development; the Compose service persists its storage
in a named volume and uses the unprivileged image.

```bash
docker compose up -d qdrant
docker compose ps
```

Inspect the deterministic incremental diff without creating a collection,
embedding content, upserting, or deleting anything:

```bash
venv/bin/python -m src.ingestion.pipeline dry-run \
  --source knowledge_base.txt \
  --tenant siam-innovate
```

Initial ingestion sends only titled chunk content to the configured OpenAI
Embeddings project and therefore requires an explicit data-boundary flag:

```bash
venv/bin/python -m src.ingestion.pipeline ingest \
  --source knowledge_base.txt \
  --tenant siam-innovate \
  --allow-corpus-embeddings
```

If an exact content-addressed Track A corpus cache already exists, initial
ingestion can reuse it without transferring corpus content or making a paid
API call:

```bash
venv/bin/python -m src.ingestion.pipeline ingest \
  --source knowledge_base.txt \
  --tenant siam-innovate \
  --reuse-local-corpus-cache
```

Cache reuse is exact-text and fail-closed: changed content that is not in the
cache is never assigned a stale vector.

Re-running the same command classifies every unchanged chunk as `skipped` and
makes zero embedding API calls. Changed chunks alone are re-embedded; removed
chunks are tombstoned by default. Sanitized owner-readable job reports are
written under `.cache/ingestion/jobs/` and contain counts and hashes, never
document bodies, vectors, prompts, queries, credentials, or raw provider
responses. Reports also record total ingestion and Qdrant upsert latency;
`QdrantRetriever` exposes the latest query-embedding and vector-search latency
as additive telemetry properties.

After ingestion, exercise the new backend explicitly while retaining the
existing modes and local aliases:

```bash
SEARCH_MODE=qdrant venv/bin/python main.py "What is the remote work policy?"
# Programmatic aliases: semantic_local and hybrid_local
```

The Phase 1 `qdrant` mode still degrades to the existing shared BM25 Retriever
and is therefore not an authorization boundary. Phase 1 stores and indexes
classification/ACL metadata; use the protected Phase 2 `enterprise` mode below
when identity-derived authorization is required. Do not treat the development
tenant setting as production authentication.

## Enterprise Track — Phase 2 Retrieval Quality & Access Control

Phase 2 adds the opt-in `enterprise` mode. It accepts an immutable trusted
identity, constructs tenant/classification/ACL/lifecycle/effective-time filters,
and applies the same Qdrant filter before both lexical and dense candidate
creation. Results are fused deterministically by stable `chunk_id`, retain raw
BM25/dense ranks and scores plus document-version provenance, and then use the
existing multilingual reranker and context/answer guardrails.

Protected mode deliberately has no global BM25 fallback. Missing identity,
Qdrant/embedding failure, invalid payload, or an over-bound lexical corpus
returns zero evidence; the ordinary deterministic not-found response does not
disclose whether a restricted document exists. A reranker failure may fall
back only to the already-authorized fusion order.

For a local POC, configure the clearly scoped application identity and then
select the mode:

```bash
export ENTERPRISE_POC_USER_ID=employee-001
export ENTERPRISE_POC_TENANT_ID=siam-innovate
export ENTERPRISE_POC_ACL_GROUPS=employee
export ENTERPRISE_POC_ALLOWED_CLASSIFICATIONS=public,internal
export SEARCH_MODE=enterprise
venv/bin/python main.py "What is the remote work policy?"
```

These environment values are a trusted lab fixture, not authentication. Never
use one shared static identity in a multi-user deployment. Phase 3 injects this
fixture through a server-side dependency and rejects identity fields in request
JSON. Phase 5 adds signed OIDC token validation and server-owned allowlist mapping
before constructing `IdentityContext`; staging and production require that mode.

The Phase 2 lexical path uses paginated, authorization-filtered Qdrant payloads
to build a request-local BM25 pool. This is safe and simple for the current
small single-replica lab, but it is O(N authorized chunks). Before production
scale-out, replace it with shared sparse retrieval or a versioned,
tenant-partitioned authorization-aware index and rerun the leakage/quality
suite. The detailed implementation and gate plan is in
[`PHASE_2_RETRIEVAL_QUALITY_ACCESS_CONTROL_PLAN.md`](docs/plans/enterprise/PHASE_2_RETRIEVAL_QUALITY_ACCESS_CONTROL_PLAN.md).

Run the provider-free Phase 2 security/quality suite with:

```bash
venv/bin/python -m src.evaluation.enterprise_phase2
venv/bin/python -m unittest tests.test_enterprise_phase2_evaluation -v
```

The aggregate evidence is published in
[`enterprise_phase2_security_v1.md`](artifacts/evaluation/enterprise_phase2_security_v1.md).
Synthetic latency must not be used for production sizing.

The protected Hybrid path has its own measured dense-candidate gate:
`ENTERPRISE_DENSE_MIN_SCORE=0.20`. Phase 1's dense-only `qdrant` mode retains
the stricter `QDRANT_MIN_SCORE=0.38`; sharing that value reduced direct Thai
recall to 0.10 before fusion/reranking. The separate Hybrid gate restored the
frozen Track A non-regression floor without weakening the Phase 1 mode.

After Phase 1 ingestion, run the real-model project-corpus gate only with
explicit query-transfer approval:

```bash
RETRIEVAL_PROFILE=track_a_balanced_v2 \
SEARCH_MODE=enterprise \
RERANKER_LOCAL_FILES_ONLY=true \
venv/bin/python -m src.evaluation.enterprise_phase2_representative \
  --allow-query-embeddings \
  --qdrant-url http://127.0.0.1:6333 \
  --collection enterprise_kb_v1 \
  --tenant siam-innovate \
  --classification internal \
  --acl-group employee \
  --top-k 6
```

On the frozen 40-case, 54-section project identity, the server-backed protected
path improved Recall@6 from 0.639 to 0.900, MRR from 0.650 to 0.900, and
not-found discipline from 0.300 to 0.800. English/mixed recall were 1.000,
Thai recall was 0.700, citation-header validity was 1.000, and provider and
reranker fallback counts were zero. Aggregate evidence and the exact
acceptance boundary are in
[`enterprise_phase2_project_corpus_v1.md`](artifacts/evaluation/enterprise_phase2_project_corpus_v1.md).
An anonymized enterprise corpus/query distribution and owner thresholds remain
required for business acceptance and production sizing.

The two evaluation harnesses have deliberately distinct roles: the
**regression suite** (`regression.py`, 15 exact-match cases) pins the exact
section set every golden query must return in the default keyword mode and
runs inside `unittest`, so any retrieval change that silently reorders or
drops evidence fails CI-style; the **comparative benchmark** (`run_eval.py`,
a separate 15-query set with per-category metrics) measures all three modes
side by side to justify mode selection. One guards against going backwards;
the other measures which direction is forward.

## Enterprise Track — Phase 3 API & Production Runtime

Phase 3 adds a FastAPI application factory and a shared application-service
boundary used by API, CLI, and Streamlit. The API contract exposes:

```text
POST /v1/query
POST /v1/feedback
POST /v1/ingestion/jobs
GET  /v1/ingestion/jobs/{job_id}
GET  /health/live
GET  /health/ready
GET  /metrics
```

Query bodies are strict (`extra=forbid`): clients may send a query,
conversation correlation ID, allowlisted retrieval mode, and bounded `top_k`.
They cannot submit identity, tenant, ACL, classification, or transfer approval.
In protected mode those values come only from the trusted dependency. Every
response carries a server-generated request ID and a validated/generated trace
ID; errors use a stable content-free envelope and never include stack traces,
prompts, snippets, credentials, or raw provider responses.

Runtime controls include separate component/provider timeouts, bounded
transient retries, an overall request timeout, bounded worker concurrency,
per-call completion tokens, per-principal in-memory rate limiting, a
tenant-budget hook, and a provider circuit breaker. Existing retrieval
degradation remains authoritative:
unprotected semantic/Qdrant modes may fall back to BM25, while `enterprise`
continues to fail closed and can fall back only from reranking to already
authorized fusion order.

The ingestion endpoint accepts only a relative `.txt` file/directory beneath
`API_INGESTION_SOURCE_ROOT`. Jobs run in a bounded executor and persist atomic
owner-readable sanitized state under `API_INGESTION_JOB_DIR`. Tenant and
submitter come from trusted identity. `API_ALLOW_CORPUS_EMBEDDINGS` is a
server-side deployment decision; request JSON cannot enable external corpus
transfer. Submission defaults to `dry_run=true`.

Example:

```bash
curl --fail-with-body http://127.0.0.1:8000/v1/query \
  -H 'Content-Type: application/json' \
  -d '{"query":"What is the remote work policy?","retrieval":{"mode":"enterprise","top_k":6}}'

curl --fail-with-body http://127.0.0.1:8000/v1/ingestion/jobs \
  -H 'Content-Type: application/json' \
  -d '{"source":"knowledge_base.txt","dry_run":true}'
```

Containerized local runtime:

```bash
docker compose up --build api
curl --fail http://127.0.0.1:8000/health/live
```

The image runs as UID/GID `10001`, uses a read-only root filesystem, routes PyThaiNLP
runtime data to the writable `/app/.cache/pythainlp` volume in offline mode, drops all
Linux capabilities, mounts only the API cache as writable storage, contains no
`.env`, and binds the host port to localhost. This is a single-replica Phase 3
runtime: rate/circuit/job state is process-local, and Phase 2 authorized lexical
retrieval remains O(N authorized chunks). Before horizontal scale or real
enterprise deployment, use shared limiter/job/feedback state and a sparse index,
then close the Phase 4 live-observability and Phase 5 environment/owner gates below.

Implementation, verification gates, rollback, and known limits are recorded in
[`PHASE_3_API_PRODUCTION_RUNTIME_PLAN.md`](docs/plans/enterprise/PHASE_3_API_PRODUCTION_RUNTIME_PLAN.md).

## Enterprise Track — Phase 4 Observability & Continuous Evaluation

Phase 4 adds manual, content-free OpenTelemetry tracing around the HTTP request,
query worker, LangGraph nodes, protected retrieval components, context builder,
and ingestion. Valid W3C `traceparent` values are continued across the bounded
worker thread; invalid parents are replaced. Instrumentation uses a finite
attribute allowlist and never exports raw query, prompt, answer, snippet,
document body, user, tenant, ACL, conversation, credential, provider body, or
traceback. `OTEL_CAPTURE_CONTENT=true` fails at startup. Tracing and structured
JSON logging are disabled by default, so the offline keyword path starts no
exporter or telemetry background thread.

`GET /metrics` preserves every Phase 3 counter and adds bounded Prometheus
counters/histograms for query outcomes and latency, retrieval components,
reranker fallback, guardrails, provider token cost proxy, security events, and
ingestion. Metric names, label names, label values, and buckets are declared in
code; tenant/user/query/document values cannot become labels.

Start the local lab stack only when needed:

```bash
OTEL_ENABLED=true docker compose --profile observability up -d --build
docker compose ps
```

The profile pins OpenTelemetry Collector, Prometheus, Tempo, and Grafana and
binds their host ports to localhost. Grafana is available at
`http://127.0.0.1:3000` with four provisioned dashboards: Service Health,
Retrieval Quality Proxy, Cost, and Ingestion. This profile is development
evidence, not a production SLO or security deployment; Phase 5 adds repository
controls for TLS boundaries, OIDC, secret management and supply-chain digest policy,
while live verification and shared state remain deployment gates.

The provider-free continuous gate composes the immutable 40-case Track A set,
the immutable 55-case Phase 2 security set, and a new 25-case Phase 4 extension:

```bash
SEARCH_MODE=keyword venv/bin/python -m src.evaluation.continuous
```

The 120-case catalog validates global ID/query uniqueness and Thai/mixed,
negative, multi-section, access-denied, temporal/deleted, adversarial, and
cross-tenant coverage. Published JSON/Markdown is aggregate-only. The command
returns non-zero on Recall/MRR/nDCG/precision/not-found/citation, ACL,
cross-tenant, or prompt-injection-guard regression. To write a versioned
evidence pair once:

```bash
SEARCH_MODE=keyword venv/bin/python -m src.evaluation.continuous \
  --output-dir .cache/evaluation/phase4-v2
```

The reviewed provider-free v2 result is archived as
[`enterprise_phase4_continuous_v2.md`](artifacts/evaluation/enterprise_phase4_continuous_v2.md).
The writer refuses overwrite. Provider/model-based evaluation remains a
separate explicit workflow and must use the existing query/answer/snippet
data-boundary approval flags; the presence of `OPENAI_API_KEY` never enables it.

Feedback is also opt-in (`API_FEEDBACK_ENABLED=true`). A successful query
registers its trace to a one-way principal hash in process memory. The client
can then submit one bounded, content-free rating/reason event; route and mode
come from the server-side query result, not the client:

```bash
curl --fail-with-body http://127.0.0.1:8000/v1/feedback \
  -H 'Content-Type: application/json' \
  -d '{"trace_id":"<32-lowercase-hex>","rating":"negative","reason_code":"incomplete"}'
```

Records are atomic, mode `0600`, age/count bounded, and contain no query,
answer, snippet, free text, user, tenant, ACL, or principal hash. Ownership is
single-replica/in-memory and therefore fails closed after restart. Human triage
reviews aggregate reason trends and the content-free trace, reproduces the issue
under separately approved access, creates an anonymized or synthetic candidate,
and obtains Domain/Product review before creating a new dataset version and
manifest. Feedback never mutates a golden dataset automatically.

Implementation gates, rollback, exact versions, and remaining conditional live
stack proof are recorded in
[`PHASE_4_OBSERVABILITY_CONTINUOUS_EVALUATION_PLAN.md`](docs/plans/enterprise/PHASE_4_OBSERVABILITY_CONTINUOUS_EVALUATION_PLAN.md).

## Enterprise Track — Phase 5 Enterprise Hardening

Phase 5 repository implementation is complete with production environment gates
still open. It preserves the Retriever/LangGraph contracts and adds:

- OIDC signature/issuer/audience/time validation, explicit tenant/group/role mapping
  and ingestion RBAC; protected staging/production cannot use the POC identity
- `NAME` XOR `NAME_FILE` secret loading, private production network references,
  trusted-host validation and deterministic HTTP security headers
- prompt-injection screening before embedding/Qdrant side effects, with content-free
  finding codes and configurable `audit|block|off` policy
- bounded Qdrant snapshot/checksum/guarded-restore and aggregate-only HTTP load tools
- digest-pinned container inputs, pinned security CI, tracked-secret/frozen-release
  checks, dependency audit, image build/live-smoke, CycloneDX SBOM and Trivy reporting
- PDPA/governance, threat model, DR, service-account and blue-green/rollback controls

Useful provider-free commands:

```bash
venv/bin/python -m unittest tests.test_oidc_identity -v
venv/bin/python -m unittest tests.test_prompt_injection_security -v
venv/bin/python -m unittest tests.test_qdrant_snapshots -v
venv/bin/python scripts/security_scan.py
venv/bin/python scripts/verify_frozen_release.py
venv/bin/python -m src.operations.release_readiness
# Expected to exit 1 until every production gate has approved evidence:
venv/bin/python -m src.operations.release_readiness --require-ready
```

Production approval remains blocked until the real IdP/KMS/TLS/network, Phase 4
model/Human evaluation and representative SLO gates, encrypted restore drill with
approved RPO/RTO, representative load/rollback evidence, zero unresolved Critical
image vulnerabilities and signed-image admission pass. The local 2026-08-24 Trivy
run found 5 Critical and 29 High findings, all without a fixed version in the
current package/base-image set; no finding is suppressed. See the
[`Phase 5 plan`](docs/plans/enterprise/PHASE_5_ENTERPRISE_HARDENING_PLAN.md) and
[`Phase 5 gap-closure plan`](docs/plans/enterprise/PHASE_5_GAP_CLOSURE_PLAN.md), and
[`machine-readable readiness record`](docs/operations/PHASE5_RELEASE_READINESS.json).

### Track A — Step 2 quality path

Hybrid mode retrieves `CANDIDATE_K` candidates from each retrieval side,
fuses them, and reranks the combined pool locally with the pinned multilingual
`BAAI/bge-reranker-v2-m3` revision. If the primary model cannot load, times
out, is busy, exhausts memory, or returns invalid scores, the runtime tries the
independently pinned `BAAI/bge-reranker-base` secondary model. If both models
fail, the production-default `RERANKER_FAILURE_POLICY=fail_closed` returns no
evidence, so the generator produces its deterministic not-found response.
`fusion_order` is an explicit lab/debug policy only; `conservative` also
fails closed unless a reviewed deterministic gate is installed.

Both models load lazily, remote model code is disabled
(`trust_remote_code=False`), inference is serialized to bound RAM, and weights
are stored in separate `.cache/reranker` and `.cache/reranker-fallback`
directories. Telemetry records only stable reason codes and model identifiers;
raw queries, candidate bodies, and raw exception details are never logged.
The smaller secondary model is MIT-licensed, uses unbounded relevance logits,
and therefore has its own `RERANKER_FALLBACK_MIN_SCORE` rather than silently
reusing the primary threshold.

Before serving hybrid traffic in a fresh environment, prefetch and validate
both pinned snapshots without sending any knowledge-base content:

```bash
python -m src.retrievers.reranker
```

The Step 3 measurement below set `RERANKER_MIN_SCORE=0.01`; candidates below
the threshold are rejected before generation. The secondary threshold is
configured separately because model score scales are not interchangeable.
Set either threshold to `off` only for an explicit lab experiment.
Semantic-only mode keeps the conservative
`MIN_COSINE=0.38`, while hybrid mode uses the separately measured
`HYBRID_MIN_COSINE=0.20` behind the reranker gate. This separation prevents a
Thai-recall improvement in hybrid mode from silently weakening semantic-only
not-found behaviour. Thai-only queries still use the Retriever Agent's English
translation for the current English-only handbook, while BM25 itself safely
tokenizes Thai and mixed-script corpora with PyThaiNLP.

### Current approved Track A release

Track A closure v3 is `APPROVE` as of 2026-08-06. The approved runtime profile
is [`track_a_balanced_v2`](src/evaluation/configs/track_a_balanced_v2.json),
using Hybrid retrieval, `CANDIDATE_K=10`, `TOP_K=6`, a 128-token Primary
reranker limit, bounded answer repair, and fail-closed Primary/Secondary
policies. The checked-in `.env.example` activates this profile for new local
environments. Existing `.env` files keep their explicit values; activate the
approved profile and verify that no per-setting override causes drift:

```bash
export RETRIEVAL_PROFILE=track_a_balanced_v2
export SEARCH_MODE=hybrid
venv/bin/python -m src.evaluation.verify_track_a_runtime
```

The provider-free verifier checks only allowlisted non-secret settings and the
approved profile SHA-256. It exits non-zero when the profile ID, tuned values,
model revisions, failure policy, or Secondary policy differs from the Track A
closure evidence; it never edits `.env` or calls an external provider.

R3 v5 evaluated all 40 frozen cases. The A5 pipeline reached 90.0% Recall@6,
0.900 MRR, 80.0% not-found discipline, and 70.0% Thai recall. Final answers
passed 100% citation validity and coverage, 100% faithfulness, 5.00/5
relevance, and zero unsupported high-risk claims. The selected Candidate 10
recorded warm retrieval p95 of 2,726.5 ms, Primary reranker p95 of 849.1 ms,
and peak RSS of 2,213.7 MiB. These figures come from the versioned
[`ablation`](artifacts/releases/track-a-v1.0.0/track_a_ablation_results_v5.md),
[`answer`](artifacts/releases/track-a-v1.0.0/track_a_answer_results_v5.md), and
[`performance`](artifacts/releases/track-a-v1.0.0/track_a_performance_results_v5.md) artifacts; historical v1,
v2, failed v3, and failed v4 results remain unchanged.

Reproduce the offline post-approval gates without overwriting evidence:

The Phase 0 v3 source-tree check is a release-time verification and must be
run from tag `track-a-v1.0.0`; later branches must create a new baseline
version instead of rewriting the frozen v3 manifest.

```bash
SEARCH_MODE=keyword venv/bin/python -m unittest discover -s tests -v
SEARCH_MODE=keyword venv/bin/python -m src.evaluation.regression
SEARCH_MODE=keyword venv/bin/python -m unittest tests.test_retriever_contract -v
venv/bin/python -m compileall -q src tests

RETRIEVAL_PROFILE=track_a_balanced_v2 \
SEARCH_MODE=hybrid \
CANDIDATE_K=10 TOP_K=6 HYBRID_MIN_COSINE=0.2 \
RERANKER_ENABLED=true RERANKER_MIN_SCORE=0.01 \
RERANKER_BATCH_SIZE=4 RERANKER_MAX_LENGTH=128 \
RERANKER_TIMEOUT_SECONDS=10 RERANKER_FAILURE_POLICY=fail_closed \
RERANKER_FALLBACK_ENABLED=true RERANKER_FALLBACK_MIN_SCORE=0.01 \
MAX_CONTEXT_CHARS=6000 \
  venv/bin/python -m src.evaluation.run_phase0_v3 --verify-manifest-only
```

Published evidence stores no raw queries, answers, snippets, prompts,
credentials, or document bodies. External answer evaluation and knowledge
snippet transfer require the explicit flags documented in the
[`M2-M5 execution guide`](docs/TRACK_A_M2_M5_EXECUTION_GUIDE.md); normal
runtime and the commands above do not grant that transfer. Approval and
traceability are recorded in the
[`Decision Record v2`](docs/TRACK_A_DECISION_RECORD_V2.md),
[`Closure Report v3`](artifacts/releases/track-a-v1.0.0/track_a_closure_report_v3.md), and
[`Enterprise Phase 0 v3`](artifacts/releases/track-a-v1.0.0/phase0_v3_baseline_results.md). Release scope,
limitations, upgrade, and rollback instructions are in the
[`Track A v1.0.0 release notes`](docs/TRACK_A_V1.0.0_RELEASE_NOTES.md).

### Historical Track A — Step 3 measure and tune

Step 3 reads the frozen Step 1 artifact rather than overwriting it, embeds the
40 versioned evaluation queries once, scores candidate evidence with the pinned
local reranker, and replays a 540-profile tuning grid in memory. The runner
requires an explicit data-boundary flag:

```bash
python -m src.evaluation.run_measure_tune --allow-query-embeddings
```

Only evaluation query strings go to the Embeddings endpoint. Knowledge-base
bodies, snippets, prompts, API keys, and raw environment values are excluded.
Sanitized scores are cached locally so a report or decision-gate retry makes
zero additional API requests. The selected configuration is the authoritative
`track_a_balanced_v1` profile:

```text
CANDIDATE_K=12
TOP_K=6
HYBRID_MIN_COSINE=0.20
RERANKER_MIN_SCORE=0.01
RERANKER_BATCH_SIZE=4
RERANKER_TIMEOUT_SECONDS=10
MAX_CONTEXT_CHARS=6000
RERANKER_FAILURE_POLICY=fail_closed
```

The historical Step 3 v1 report called its context-header check
`citation_validity`. New evaluation output uses schema v2 and separates
`context_header_validity`, `context_budget_validity`,
`answer_citation_validity`, and `answer_citation_coverage`; the answer fields
remain null in retrieval-only runs.

Against the same 40 cases, the balanced runtime profile improved recall from
63.9% to 88.9%, MRR from 0.650 to 0.900, Thai recall from 0% to 70%, and
not-found discipline from 30% to 80%; context-header validity remained 100%
and the selected context budget caused no truncation. It retains about 92.6%
of the quality-max composite score while cutting the reranker pool from 30 to 12;
measured retrieval p95 was about 2.4 seconds on the Apple M4/16 GB environment.
The optional quality-max profile (`CANDIDATE_K=30`) reached 95.6% recall and
90% Thai recall but showed unacceptable tail latency (up to roughly 18.5
seconds in the final decision run), so it is not the default.

The reranker still adds material quality. The remaining negative errors are
semantically plausible but absent facts, so a single score threshold cannot
safely reach 90% not-found discipline without losing labelled answers. Treat
that as the next answerability-classification improvement, not as a reason to
hide the measured trade-off. These are historical Step 3 v1 figures. The R3
closure remeasurement below supersedes the old latency assumption: current
Primary p95 exceeds both the 2-second local target and the 3-second retrieval
target.

The complete evidence, selected profile, category breakdown, latency, and
security boundary are in
[`track_a_step3_results.md`](artifacts/releases/track-a-v1.0.0/track_a_step3_results.md).

### Track A closure — R3 measurement decision

R3 adds causal A0–A7 ablation, all-40-case end-to-end answer evaluation, and
ten isolated cold/warm/failure performance scenarios. Run the three evidence
stages in order:

```bash
RERANKER_LOCAL_FILES_ONLY=true \
  python -m src.evaluation.run_track_a_ablation

python -m src.evaluation.run_track_a_answer_eval \
  --allow-answer-evaluation \
  --allow-knowledge-snippets

RERANKER_LOCAL_FILES_ONLY=true \
  python -m src.evaluation.run_track_a_performance
```

The answer flags explicitly approve sending the frozen evaluation questions,
retrieved handbook snippets, and generated responses to the configured OpenAI
project. Credentials remain environment-only. Published artifacts contain no
raw question, response, prompt, snippet, document body, credential, or raw
provider error. The Human-review bundle is local, owner-readable only, and
Git-ignored under `.cache`.

Measured A5 retrieval passed: versus true Pre-Track-A Hybrid at the same
`TOP_K=6`, Recall improved from 68.33% to 88.89%, MRR from 0.700 to 0.900,
Not-found discipline from 10% to 80%, and Thai recall from 10% to 70%.
Secondary was faster and smaller but failed the Multi-section non-regression
gate; both-reranker failure closed safely.

Answer metrics included 100% citation-title validity, 100% exact negative
not-found, 99.25% faithfulness, 5.0/5 relevance, and 100% Thai-script
appropriateness. The answer gate still failed: citation coverage was 91.01%,
one answer returned not-found despite expected context, and one unsupported
high-risk claim was judged. Primary Candidate 12 also missed performance
targets (local p95 4.20 s; retrieval p95 4.73 s), although Peak RSS passed at
about 2.16 GiB.

Therefore the R3 recommendation is `REJECT_AND_RETUNE`; the versioned
`track_a_balanced_v1` file remains the measured candidate identity, not an
approved closure/production promotion. Evidence and required remediation are
in:

- [`track_a_ablation_results_v2.md`](artifacts/releases/track-a-v1.0.0/track_a_ablation_results_v2.md)
- [`track_a_answer_results_v2.md`](artifacts/releases/track-a-v1.0.0/track_a_answer_results_v2.md)
- [`track_a_performance_results_v2.md`](artifacts/releases/track-a-v1.0.0/track_a_performance_results_v2.md)
- [`docs/TRACK_A_DECISION_RECORD.md`](docs/TRACK_A_DECISION_RECORD.md)

### Track A closure — R4 final checkpoint

R4 validates the R0–R3 evidence bundle, verifies that every historical
artifact still matches its frozen identity, and computes closure from
machine-readable gates rather than treating the Decision Record prose as an
approval. Generate the sanitized aggregate report locally:

```bash
venv/bin/python -m src.evaluation.run_track_a_closure --write-r4-report
```

The resulting
[`track_a_closure_report_v2.md`](artifacts/releases/track-a-v1.0.0/track_a_closure_report_v2.md) records
`Track A Status: NOT_APPROVED`. Retrieval and runtime-safety gates passed, but
final-answer quality, performance, Human/Domain review, Product/Business
approval, and R3 authorization remain blocking. The Parent Plan is therefore
not marked complete, `track_a_balanced_v1` remains a measured candidate rather
than a production promotion, and Enterprise Phase 1 is not authorized.

Enterprise Phase 0 v2 is still frozen as a post-remediation technical
checkpoint. It adds the named retrieval profile, fail-closed policy, and
immutable Primary/Secondary reranker identities without overwriting the
historical v1 manifest or reports:

```bash
RETRIEVAL_PROFILE=track_a_balanced_v1 \
SEARCH_MODE=hybrid \
RERANKER_LOCAL_FILES_ONLY=true \
  venv/bin/python -m src.evaluation.run_phase0_v2 \
    --verify-manifest-only

RETRIEVAL_PROFILE=track_a_balanced_v1 \
SEARCH_MODE=hybrid \
RERANKER_LOCAL_FILES_ONLY=true \
  venv/bin/python -m src.evaluation.run_phase0_v2 \
    --modes keyword semantic hybrid \
    --allow-query-embeddings
```

The second command requires explicit approval to send only the 40 evaluation
queries to OpenAI Embeddings. It requires the verified local corpus cache and
does not approve corpus embeddings or answer evaluation. The accepted v2 run
recorded:

- Keyword: Recall@6 63.89%, MRR 0.650, Not-found 30%, p95 0.6 ms
- Semantic: Recall@6 68.33%, MRR 0.667, Not-found 50%, p95 683.9 ms
- Hybrid + Primary reranker: Recall@6 88.89%, MRR 0.900, Not-found 80%,
  p95 1,498.7 ms
- Healthy-run provider failures, Primary failures, Secondary uses,
  fail-closed events, and fusion fallbacks: all zero

The versioned outputs are
[`phase0_v2_baseline_results.md`](artifacts/releases/track-a-v1.0.0/phase0_v2_baseline_results.md) and
[`src/evaluation/datasets/enterprise_phase0_v2.manifest.json`](src/evaluation/datasets/enterprise_phase0_v2.manifest.json).

### Track A — Step 1 mini baseline

The versioned Lean Quality dataset adds 40 cases: 10 Thai answerable,
10 English answerable, 5 mixed Thai-English, 10 negative/unanswerable, and
5 multi-section queries. Its manifest pins the dataset, corpus, retrieval
configuration, and embedding model so a later quality change cannot silently
compare itself with a different baseline.

Install the pinned environment and run the no-API baseline first:

```bash
pip install -r requirements-dev.txt
python -m src.evaluation.run_baseline --modes keyword
```

After approval to send evaluation queries and retrieved handbook snippets to
the configured OpenAI API project, run the complete retrieval and answer
baseline:

```bash
python -m src.evaluation.run_baseline --include-answer-eval
```

The command validates the manifest, runs the unit and keyword regression
suites before any paid request, then writes the versioned reports under
`artifacts/releases/track-a-v1.0.0/`. The JSON report records only allowlisted runtime and
retrieval settings; API keys, raw environment variables, prompts, and document
bodies are excluded. Any embedding-provider failure aborts the run rather than
misreporting a fallback result as semantic quality.

### Track A closure — R1 comparative baseline

R1 reconstructs the historical runtime at commit `5e8537b` in a detached
worktree and evaluates Keyword, Semantic, and Hybrid retrieval at both the
historical default `TOP_K=4` and the controlled `TOP_K=6`. The resulting
[`track_a_pre_upgrade_baseline_v2.md`](artifacts/releases/track-a-v1.0.0/track_a_pre_upgrade_baseline_v2.md)
compares those profiles with the frozen post-Track-A Phase 0 evidence without
modifying any historical artifact.

After creating a separate virtual environment inside the detached worktree,
run the official comparison from a clean remediation branch:

```bash
venv/bin/python -m src.evaluation.run_track_a_closure \
  --run-r1 \
  --legacy-worktree <detached-worktree> \
  --legacy-python <detached-worktree>/venv/bin/python \
  --allow-query-embeddings
```

The explicit approval permits only the 40 evaluation queries to reach the
configured OpenAI Embeddings project. R1 requires the existing
content-addressed corpus cache and refuses to rebuild corpus embeddings. The
runner also rejects dirty worktrees, mismatched commits or hashes, provider
failures, fallbacks, duplicate JSON keys, raw queries, document bodies,
prompts, credentials, and attempts to overwrite the v2 artifact.

### Enterprise Track — historical Phase 0 v1 baseline and contract freeze

Historical Phase 0 v1 froze the pre-remediation post-Track-A system before
Qdrant or ACL work began. It
reuses the 40 reviewed Thai/English/mixed/negative/multi-section cases, but
creates an independent Enterprise manifest that fingerprints the corpus,
source and tests, dependency/config templates, complete non-secret runtime
configuration, model revisions, and Retriever contract version.

The normative interface and failure policy are in
[`docs/RETRIEVER_CONTRACT.md`](docs/RETRIEVER_CONTRACT.md). Every current and
future backend must pass the shared contract matrix:

```bash
venv/bin/python -m unittest tests.test_retriever_contract -v
```

The frozen manifest is initialized only when creating a new reviewed baseline.
Before closing Phase 0, run the strict reproduction gate; normal evaluation
runs perform the same strict comparison and refuse to overwrite the manifest:

```bash
venv/bin/python -m src.evaluation.run_phase0 --initialize-manifest
venv/bin/python -m src.evaluation.run_phase0 --verify-manifest-only
venv/bin/python -m src.evaluation.run_phase0
```

After Phase 1 begins, current source bytes are expected to differ. Regular
unit tests therefore validate the historical manifest's schema, hashes,
security policy, and equality with the embedded report copy without comparing
it to the current source tree. `--verify-manifest-only` remains intentionally
strict and should fail outside the original Phase 0 checkpoint; do not update
or overwrite the Phase 0 manifest to make a later phase pass.

The default run is keyword-only and makes no API request. A comparative
runtime baseline is explicitly opt-in:

```bash
venv/bin/python -m src.evaluation.run_phase0 \
  --modes keyword semantic hybrid \
  --allow-query-embeddings
```

That flag permits evaluation query strings to reach OpenAI Embeddings. If the
content-addressed corpus embedding cache is missing or invalid, the runner
still fails closed; rebuilding it requires the separate
`--allow-corpus-embeddings` approval. Answer-level evaluation is also separate
because it sends retrieved snippets and generated answers:

```bash
venv/bin/python -m src.evaluation.run_phase0 \
  --modes keyword semantic hybrid \
  --allow-query-embeddings \
  --include-answer-eval
```

Successful runs write the Phase 0 report pair under
`artifacts/releases/track-a-v1.0.0/`. Reports contain case IDs, expected/retrieved
titles, metrics, latency, backend health, and allowlisted environment metadata;
they exclude raw queries, document bodies, prompts, environment variables, and
secrets. Any provider or reranker fallback invalidates the run instead of being
misreported as a healthy baseline.

## Sample Output

**End-to-end Q→A transcript:** [sample_qa_results.md](artifacts/evaluation/legacy/sample_qa_results.md)
runs 17 questions (the full 15-query golden set plus a Thai query and a
greeting) through the real pipeline in hybrid mode and records every decision
per question — the router's verdict, each search attempt with the rewritten
query, the evidence with scores and provenance, and the final answer verbatim.
Generated with `python -m src.evaluation.run_qa`.

Captured from `streamlit run app.py` in **hybrid** mode (except where a caption
notes otherwise). Each run shows the full pipeline in one view: the Data Retriever's ranked evidence with scores and
provenance badges (Stage 1), then the Report Generator's grounded answer
(Stage 2). Every claim in the answer ends with a citation to the section it
came from (e.g. `[Remote Work Policy]`), so each statement is traceable to the
evidence above it; the not-found fallback carries no citation.

**“What is the policy on international travel?”** — the assignment's example
query. All four travel sections are retrieved and merged into one structured
answer:

![International travel query — retrieved sections and grounded answer](screenshots/01_international_travel.png)

**“Can I work from home and what approval or security rules apply?”** —
multi-section synthesis across *Remote Work Policy*, *Hybrid Work Guidelines*,
and *IT Security and Password Policy*, deduplicated into one answer:

![Remote work query — multi-section synthesis](screenshots/02_remote_work.png)

**“What is the CEO's salary?”** — the designed knowledge-base gap. The retry
loop spends its attempts (the rewrite reaches *“Chief Executive Officer annual
base salary amount”* and still surfaces nothing that states a salary), and the
answer is the not-found sentence — byte-exact, as the answer-level eval
verifies on every run. Stage 2 reports `fallback`: here the snippet that did
come back was judged insufficient by the prompt guardrail rather than the
zero-snippet deterministic path.

![CEO salary query — not-found guardrail](screenshots/03_not_found_guardrail.png)

**“ลาบวชได้กี่วัน และต้องแจ้งล่วงหน้าอย่างไร?”** — a Thai query answered in Thai; the
retriever reformulates the search in English to match the handbook's wording:

![Thai query — cross-lingual retrieval and Thai answer](screenshots/04_thai_query.png)

**“I want to quit my job” (keyword mode)** — the retry loop in action. The
first search (the query verbatim) clears no gates, so the Query Rewriter
reformulates it as *“Employee resignation procedure: required notice period and
steps to submit a resignation”* and the second attempt retrieves *Resignation
Process* — recovering in keyword mode a query that vocabulary mismatch would
otherwise miss. Stage 1 reports `2 attempts` and shows the full attempt trail:

![Retry loop — empty first search, rewritten query, then recovered evidence](screenshots/05_retry_trail.png)

**“Hello! What can you do?”** — the Router short-circuits. Classified as small
talk, the query routes `direct`: the knowledge base is never searched (no Stage 1
retrieval, no snippets), and the Direct Responder returns a brief reply that
answers nothing factual — the telemetry strip shows `route direct`:

![Router — small talk routed direct, the knowledge base untouched](screenshots/06_router_direct.png)

## Evaluation Results

`python -m src.evaluation.run_eval` scores all three modes on a 15-query golden
set (`src/evaluation/testset.py`) and writes
`artifacts/evaluation/legacy/evaluation_results.md`. The set is
fixed *before* any mode runs — it is never edited to flatter a result. Numbers
below are from the run of **2026-07-25** (`TOP_K=4`, `MIN_COSINE=0.38`,
`FUSION_METHOD=rrf`, `RRF_K=60`, `text-embedding-3-small`).

`hit_rate@k`/`recall@k`/`MRR` average over the 13 answerable queries; `FP_rate`
is over the 2 negative queries (a false positive = any chunk returned for a
question the KB cannot answer). Latency is wall-clock per `search`, so semantic
and hybrid include the OpenAI query-embedding round-trip.

| mode     | hit_rate@k | recall@k | MRR   | FP_rate (neg) | avg latency |
|----------|------------|----------|-------|---------------|-------------|
| keyword  | 62%        | 54%      | 0.558 | 0%            | 0.1 ms      |
| semantic | 77%        | 71%      | 0.718 | 0%            | 495.1 ms    |
| hybrid   | **85%**    | **77%**  | **0.808** | 0%        | 485.4 ms    |

Per-category, the modes have distinct strengths — hybrid is best overall
precisely because it inherits both:

| category (n)      | metric   | keyword | semantic | hybrid |
|-------------------|----------|---------|----------|--------|
| lexical (4)       | hit_rate | **100%**| 75%      | **100%** |
| semantic (6)      | hit_rate | 17%     | **67%**  | **67%** |
| multi_chunk (3)   | hit_rate | 100%    | 100%     | 100%   |
| negative (2)      | FP_rate  | 0%      | 0%       | 0%     |

Keyword owns exact identifiers but collapses to **17%** when the user's wording
differs from the handbook's ("quit my job" vs *Resignation Process*); semantic
recovers those to **67%** at the cost of two lexical cases; hybrid keeps lexical
at **100%** *and* semantic at **67%**, so its overall hit rate (**85%**) beats
either side alone. Full tables and every imperfect case are in
[evaluation_results.md](artifacts/evaluation/legacy/evaluation_results.md).

### Answer-level evaluation

`python -m src.evaluation.run_answer_eval` scores the **final generated
answers** (not just retrieval) on four axes — two deterministic, two
LLM-as-judge. The judge sees only (query, snippets, answer), never a golden
answer, so no reference answers are maintained; the deterministic axes use no
LLM at all, so the two guarantees that matter most (citations point at real
evidence; negatives stay not-found) are immune to judge bias. Numbers from the
run of **2026-07-25** (hybrid mode, 17 questions):

| axis | method | result | threshold |
|---|---|---|---|
| citation validity | deterministic | **100%** — every `[Title]` cited names a section actually handed to the generator | 100% |
| negative discipline | deterministic | **100%** — both negative queries returned the not-found sentence byte-exactly | 100% |
| faithfulness | LLM judge | **0.985** — answers decomposed into claims, each checked against the snippets | ≥ 0.9 |
| answer relevance | LLM judge | **5.00** avg (1–5) | ≥ 4.0 |

Per-question detail and every judge-rejected claim (shown raw, not hidden) are
in [answer_eval_results.md](artifacts/evaluation/legacy/answer_eval_results.md). Limitations: the judge is
a single LLM (no ensemble), n is small, and judged axes inherit the judge's
strictness — e.g. both "unsupported claims" in the current run are framing
sentences ("Below is a checklist…"), not factual fabrications.

## Design Decisions

**Why LangGraph + shared-state handoff.** The assignment's core is
orchestration, and LangGraph makes it *inspectable*: agents are nodes,
execution order is an explicit edge list, and the agent-to-agent contract is a
typed state schema. Shared state makes the handoff a first-class object
(`snippets`) rather than an implicit call chain — and the agentic behaviours
are explicit conditional edges, not prompt-level hopes: the retry loop and the
router's branch are both plain Python functions over the state.

**Router fails safe toward retrieval.** Only an explicit `direct` verdict
skips the knowledge base; an ambiguous, malformed, or missing verdict takes
the retrieval path. The asymmetry is deliberate: the retrieval path ends in a
guarded not-found fallback, while the direct path has only a prompt between
the model and an unsourced answer — so misrouting small talk into retrieval
costs latency, but misrouting a factual question into the direct path could
cost groundedness. The direct responder is additionally forbidden from
answering factual questions at all.

**The retry loop trades latency for recall — and negatives pay the bill.**
Rewriting and retrying recovers queries that single-shot retrieval missed
("I want to quit my job" finds *Resignation Process* on attempt 2 even in
keyword mode), but a query the KB genuinely cannot answer now burns all
`MAX_SEARCH_ATTEMPTS` before reaching not-found (~2 extra LLM calls). That is
the intended direction of the trade: a slower "not found" is recoverable, a
fabricated answer is not. End-to-end sampling also exposed a subtler failure —
the rewriter once turned a request *for* data ("employee home addresses") into
a query *about* data-handling policy, surfacing sections that let the
generator answer with classification rules. The fix is layered: the rewriter
must preserve the request itself, not just the topic, and the generator treats
related-but-not-answering snippets as grounds for not-found; the answer-level
eval's byte-exact negative check now guards the regression.

**Retrieval guardrails, in layers.** The retriever binds its tool with
`tool_choice="required"`, so the model *cannot* answer from its own knowledge,
and then **dispatches that call to the tool object itself** —
`search_knowledge_base.invoke(...)`, once per attempt, on the rewritten
retries too. The node imports no other retrieval function, so there is no
second path it could take instead: the model chooses *what* to search for,
the tool is what searches. Only the first call runs and only if it names the
bound tool; anything else fails closed to zero snippets (and still records
the attempt, so the retry loop stays bounded). `top_k` and `mode` are
`InjectedToolArg`s — stripped from the schema the model sees and supplied
from trusted state — so a model that asks for 99 results in hybrid mode
changes nothing. Downstream, the generator is prompted to use only the
snippets and to end every claim with a `[Section Title]` citation drawn from
the snippet headers; and when retrieval returns zero snippets the generator
node short-circuits to a fixed not-found sentence with **no LLM call**,
guaranteeing that fallback byte-for-byte.

**Why RRF, not weighted score fusion.** BM25 scores are unbounded and grow with
query length and term rarity; cosine similarity lives in `[-1, 1]`. The scales
are incomparable, so a weighted sum needs normalization first — and on a
54-chunk corpus, min-max normalization is *unstable*: min/max come from each
query's tiny candidate set, so one outlier rescales every other score. RRF uses
only each result's **rank** within its own list — scale-free, parameter-light
(`RRF_K=60`, the paper's default), and robust on small candidate sets. Weighted
fusion stays available (`FUSION_METHOD=weighted`) so the trade-off can be
measured, not assumed.

**Why gate at each retriever, before fusion.** Fusion must never *create*
relevance, and the two sides fail differently: BM25 returns nothing when no
query term matches, but **cosine similarity is never zero** — a dense search
always ranks *some* chunk highest, even for an unanswerable question. So each
side gates first (BM25's term/score floors; dense's `MIN_COSINE`), and hybrid
returns `[]` only when both do. One measured failure shaped the BM25 gate:
"What is the CEO's salary?" tokenized to a stray possessive fragment `s`
(indexed from 26/54 sections — "company's", "month's", …) that counted as a
second matched term and dragged *Parental Leave* past the gate at a score of
2.79; the fragment is now stopworded, so incidental single-word overlap can no
longer pass the matched-term gate. `MIN_COSINE=0.38` is set from measured data:
answerable queries scored ≥ 0.426 against their target section while the
strongest unanswerable query peaked at 0.369, so the gate sits just above that
ceiling. Without it, every negative query would surface its least-unrelated
chunk and invite a hallucination.

**The hybrid trade-off is real, and keyword is still the default.** Hybrid buys
+23 points of hit rate and recall over keyword (62%→85%, 54%→77%) and +0.25 MRR,
but latency jumps from **0.1 ms to ~485 ms** (an OpenAI round-trip per query
plus a batched index build), and it adds a second index, the fusion layer, a
disk cache, and a keyword-fallback path. So `SEARCH_MODE` defaults to `keyword` — sub-millisecond,
offline, no API cost, best on exact-identifier lookups; reach for
semantic/hybrid when vocabulary-mismatch recall is worth the latency and cost.

**Why the UI shows pipeline stages, not a chatbox.** A chat window would hide
the one thing this system exists to show — that the answer comes from an
agentic pipeline with inspectable decisions and an evidence hand-off. The
telemetry strip carries the run-level facts (route, mode, model, `top_k`,
wall-clock); each stage heading then reports its own result — **Stage 1** the
snippet and attempt counts with retrieval latency, **Stage 2** `answered` or
`fallback` with synthesis latency. Those live on the run itself, so reopening
an earlier query from the history shows the same trace the live run did, while
the streaming status panel that narrates a run in progress clears once it
finishes rather than repeating what the stages already state. Stage 1 renders
every retrieved snippet with its rank, score, and a provenance badge (BM25 /
embeddings / both under fusion — plus the source file when `KB_PATH` spans
several), together with the full search-attempt trail when the query was
rewritten; Stage 2 shows the grounded answer, visually separated so it is
clearly synthesized *from the evidence above*, names which not-found path
produced the fallback sentence (zero-snippet deterministic vs. prompt
guardrail), and offers the run as markdown — download or copy — so an answer
can be checked outside the app. The sidebar switches mode and `top_k` per
query — making the evaluation comparison reproducible interactively — keeps a
history of runs, and clears it with **New session**.
`app.py` is pure presentation: it calls the same `build_graph()` and
`get_retriever()` the CLI and tool layer use, cached with `st.cache_resource`;
colours, radii, and fonts come from `.streamlit/config.toml`, so Streamlit's
own widgets inherit the theme instead of being overridden by injected CSS.

## Knowledge Base Design

54 handbook sections for the fictional **Siam Innovate Co., Ltd.** (~100 words
each, split on `--- Section Title ---`) in the assignment's required artifact,
`knowledge_base.txt`, covering three domains: HR & workplace policies, travel
& expenses, and products & support. Ingestion (`load_chunks`) assigns each
section a corpus-wide running index and records its `source_file` as
provenance; the same loader also accepts a *directory* of `.txt` files (read
in sorted-filename order, indexes still corpus-wide) via `KB_PATH`, so a
larger corpus can be split per domain without touching retrieval — but the
default, and everything the screenshots and evaluations below run against, is
the single required file. Three properties are built in deliberately, and the
golden set probes each:

1. **Cross-chunk synthesis** — international travel is split across four sections
   (Approval / Daily Allowance / Insurance / Visa Support), so a complete answer
   must merge multiple chunks.
2. **Overlap for de-duplication** — *Remote Work Policy* and *Hybrid Work
   Guidelines* restate the same limits; a correct summary states each fact once.
3. **A designed gap** — no section states executive salaries, so "What is the
   CEO's salary?" must end in the not-found fallback, not a hallucination.

Grounding is verifiable because the KB is packed with invented specifics no
model could know from pretraining — TravelHub, SafeJourney Plan B, a 2,400 THB
daily allowance, Form HR-204. When an answer contains these, retrieval is the
only possible source.

## Limitations & Next Steps

- **The BM25 score floor has little headroom against negatives.** The strongest
  observed negative candidate scored 2.79 ("CEO's salary" → *Parental Leave*),
  above `MIN_SCORE=2.0`; it is blocked today by the matched-term gate (the
  possessive fragment `s` no longer counts as a term), but a future negative
  matching two incidental content words would pass both gates. Raising the
  floor to ~3.0 adds margin at a measured cost: the lowest-scoring true
  positive (*Compensation Disbursement Schedule* at 2.31 for "When do I get
  paid each month?") would fall with it in keyword mode — hybrid keeps that
  hit via the dense side (cosine 0.47).
- **Semantic recall tops out at 67% on the hard category.** Ultra-terse queries
  fall below `MIN_COSINE` (e.g. "quit my job" scored 0.345 < 0.38) and degrade to
  not-found — a deliberate trade, but a query-length-aware gate or a cross-encoder
  re-ranker could recover some without raising false positives.
- **`MIN_COSINE` is a single global threshold** tuned to one embedding model and
  this corpus; changing either requires re-measuring the score gap.
- **`top_k=4` caps multi-chunk recall.** The overseas-trip case has four target
  sections but only four slots, and unrelated chunks sometimes take one.
- **Single-turn, in-memory index.** No conversation memory (a LangGraph
  checkpointer would add it without changing the shape). At 54 chunks a linear
  scan is ideal; at ~100k chunks this becomes offline batch embedding, an
  external vector store, and an ANN index.
- **The 120-case continuous catalog is still controlled evidence.** It combines
  approved Track A quality, synthetic protected-retrieval security, and a
  provider-free runtime extension, but is not statistically representative of
  production traffic. Production rollout still needs consented/anonymized
  feedback promotion, representative slice metrics, drift monitoring, and
  measured SLO evidence from the target Thai enterprise environment.
