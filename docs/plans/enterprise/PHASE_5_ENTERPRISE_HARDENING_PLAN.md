# Track B — Enterprise Phase 5: Enterprise Hardening Plan

**Status:** `IMPLEMENTED — LOCAL SECURITY GATES PASS; PRODUCTION GATES PENDING`
**Plan version:** `phase5-v1`
**Prepared:** 2026-08-22
**Owner trigger:** owner explicitly requested Phase 5 implementation for an
enterprise-deployment path
**Scope source:** `ENTERPRISE_AGENTIC_RAG_IMPLEMENTATION_PLAN.md`, Section 17
(`P5-01`–`P5-11`)

## 1. Executive Summary

Phase 5 จะ harden FastAPI/Qdrant runtime ที่มีอยู่โดยไม่เปลี่ยน LangGraph flow,
`Retriever.search(query, top_k)` contract, frozen Track A evidence หรือ Phase 1
ingestion semantics งานแบ่งเป็น security controls ที่พิสูจน์แบบ provider-free
ใน repository ได้ กับ environment controls ที่ต้องทดสอบบน staging/production จริง

เจ้าของโครงการตัดสินใจเริ่ม Phase 5 ก่อน Phase 4 โดยชัดแจ้ง ระหว่าง final integration
Phase 4 repository implementation ถูก merge เข้า `main` แล้ว จึง rebase และตรวจ
Phase 4/5 ร่วมกัน ส่วน live telemetry export, dashboard, redaction verification และ
production feedback loop ใน representative environment ยังคงเป็น deployment gate
ก่อนประกาศ `ENTERPRISE_PRODUCTION_READY`

ผลลัพธ์ที่ Phase 5 รอบนี้อนุญาตให้ประกาศได้สูงสุดคือ:

```text
IMPLEMENTED — LOCAL SECURITY GATES PASS
               + STAGING/PRODUCTION GATES PENDING
```

ห้ามประกาศ Production Ready จาก unit tests, synthetic security data, local Compose
หรือเอกสารเพียงอย่างเดียว

## 2. Verified Starting Point

Baseline บน `main` commit `cc01352`:

- Track A `track-a-v1.0.0` approved; frozen tree object
  `a5f7426f0dca4fde8e7ed734c9eaa04c5aacc800`
- Enterprise Phase 0 baseline และ Retriever contract complete
- Phase 1 Qdrant + deterministic incremental ingestion complete
- Phase 2 protected `enterprise` retrieval complete; authorization happens before
  lexical/dense candidate creation and fails closed
- Phase 3 FastAPI/runtime complete with conditional container-runtime evidence
- Phase 4 OpenTelemetry/dashboards/continuous evaluation not implemented
- Full provider-free baseline: 368 tests pass, one opt-in Qdrant-server test skipped
- Keyword regression: 15/15 exact match, macro precision/recall 100%
- Phase 2 synthetic suite: 55 cases, ACL leakage 0, cross-tenant leakage 0
- Python compile, dependency integrity and Compose syntax pass
- Worktree has pre-existing untracked `AGENTS.md` and `CLAUDE.md`; Phase 5 must not
  modify, delete or add them to the delivery scope

## 3. Security and Architecture Decisions

### 3.1 Authentication and authorization

- API production identity uses signed OIDC/OAuth 2.0 Bearer tokens.
- Validate signature, immutable algorithm allowlist, exact issuer, audience, `exp`,
  `iat` and `sub`; JWKS retrieval is HTTPS-only, bounded and cached.
- Never construct `IdentityContext` from unverified claims.
- External tenant/group/role claims pass through server-owned allowlists/mappings.
- Additive `roles` in `IdentityContext` controls administrative operations; retrieval
  ACL groups remain a separate concern.
- Query requires authenticated identity in protected mode. Ingestion requires an
  explicit `rag_ingestor`-style role. Operational endpoints remain private-network
  endpoints and may require an operations role by configuration.
- Development fixture remains development-only and production startup fails fast if
  OIDC is absent or incomplete.

### 3.2 Secret boundary

- Local development may keep the existing ignored `.env` key chosen by the owner.
- Runtime accepts mutually exclusive `NAME` or `NAME_FILE` secret sources.
- Production API deployment uses file-mounted secrets; secret values never appear in
  tracked Compose source, reports, logs or error bodies. The Qdrant server image reads
  its API key from an environment setting, so the platform must inject that value from
  its workload secret manager and operators must not publish resolved Compose output.
- Provider clients receive the resolved value explicitly; no code reads a secret file
  outside the central secret loader.
