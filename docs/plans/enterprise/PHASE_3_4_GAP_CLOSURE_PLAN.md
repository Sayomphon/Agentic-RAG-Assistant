# Track B — Phase 3/4 Gap Closure Plan

**Status:** `LOCAL_RUNTIME_VERIFIED — REPRESENTATIVE_GATES_DEFERRED`
**Prepared:** 2026-08-22
**Baseline commit:** `c63667177928024fd015cef672e9c13601c826c5`
**Scope:** Phase 3 API/Production Runtime and Phase 4 Observability/Continuous Evaluation

## 1. Verified Starting Point

Phase 3 และ Phase 4 ไม่ได้อยู่ในสถานะ Not Started ตามข้อความ historical ใน parent
plan v2.1 แล้ว โค้ดปัจจุบันมี shared application service, FastAPI v1, trusted identity
boundary, bounded runtime controls, background ingestion jobs, non-root container config,
manual OpenTelemetry, bounded Prometheus metrics, local Collector/Tempo/Prometheus/Grafana
profile, 120-case continuous catalog, CI quality gate และ content-free feedback intake

หลักฐานก่อนเริ่ม gap closure:

- Phase 3 merge: `cc013521521f54233a8986094a82cff189a8fe47`
- Phase 4 merge: `7472ec9`
- Full provider-free suite: 446 tests passed, 1 opt-in live-Qdrant test skipped
- Keyword regression: 15/15 exact match
- Phase 2 security evaluation: ACL leakage = 0, cross-tenant leakage = 0
- Phase 4 continuous v1: 120 cases, 17/17 gates passed
- Base และ production Compose configuration parse successfully
- Current GitHub quality and security workflows passed on `main`

หลักฐานเหล่านี้ยืนยัน repository implementation แต่ไม่แทน live Docker/observability,
real-provider, representative-load, production SLO หรือ Human business approval

## 2. Gap and Impact Assessment

| Gap | Classification | Impact | Decision |
|---|---|---|---|
| Parent plan v2.1 ยังบอกว่า Track B deferred/not started | Documentation drift | ผู้ตรวจอาจตัดสินสถานะผิดและ DoD ข้อ documentation alignment ไม่ผ่าน | แก้ด้วย current-state addendum โดยคง historical text |
| Phase 3 container build/effective UID/live health ยังไม่มีหลักฐานจากเครื่องนี้ | Environment evidence | ยังประกาศ Phase 3 แบบ unconditional ไม่ได้ | Verify เมื่อ Docker daemon พร้อม; ห้ามแก้ runtime เพื่อซ่อน gate |
| Phase 4 live trace export, scrape, Tempo lookup และ Grafana render ยังไม่มีหลักฐานจากเครื่องนี้ | Environment evidence | ยังอ้าง observability stack ว่ารันจริงไม่ได้ | Verify ด้วย opt-in Compose profile เมื่อ Docker พร้อม |
| Continuous evaluation v1 ไม่มี extension `nDCG@K` ทั้งที่ parent plan P4-07 กำหนด | Repository implementation | Ranking regression บางรูปแบบอาจไม่ถูก quality gate จับ | เพิ่ม catalog/evidence v2 แบบ additive |
| ไม่มี committed Phase 4 aggregate execution evidence pair | Evidence lifecycle | ผล runner reproducible แต่ audit trail กระจัดกระจายอยู่ใน completion text/CI log | สร้าง v2 aggregate-only evidence; ไม่ถือเป็น production approval |
| Model-based, Human review, representative latency/SLO และ production feedback promotion | External/operational | Enterprise Production approval ยังไม่ได้ | Defer จนมี data-boundary approval, representative traffic และ accountable reviewers |

## 3. Execution Gates

### Gate 1 — Documentation alignment

1. เพิ่ม current implementation addendum ใน parent plan
2. อ้าง Phase 3/4 implementation plans และ gap-closure plan นี้
3. ระบุ conditional/live gates แยกจาก repository completion

Verification: Markdown links resolve, `git diff --check` ผ่าน และ historical/frozen
artifacts ไม่เปลี่ยน

### Gate 2 — Phase 3 re-verification

1. รัน application/API/runtime/ingestion/container focused tests
2. ตรวจ OpenAPI และ in-process liveness/readiness failure behavior
3. ตรวจ `docker compose config --quiet`
4. หาก Docker daemon ใช้ไม่ได้ ให้บันทึก `Not Verifiable` สำหรับ image build,
   effective UID และ live container health

