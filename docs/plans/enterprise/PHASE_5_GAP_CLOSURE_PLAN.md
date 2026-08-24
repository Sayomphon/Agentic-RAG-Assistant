# Track B — Phase 5 Gap Closure Plan

**Status:** `REPOSITORY COMPLETE — PRODUCTION BLOCKED`
**Prepared:** 2026-08-22
**Executed through:** 2026-08-24
**Baseline commit:** `509facba693eb1edfb953b4784f642aa026e4c27`
**Scope:** repository-addressable gaps in `P5-08`, `P5-09` and `P5-11`

## 1. Verified Starting Point

Phase 5 ไม่ได้อยู่ในสถานะ Not Started แล้ว โค้ดปัจจุบันมี OIDC claim verification,
server-owned RBAC mappings, mounted-file secrets, network/security headers, guarded Qdrant
snapshot/restore, prompt-injection screening, provider-safe load harness, deployment references,
security documentation และ Python dependency/SBOM gates อยู่แล้ว

หลักฐาน fresh baseline บน commit ข้างต้น:

- Full provider-free suite: 462 tests passed; one opt-in live-Qdrant test skipped
- Focused Phase 5 suite: 39/39 tests passed
- Keyword regression: 15/15 exact match; macro precision/recall 100%
- Phase 2 synthetic security suite: ACL leakage 0 และ cross-tenant leakage 0
- Phase 4 continuous v2: 120 cases; 19/19 gates passed
- `compileall`, `pip check`, base/production Compose validation, tracked-tree secret scan,
  frozen Track A release verification และ `git diff --check` passed
- GitHub `quality-security` และ `Enterprise Quality Gates` ของ baseline commit passed
- Local Docker image/runtime และ Phase 4 live stack เคย verify บน commit `24d731e`;
  target-environment verification ยังเป็น release gate แยกต่างหาก
- Worktree มี pre-existing untracked `AGENTS.md` และ `CLAUDE.md`; งานนี้ห้ามแก้หรือ
  รวมสองไฟล์ดังกล่าวใน delivery scope

ผลข้างต้นยืนยัน repository implementation และ local engineering evidence เท่านั้น ไม่ใช่
Enterprise Production approval

## 2. Gap and Impact Assessment

| Gap | Plan mapping | Risk / impact | Decision |
|---|---|---|---|
| Release-readiness เป็น static JSON; ค่า `production_release_allowed` ยังไม่ผูกกับสถานะและ evidence ของทุก gate | `P5-09`, `P5-11` | Manual drift อาจอนุญาต release ทั้งที่ gate ยัง pending | เพิ่ม fail-closed validator และ CLI |
| Kubernetes reference ใช้ all-zero image digest และ example endpoints แต่ static test ตรวจเพียงรูปแบบ digest | `P5-09` | Placeholder อาจถูกเข้าใจผิดว่า deployable production manifest | Validator ต้อง reject placeholder ก่อน release |
| Main-branch CI ยังไม่ build/scan release image และไม่เก็บ image SBOM/scan evidence | `P5-08`, Section 20.2 | Python audit ไม่ครอบคลุม OS package/image layer; release evidence ไม่ครบ | เพิ่ม isolated container supply-chain job |
| Image signing/registry attestation ยังไม่มี registry, trust root และ admission-policy decision | `P5-08` | การเดา registry/KMS จะสร้าง security policy ที่ owner ไม่ได้อนุมัติ | Defer; CI เตรียม digest/SBOM/scan inputs เท่านั้น |
| OIDC/KMS/TLS/private network/restore/PDPA/SLO/canary ยังต้องใช้ target environment และ accountable owners | `P5-01`–`P5-06`, `P5-10`, `P5-11` | Unit tests หรือ local Compose แทน production proof ไม่ได้ | Keep blocked/deferred with explicit triggers |

## 3. Execution Gates

ทุก Gate ต้องเริ่มด้วย impact check, เปลี่ยน concern เดียว และผ่าน focused verification
ก่อนขยับ Gate ถัดไป

### Gate 1 — Executable release-readiness admission

1. เพิ่ม immutable domain model และ strict loader สำหรับ readiness record
2. Require unique known check IDs, bounded owners, explicit blocking status และ evidence
   references เมื่อ gate เป็น `passed`
3. Derive overall/production status จาก checks; ห้ามเชื่อ boolean ที่ไม่สอดคล้องกัน
4. เพิ่ม `--require-ready` CLI สำหรับ release pipeline โดย current pending record ต้อง exit
   non-zero แบบ content-free
5. Reject unresolved production deployment placeholders รวม all-zero digest และ
   `example.invalid`

**Impact:** ไม่เปลี่ยน runtime request path; เพิ่มเฉพาะ pre-release control อ่านไฟล์แบบ
read-only Rollback ได้โดยถอด CLI/workflow gate โดยไม่มี data migration

**Focused verification:** valid pending record, inconsistent approval, missing/unknown/duplicate
checks, passed-without-evidence, unsafe evidence path และ placeholder deployment cases

### Gate 2 — Container build, vulnerability scan and SBOM evidence

1. เพิ่ม main-branch/PR job แยกจาก Python quality job
2. Build image โดยไม่มี production secret และ verify non-root/read-only-compatible runtime
3. Scan OS/library vulnerabilities; main/PR CI retain report-only evidence และ production
   admission ต้อง block เมื่อยังมี unresolved Critical/High finding