- Cloud Secrets Manager, OpenBao or Kubernetes Secrets are deployment adapters that
  write/mount the file; this repository does not embed provider-specific credentials.

### 3.3 Network boundary

- API container remains non-root, read-only and capability-free.
- Production reference exposes the API only to an external private TLS ingress;
  Qdrant has no public host port.
- Host allowlisting and safe HTTP response headers are enforced in application code.
- OIDC authenticates API callers; Qdrant API key/TLS authenticates service-to-service
  traffic. Firewall/private subnet/egress allowlist remain deployment controls.
- Do not trust arbitrary forwarding headers. TLS termination and trusted proxy ranges
  must be configured by the selected platform.

### 3.4 Prompt injection and tool security

- Retrieved documents remain untrusted evidence, never instructions.
- Runtime tool allowlist remains read-only retrieval only; identity/mode/limits remain
  trusted injected arguments.
- Deterministic ingestion screening detects high-confidence indirect-injection
  patterns and returns only content-free finding codes.
- Pattern screening is defense-in-depth, not proof that a document is safe. Production
  requires adversarial evaluation and Phase 4 monitoring.
- No autonomous write tool is added. Ingestion is an authenticated administrative API,
  not an LLM tool.

### 3.5 Backup, deployment and scale

- Qdrant collection snapshots are checksummed and recorded in content-free manifests.
- Restore verifies the checksum before upload/recovery and uses a distinct target
  collection by default; alias cutover is a separate approved deployment action.
- Backup encryption is delegated to KMS/encrypted object storage or encrypted volume;
  the repository must not invent or retain a local master key.
- Blue-green deployment uses immutable image identity and versioned Qdrant collection;
  rollback never rewrites the prior collection.
- Current in-memory rate limiter/circuit breaker/job queue and request-local O(N)
  authorized lexical scan remain single-replica limitations. Shared state/sparse index
  are blocking gates before horizontal production scale.

## 4. Implementation Gates

ทุก Gate เริ่มด้วย impact check, เปลี่ยน concern เดียว และต้องผ่าน focused tests
ก่อนเริ่ม Gate ถัดไป

### Gate 0 — Baseline and immutable boundary

**Actions**

- Record commit, worktree state, frozen release tree and Phase 0–3 status.
- Run provider-free unit/regression/security/compile/dependency/Compose checks.
- Record Phase 4 dependencies and external environment gates.

**Verification**

- Baseline results in Section 2 pass.
- No tracked file changes before this plan.
- Frozen artifact tree remains unchanged.

### Gate 1 — Enterprise OIDC and administrative RBAC (`P5-01`)

**Actions**

- Pin `PyJWT[crypto]` as a direct runtime dependency.
- Add a lazy OIDC verifier and request-aware identity provider.
- Add strict claim mapping for user, tenant, ACL groups, roles and server-owned
  classification policy.
- Add `roles` to immutable `IdentityContext` without breaking Phase 2 callers.
- Require an ingestion role and optionally an operations role.
- Return canonical content-free `401/403` responses with Bearer challenge.

**Impact**

- `IdentityProvider` becomes request-aware; injected test/static providers remain
  compatible adapters.
- OpenAPI request bodies remain unchanged and still reject identity fields.
- Retrieval authorization policy and Qdrant filters remain unchanged.

**Verification**

- Valid token succeeds; bad signature, algorithm, issuer, audience, expiry, missing
  claims, oversized token and unknown mapped claims fail closed.
- JWKS timeout/failure returns sanitized authentication-unavailable response.
- A normal authenticated user cannot submit ingestion; authorized service/user can.
- OIDC is mandatory outside development when protected runtime is selected.
- Existing Phase 2 leakage and Phase 3 API tests pass.

### Gate 2 — Secret-file injection (`P5-02`)

**Actions**

- Add one bounded central secret loader supporting `NAME` XOR `NAME_FILE`.
- Pass OpenAI/Qdrant credentials explicitly to provider clients.
- Update CLI/UI readiness to use the central credential check.
- Add a production deployment example using mounted secrets; preserve `.env` for local
  development only.

**Impact**

- Existing `.env` behavior remains compatible.
- Ambiguous direct+file sources fail fast rather than silently choosing one.
- Secret files are read once at startup/import boundary and never logged.

**Verification**

- Direct value, secure file, blank/missing, oversized, symlink/non-regular and
  ambiguous-source cases are tested.
- Provider constructors receive the secret without tests printing it.
- Tracked/container files contain no plaintext credentials.