ไม่มี Phase 3 code change หาก focused evidence ยังผ่าน เพราะการเพิ่ม implementation ซ้ำ
จะเพิ่ม complexity โดยไม่ปิด operational gate

### Gate 3 — Phase 4 deterministic gap closure

1. คง Phase 4 extension v1 และ catalog manifest v1 แบบ immutable
2. เพิ่ม catalog manifest v2 ที่อ้าง source datasets เดิมพร้อม hash เดิม
3. เพิ่ม aggregate `nDCG@K` และ blocking threshold จาก measured baseline
4. เพิ่ม focused tests สำหรับ metric, v2 identity, aggregate-only output และ gate failure
5. สร้าง JSON/Markdown evidence v2 ผ่าน provider-free runner

Impact: เปลี่ยนเฉพาะ offline evaluation/CI gate; request path, retrieval ranking และ
API contract ไม่เปลี่ยน Rollback ทำได้โดยกลับไปใช้ continuous v1 โดยไม่มี data migration

### Gate 4 — Final verification

รันตามลำดับ:

1. focused Phase 3 และ Phase 4 tests
2. Phase 4 continuous v2
3. full unittest discovery และ keyword regression
4. Retriever contract และ Phase 2 security evaluation
5. compile, dependency, Compose, secret และ frozen-release checks
6. diff review เพื่อยืนยันว่าไม่มี raw query/answer/snippet/identity ใน published report

## 4. Deferred Operational Gates and Triggers

| Gate | Trigger | Required evidence |
|---|---|---|
| Phase 3 live container | Docker-compatible daemon และ image pull/build access พร้อม | successful build/start, UID/GID 10001, liveness and readiness result |
| Phase 4 live stack | Docker profile พร้อมและอนุมัติเปิด OTLP | collector health, Prometheus target up, trace found in Tempo, four dashboards loaded |
| Model-based evaluation | อนุมัติ flags สำหรับ query/answer/snippet transfer | versioned aggregate result, judge model/prompt/version and review record |
| Human business review | Domain/Product reviewers และ representative cases พร้อม | correctness/policy/usability verdict with accountable sign-off |
| Production SLO | representative Thai enterprise load/environment พร้อม | p50/p95/p99, error/fallback/cost budgets and owner-approved SLO |
| Feedback promotion | consented/anonymized candidate และ Human triage พร้อม | new dataset version/manifest; no direct mutation from feedback store |

## 5. Completion Rule

Gap closure นี้ถือว่า repository-complete เมื่อ Gate 1–4 ที่ไม่พึ่ง external environment
ผ่านทั้งหมด ส่วน live/representative gates ต้องคงสถานะ `Not Verifiable` หรือ `Deferred`
จนมีหลักฐานจริง ห้ามใช้เพียงการมี Docker/telemetry/config file เป็นหลักฐานว่า runtime
หรือ Production approval เสร็จแล้ว

## 6. Completion Record

Repository-addressable gates completed on 2026-08-22:

- Phase 3 focused application/API/runtime/ingestion/container tests: 53/53 passed
- Phase 4 focused observability/evaluation/feedback tests: 32/32 passed
- Full provider-free discovery after final change: 462 passed, 1 opt-in live-Qdrant
  integration test skipped
- Keyword regression: 15/15 exact match
- Retriever contract: 9/9 passed
- Phase 2 synthetic security suite: ACL leakage = 0, cross-tenant leakage = 0
- Phase 4 continuous v2: 120 cases, 19/19 gates passed, extension `nDCG@6 = 1.0`,
  protected Phase 2 `nDCG@10 = 1.0`
- compile, `pip check`, base Compose, production Compose with validation-only
  deployment placeholders, frozen-release and tracked-secret checks: passed
- Frozen v1 manifests, Phase 4 extension v1 และ Track A release artifacts: unchanged

Live operational gates closed on 2026-08-22:

- Phase 3 image built as
  `sha256:38a562b39df492f45ea51db2d706e16c001a214df42c60b04b311ac9d6953ea0`;
  configured/effective UID/GID `10001:10001`; API/Qdrant healthy; live and ready HTTP 200
- Phase 4 content-free trace passed API → Collector → Tempo lookup; Prometheus target
  `agentic-rag-api` is up with value 1; Grafana rendered all four dashboard sets

Deferred operational evidence remains:

- model-based evaluation, Human business review, representative SLO and feedback
  promotion: `Deferred` until the triggers in Section 4 are met