4. Generate image-level CycloneDX SBOM และ retain SBOM/scan result เป็น CI artifact
5. Pin every third-party GitHub Action to a full commit SHA และใช้ least privilege

**Impact:** CI time/storage เพิ่ม Main/PR job ไม่ fail จาก upstream CVE ที่ยังไม่มี fixed
version แต่ห้ามใช้ผลนั้นอนุมัติ production; release admission ยังคง fail closed จน scan gate
มี approved evidence ไม่ push image, ไม่ใช้ production secret และไม่สร้าง signing trust root

**Focused verification:** workflow static contract, local image scan เมื่อ Docker/tooling พร้อม,
artifact names/content boundary และ existing supply-chain tests

### Gate 3 — Evidence alignment and final verification

1. Update readiness record, README, Phase 5 plan addendum และ security inventory ตามผลจริง
2. ห้ามเปลี่ยน external gate เป็น passed หากไม่มี evidence/owner approval
3. รัน focused Phase 5 tests, full suite, regression, Phase 2/4 evaluations, compile,
   dependency audit, Compose, secret scan, frozen-release และ final diff review

## 4. Deferred Production Gates and Triggers

| Gate | Trigger | Required evidence |
|---|---|---|
| Live OIDC/service identity | IdP registration, approved claims/groups and staging issuer ready | Positive/negative token tests, service role, conditional-access and Security sign-off |
| Secrets/KMS rotation | Selected secret manager/KMS and workload identity ready | Mount/injection, rotation and revoked-old-secret test |
| TLS/private network/egress | Platform/region/topology/CA decisions approved | Deployed network policy, cleartext denial, Qdrant isolation and egress-deny evidence |
| Backup/DR | Encrypted off-host target plus owner-approved RPO/RTO ready | Create/download/restore drill, measured RPO/RTO, ACL/schema/point validation |
| PDPA/retention/deletion | Data Controller, DPO/Legal and Data Owner decisions complete | Approved RoPA, retention/deletion and cross-border workflow execution |
| Image signing/attestation | Registry, workload identity, trust root and admission controller selected | Signed immutable digest, verified provenance and admission-policy rejection test |
| Representative load/failure | Approved SLO, traffic shape, corpus/model and target hardware ready | p50/p95/p99, error/fallback budgets and failure drill report |
| Blue-green/canary rollback | Target orchestration/traffic controller and previous release available | End-to-end cutover and rollback with image/collection identity evidence |

## 5. Completion Rule

Gap closure นี้ถือว่า repository-complete เมื่อ Gate 1–3 ผ่านและ current readiness record
ยัง fail closed ต่อ production จน external gates ผ่านจริง งานนี้ห้ามประกาศ
`ENTERPRISE_PRODUCTION_READY` จาก static config, unit tests, local container หรือ generated
document เพียงอย่างเดียว

## 6. Execution Evidence — 2026-08-24

### Gate 1 — implemented and focused-verified

- `src.operations.release_readiness` strict loader derive overall decision จาก exact check set
  และ reject duplicate JSON keys, symlinks, unsafe evidence references และ inconsistent status
- `--require-ready` ตรวจ deployment placeholders และ current record exit 1 แบบ content-free;
  default validation รายงาน 11 blocking checks
- Focused release-readiness/supply-chain suite: 13/13 tests passed

### Gate 2 — repository controls implemented; remote CI proof pending

- Dockerfile และ Compose external images ใช้ nonzero immutable digest; GitHub Actions ใช้
  full 40-character commit SHA
- Local image build สำเร็จเป็น
  `sha256:f9ccda03a11b20fb2c7a45279906f4feed4598abfccc5f2ac9a5c7d35aa0e54c`,
  configured/effective UID:GID `10001:10001`
- Read-only root, owned cache tmpfs, dropped capabilities, no-new-privileges และ live/ready
  endpoints ผ่าน; live run พบและแก้ cache tmpfs ownership regression ก่อนเพิ่ม test guard
- Trivy `v0.74.0` image scan: 5 Critical, 29 High, 0 fixable Critical/High,
  19 affected packages ไม่มี suppression และ production ยังคง blocked
- Trivy fallback image CycloneDX 1.7: 257 components, 258 dependencies; raw temporary reports
  ถูกลบหลัง aggregate/hash verification
- Local Syft `v1.51.0` runเป็น `Not Verifiable` เพราะ host disk ไม่พอสำหรับ 9.31 GB
  uncompressed image extraction New GitHub container job จึงยังต้องรันจริงเพื่อยืนยัน
  `anchore/sbom-action` artifact; static workflow tests ไม่ถูกนับเป็น execution proof

### Gate 3 — final matrix passed

- Focused Phase 5 suite: 55/55 tests passed
- Full provider-free suite: 471 tests passed; one opt-in live-Qdrant test skipped
- Keyword regression: 15/15 exact match; macro precision/recall 100%
- Phase 2 synthetic security: 55 cases; ACL/cross-tenant leakage 0
- Phase 4 continuous v2: 120 cases; 19/19 gates passed
- `compileall`, `pip check`, `pip-audit --local`, requirements CycloneDX 1.6,
  base/production Compose validation, workflow YAML parse, approved Track A runtime,
  tracked-tree secret scan และ frozen release verification passed
- Current readiness default validation passed และ `--require-ready` exit 1 ตาม 11 blocking
  production checks; Production status ไม่ถูกยกระดับจาก local evidence