### Gate 3 — Application and deployment network controls (`P5-03`)

**Actions**

- Add trusted-host validation and API security headers.
- Add a production Compose reference with private networks, no Qdrant/public API port,
  file secrets and an external TLS ingress boundary.
- Document TLS, Qdrant auth/TLS, firewall and egress rules.

**Impact**

- Development localhost behavior remains unchanged by default.
- Production requires explicit trusted hosts and external TLS termination.
- No custom certificate authority or key is committed.

**Verification**

- Host-header attacks fail; security headers are deterministic.
- Production config has no public Qdrant port; the API receives provider secrets only
  through files and retains non-root/read-only/capability-drop controls. The documented
  Qdrant workload-secret adapter remains an environment verification gate.
- Development and production Compose files parse without exposing secret content.

### Gate 4 — Snapshot backup and restore (`P5-04`, `P5-05`)

**Actions**

- Add a bounded Qdrant snapshot CLI for create/download/list/restore.
- Persist snapshot and manifest atomically with SHA-256, byte count, collection,
  timestamp and configuration version only.
- Verify checksums before restore and require explicit destructive/target decisions.
- Add backup/restore and DR runbooks with RPO/RTO approval fields.

**Impact**

- No ingestion/retrieval contract changes.
- Restore never overwrites the active collection by default.
- Actual encrypted retention and restore drill require a staging Qdrant environment.

**Verification**

- HTTP/API-key handling, path containment, atomic writes, checksum mismatch, malformed
  manifest and safe target collection behavior pass with fakes.
- Live snapshot/restore drill is recorded as pending unless executed against Qdrant.

### Gate 5 — Governance and prompt/tool security (`P5-06`, `P5-07`)

**Actions**

- Add data inventory/RoPA/PDPA flow, retention/deletion and cross-border review
  templates for Thai enterprise governance.
- Add threat model and service-account policy.
- Add prompt-injection scanner, protected-ingestion policy and versioned synthetic
  adversarial cases without changing frozen datasets.
- Pin read-only tool and trusted-argument invariants in tests.

**Impact**

- High-confidence suspicious sources fail ingestion before embedding/storage mutation
  when policy is `block`; local `audit` mode records only finding codes.
- Existing source corpus must pass the scanner before enabling the block default.

**Verification**

- Direct, indirect, encoded/control-character and benign near-match fixtures.
- Suspicious content never reaches embedder/Qdrant in block mode.
- No raw document text appears in exceptions, reports or logs.
- Existing knowledge base and all ingestion tests remain green.

### Gate 6 — Supply-chain controls (`P5-08`)

**Actions**

- Add least-privilege GitHub Actions quality/security workflow with actions pinned to
  immutable SHAs.
- Add pinned security-tool requirements, dependency audit, secret scan, CycloneDX SBOM,
  container build/scan hooks and artifact retention.
- Add dependency/model/license inventory and image-signing/attestation release policy.

**Impact**

- Security tooling is separate from runtime requirements.
- Network-backed advisory results are time-bound evidence, never eternal approval.

**Verification**

- Workflow syntax/static invariants pass.
- Local dependency audit and SBOM generation run successfully when network is
  available; critical/high findings block release unless a versioned exception exists.
- Frozen Track A artifacts remain unchanged.

### Gate 7 — Reproducible deployment contract (`P5-09`, `P5-11`)

**Actions**

- Add environment-specific, reviewable production deployment configuration.
- Add blue-green/canary, collection alias, health verification, migration and rollback
  runbooks.
- Add a machine-readable release-readiness checklist.

**Impact**

- No cloud provider is assumed without an owner decision. The repository delivers a
  platform-neutral container contract; provider-specific Terraform/OpenTofu remains an
  environment adapter, not invented infrastructure.
- Production must use an immutable image digest even if local examples use a tag.

**Verification**

- Configuration validates, required production variables fail fast and rollback keeps
  the previous image/collection available.
- Cloud-specific IaC apply remains pending until platform/network/region/KMS decisions
  are supplied.

### Gate 8 — Load and failure harness (`P5-10`)

**Actions**

- Add a bounded, content-safe HTTP load runner for concurrency/burst latency metrics.
- Require explicit approval before sending any query to a non-loopback endpoint.
- Add deterministic failure tests for slow provider, embedding timeout, Qdrant failure,
  reranker failure, partial ingestion, queue saturation and disk/write failure.

**Impact**

- Local/synthetic performance is not production sizing evidence.
- No raw query/answer/snippet is written to published reports.

**Verification**

- Harness limits concurrency/request count, emits aggregate metrics only and handles
  non-2xx responses deterministically.
- Production SLO gate remains pending until representative environment execution.

### Gate 9 — Final audit and completion record

**Actions**

- Run focused Phase 5 tests after each Gate and full provider-free suite at closure.
- Run regression, Retriever contract, Phase 2 security suite, compile, dependency audit,
  SBOM, Compose validation, secret/diff scan and frozen-tree integrity check.
- Update README and this plan with evidence and unresolved environment gates.

**Verification commands**

```bash
SEARCH_MODE=keyword venv/bin/python -m unittest discover -s tests -v
SEARCH_MODE=keyword venv/bin/python -m src.evaluation.regression
SEARCH_MODE=keyword venv/bin/python -m unittest tests.test_retriever_contract -v
SEARCH_MODE=keyword venv/bin/python -m src.evaluation.enterprise_phase2
venv/bin/python -m compileall -q src tests main.py app.py
venv/bin/python -m pip check
venv/bin/pip-audit --local --skip-editable --progress-spinner off
venv/bin/python scripts/security_scan.py
venv/bin/python scripts/verify_frozen_release.py
docker compose config --quiet
docker compose -f docker-compose.yml \
  -f deploy/compose/docker-compose.production.yml config --quiet
```

Provider-backed answer/retrieval evaluation remains opt-in under the existing
data-boundary flags. The owner-approved existing key is not blanket permission to publish
queries, corpus, snippets or answers.

## 5. Implemented File Boundary

### New runtime/operations files

```text
src/security/oidc.py
src/security/secrets.py
src/security/prompt_injection.py
src/api/security.py
src/operations/__init__.py
src/operations/qdrant_snapshots.py
src/operations/load_test.py
```

### New tests and deployment evidence

```text
tests/test_oidc_identity.py
tests/test_secret_loading.py
tests/test_prompt_injection_security.py
tests/test_qdrant_snapshots.py
tests/test_load_test.py
tests/test_phase5_supply_chain.py
tests/test_phase5_deployment.py
.github/workflows/quality-security.yml
requirements-security.txt
deploy/compose/docker-compose.production.yml
deploy/kubernetes/base/*
docs/security/*
docs/operations/*
docs/governance/*
docs/runbooks/*
scripts/security_scan.py
scripts/verify_frozen_release.py
```

### Minimal existing-file edits

```text
src/config.py
src/security/__init__.py
src/security/identity.py
src/api/settings.py
src/api/dependencies.py
src/api/app.py
src/api/errors.py
src/agents/__init__.py
src/retrievers/dense.py
src/ingestion/embedder.py
src/ingestion/pipeline.py
src/evaluation/baseline_support.py
main.py
app.py
requirements.txt
.env.example
Dockerfile
README.md
tests/test_api_container.py
tests/test_api_contract.py
tests/test_api_ingestion_jobs.py
tests/test_enterprise_identity_policy.py
```

ทุก expansion ข้างต้นได้รับ impact note และ focused verification ก่อนขยับ Gate
ตาม execution log ใน conversation; pre-existing untracked `AGENTS.md` และ `CLAUDE.md`
ไม่ถูกแก้ไข

### 5.1 Local implementation evidence

- OIDC/RBAC, secret loading, host/security headers, snapshot/restore, content scanner,
  load runner, deployment และ supply-chain focused tests pass
- Enterprise Phase 2 synthetic suite ยังมี ACL leakage 0 และ cross-tenant leakage 0
- Dependency audit รอบแรกพบ 10 findings ใน GitPython/pip/setuptools; pin fixed versions
  โดยไม่ suppress และ audit ซ้ำเป็น `No known vulnerabilities found`
- CycloneDX 1.6 SBOM สร้างได้, dependency integrity/compile/Compose validation ผ่าน
- Deliverable-tree secret scan (tracked/staged/new non-ignored files) และ frozen Track A
  release subtree check ผ่าน
- ไม่มี provider query/corpus/snippet/answer call ใน Phase 5 local verification

### 5.2 Gate 9 closure evidence — 2026-08-22

- Full combined Phase 4/5 provider-free suite: 446 tests pass, one live
  Qdrant-server test skipped
- Focused OIDC suite: 11 tests pass
- Keyword regression: 15/15 exact match; macro precision/recall 100%
- Enterprise Phase 2 synthetic suite: 55 cases; ACL leakage 0,
  cross-tenant leakage 0 และ enterprise metrics 1.0
- Enterprise Phase 4 continuous gate: 120 cases pass รวม Track A 40,
  Phase 2 security 55 และ Phase 4 extension 25 cases
- `compileall`, `pip check`, development/production Compose validation,
  deliverable-tree secret scan และ frozen-release verification pass
- Current installed pinned environment audit: `No known vulnerabilities found`;
  ไม่มี `--ignore-vuln` หรือ suppression
- Container daemon, real IdP/KMS/private network และ staging Qdrant ไม่มีใน local
  environment จึงไม่อ้างผล image runtime, encrypted restore หรือ end-to-end SSO

### 5.3 Repository gap-closure evidence — 2026-08-24

Section 5.2 เป็น historical evidence ณ เวลาที่ local daemon ใช้ไม่ได้ รอบ gap closure ล่าสุด
ยืนยัน image build และ least-privilege live runtime แล้ว โดยใช้ image ID
`sha256:f9ccda03a11b20fb2c7a45279906f4feed4598abfccc5f2ac9a5c7d35aa0e54c` และ
effective UID:GID `10001:10001`; read-only root, owned cache tmpfs, capability drop,
no-new-privileges, `/health/live` และ `/health/ready` ผ่าน

Trivy `v0.74.0` พบ 5 Critical และ 29 High findings ใน 19 packages โดยไม่มี fixed version
และไม่มี suppression การลบ install-only `pip`/`ensurepip` ลด 2 fixable High findings จาก
image ก่อนหน้า Local Trivy CycloneDX 1.7 สร้างได้ 257 components/258 dependencies
แต่ Syft `v1.51.0` local attempt เป็น `Not Verifiable` เพราะพื้นที่ไม่พอสำหรับ image extraction;
remote CI artifact job ยังต้องผ่านจริง Container signing, provenance และ admission policy
ยัง deferred จน registry/workload identity/trust-root decisions ครบ Production approval จึง
ยัง blocked ตาม Section 7

## 6. Rollout and Rollback

### Rollout

1. Merge controls with `API_IDENTITY_MODE=development_fixture` only in local development.
2. Configure staging secret mounts and OIDC claim mappings.
3. Deploy a new immutable API image beside the prior version.
4. Restore/ingest into a new versioned collection and run ACL/security gates.
5. Verify the Phase 4 live observability stack, then run representative load/failure
   and backup/restore drills.
6. Shift canary traffic only after Security, Privacy, Operations and Product approval.

### Rollback

- Route traffic to the previous immutable image.
- Switch Qdrant alias/config back to the previous collection; do not mutate it in place.
- Revoke new service credentials/tokens when compromise is suspected.
- Preserve sanitized incident evidence according to retention policy.
- Re-run provider-free and representative evaluation before another canary.

## 7. Completion Criteria

### Repository implementation complete

- OIDC validation/claim mapping/RBAC tests pass.
- Secrets support file injection and ambiguity fails fast.
- Network/security-header/container invariants pass.
- Prompt/tool security and protected-ingestion gates pass.
- Snapshot tooling, manifests and checksum tests pass.
- CI, dependency audit, SBOM and license inventory exist and pass available gates.
- Governance, DR and deployment runbooks are complete as controlled templates.
- Full regression/security suites pass and frozen artifacts are unchanged.

### Enterprise Production approval — external blocking gates

- Phase 4 telemetry/redaction/dashboards/feedback code remains green and its live stack
  is verified in the representative environment.
- SSO and service identity validated with the selected real IdP.
- Secrets manager/KMS, private network, TLS and egress policy verified in staging.
- Qdrant backup encryption/retention and restore drill pass.
- RPO/RTO, RoPA, retention/deletion and cross-border decisions are approved by owners.
- Container/SBOM/signature and critical-vulnerability gates pass on the release image.
- Representative load/failure test meets approved SLO.
- Blue-green/canary rollback is exercised end to end.
- Shared limiter/job state and scalable authorization-aware sparse retrieval are in place
  before multiple API replicas.

## 8. External Decisions Not Invented by This Plan

- Identity provider and exact claim names/group IDs
- Cloud/on-prem platform, region and private-network topology
- TLS certificate authority and ingress product
- Secrets manager/KMS product and rotation period
- Backup destination, encryption key, retention, RPO and RTO
- Data Controller/Processor roles, lawful basis, retention and cross-border assessment
- Production SLO/concurrency profile and incident owners

The repository will expose validated configuration seams and fail fast when production
values are absent; it will not embed guessed organization policy as if it were approved.
