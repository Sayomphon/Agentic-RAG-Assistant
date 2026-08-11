# Track A M2–M5 Execution Guide

> Status: implementation/runbook only. การมี Runner และ Test ผ่านไม่ได้แปลว่า
> Track A ได้รับอนุมัติ ต้องสร้าง Official Evidence, ทำ Human/Product review
> และผ่าน R4/M5 ตามลำดับก่อนเสมอ

## 1. Operating model

ทุก Milestone ใช้วงจรเดียวกัน:

```text
Plan
→ Precondition check
→ Execute one bounded stage
→ Verify machine-readable output
→ Human review when required
→ Commit versioned evidence
→ Continue to the next gate
```

ข้อห้าม:

- ห้ามแก้หรือเขียนทับ Artifact v1/v2
- ห้ามลด Non-waivable threshold
- ห้ามบันทึก Raw query, answer, snippet, prompt หรือ credential ใน Git
- ห้ามใช้ Provider failure เป็น Quality result
- ห้ามสร้าง Human/Product approval แทนผู้มีอำนาจจริง
- ห้ามออก Decision Record หาก R4 v3 ยังไม่เป็น `APPROVE*`

## 2. Runtime profile

Official M2–M5 ต้องใช้ Candidate Profile เดียวกันทุกขั้น:

```bash
export RETRIEVAL_PROFILE=track_a_balanced_v2
export SEARCH_MODE=hybrid
export CANDIDATE_K=10
export TOP_K=6
export HYBRID_MIN_COSINE=0.2
export RERANKER_ENABLED=true
export RERANKER_MIN_SCORE=0.01
export RERANKER_BATCH_SIZE=4
export RERANKER_MAX_LENGTH=128
export RERANKER_TIMEOUT_SECONDS=10
export RERANKER_FAILURE_POLICY=fail_closed
export RERANKER_FALLBACK_ENABLED=true
export RERANKER_FALLBACK_MIN_SCORE=0.01
export MAX_CONTEXT_CHARS=6000
```

ก่อน Official run ต้อง Commit implementation ให้เรียบร้อย, อยู่ Branch
`fix/track-a-closure`, Working tree สะอาด และไม่มี output ของ Evidence
version ที่กำลังจะรัน

## 3. M2 — R3 v5 evidence

R3 v3 ถูกเก็บเป็น Historical failed evidence หลัง Answer gate พบ 4
answerable cases ที่ bounded citation repair fail closed ส่วน R3 v4 ลดเหลือ
2 answer blockers แต่ Thai language gate ยังไม่ผ่าน R3 v5 จึงเพิ่ม explicit
target language และ deterministic per-claim filtering โดยไม่เขียนทับ v3/v4

### 3.1 Plan and preflight

```bash
venv/bin/python -m src.evaluation.run_track_a_r3_suite \
  --preflight --evidence-version v5
```

Preflight ตรวจ:

- R0/R1 historical evidence
- Profile และ Effective runtime config
- Branch และ Clean worktree
- Source commit/source-tree identity
- v5 output paths ต้องยังไม่มี

### 3.2 Component ablation

Prepared cache ผูกกับ Dataset, Corpus, Keyword/Fusion configuration,
Reranker revision, Batch size และ `max_length` หากค่าใดเปลี่ยนจะ Cache miss
และ Recompute ใหม่ ห้ามนำ 512-token scores มาใช้รับรอง 128-token profile

เมื่อ Query embedding transfer ได้รับอนุมัติ:

```bash
venv/bin/python -m src.evaluation.run_track_a_ablation \
  --evidence-version v5 \
  --allow-query-embeddings
```

### 3.3 End-to-end answer evaluation

คำสั่งนี้ส่ง Evaluation questions, Retrieved snippets และ Generated responses
ไปยัง Provider จึงต้องได้รับ Data-boundary approval ก่อน:

```bash
venv/bin/python -m src.evaluation.run_track_a_answer_eval \
  --evidence-version v5 \
  --allow-answer-evaluation \
  --allow-knowledge-snippets
```

Published artifacts ไม่มี Raw content ส่วน Human-review bundle อยู่ที่:

```text
.cache/track-a-r3-human-review-v4.json
```

และต้องมี Owner-only permission

### 3.4 Performance and failure paths

```bash
venv/bin/python -m src.evaluation.run_track_a_performance \
  --evidence-version v5
```

v5 วัด 12 scenarios รวม:

- Primary/Secondary cold และ warm
- Selected Candidate 10 และ stress Candidate 30
- Reranker disabled
- Primary timeout → Secondary
- Both fail → Fail closed
- Concurrent Busy policy
- Citation repair สำเร็จภายในหนึ่งครั้ง
- Citation repair ล้มเหลวแล้ว Fail closed

### 3.5 Verify complete bundle

```bash
venv/bin/python -m src.evaluation.run_track_a_r3_suite \
  --verify-bundle --evidence-version v5
```

Verifier ตรวจ Schema, Dataset/Corpus/Profile/Source identity, A0–A7,
40 answer cases, อย่างน้อย 20 Human-review cases, Provider failure count,
Performance matrix, Hash cross-reference, Symlink, Permission และ Raw-data
boundary

## 4. M3 — Human, Product and Risk approval

ให้เตรียม Candidate JSON ใต้ `.cache` เท่านั้น แล้ว Publish ผ่าน Validator:

```bash
venv/bin/python -m src.evaluation.run_track_a_approval \
  --publish-human .cache/track-a-human-review-candidate.json

venv/bin/python -m src.evaluation.run_track_a_approval \
  --publish-product .cache/track-a-product-approval-candidate.json
Human review ต้อง:

- ตรงกับ Required case IDs และลำดับจาก R3 v5
- อย่างน้อย 20 cases
- ทุก Case เป็น `PASS` หรือ `PASS_WITH_NOTE` ก่อนสถานะ `APPROVED`
- มี Independent Domain reviewer
- อ้าง Answer evidence hash และ Private bundle ถูกต้อง

Product approval ต้อง:

- อ้าง `track_a_balanced_v2`
- มี R3 v5 Ablation/Answer/Performance และ Human approval hashes ครบ
- บันทึก Intended environment, Limitations และ Rollback triggers
- มี Independent Product/Business owner

ถ้า Performance gate ไม่ผ่านแต่เป็น Waivable risk:

```bash
venv/bin/python -m src.evaluation.run_track_a_approval \
  --publish-risk .cache/track-a-risk-candidate.json
```

Risk Acceptance ใช้ได้เฉพาะ `R3 performance` หรือ
`Secondary quality limitation` และต้องมี Expiry, Compensating controls,
Monitoring/Rollback thresholds, Owner, Independent approver และ Remediation
backlog

ตรวจ Approval package:

```bash
venv/bin/python -m src.evaluation.run_track_a_approval \
  --verify-published
```

## 5. M4 — Phase 0 v3 and R4 closure

### 5.1 Freeze Phase 0 v3

หลัง Code/Tests/Profile final และ Working tree สะอาด:

```bash
venv/bin/python -m src.evaluation.run_phase0_v3 \
  --initialize-manifest
```

Review และ Commit manifest ก่อนรัน Evaluation จากนั้น:

```bash
venv/bin/python -m src.evaluation.run_phase0_v3 \
  --modes keyword semantic hybrid \
  --allow-query-embeddings
```

Result writer ปฏิเสธการเขียนทับ Artifact ที่มีอยู่

### 5.2 Calculate R4 v3

```bash
venv/bin/python -m src.evaluation.run_track_a_closure_v3 \
  --write-r4-report
```

R4 v3 ตรวจเพิ่ม:

- Historical v2 byte-for-byte เทียบกับ Accepted Git commit
- Failed R3 v3 byte-for-byte เทียบกับ Failed-evidence Git commit
- Failed R3 v4 byte-for-byte เทียบกับ Failed-evidence Git commit
- R3 v5 Source tree ตรงกับ Phase 0 v3 Source tree
- Runtime/Profile identity ตรงกัน
- Human/Product approvals ผ่าน
- Risk ใช้กับ Waivable performance gate เท่านั้น
- Phase 0 v3 มี Keyword/Semantic/Hybrid และ Runtime health ไม่ degrade

Outputs:

```text
artifacts/releases/track-a-v1.0.0/track_a_closure_assessment_v3.json
artifacts/releases/track-a-v1.0.0/track_a_closure_report_v3.md
```

## 6. M5 — Closure authorization

ผู้มีอำนาจเตรียม Aggregate authorization JSON ที่:

```text
.cache/track-a-m5-authorization.json
```

ข้อมูลต้องมี Decision ID, Date, Independent authorizer, Tag candidate,
R3 v2→v5 summary, Failed R3 v3/v4 resolutions, Phase 0 v2→v3 summary
และ Performance discrepancy resolution

Publish:

```bash
venv/bin/python -m src.evaluation.run_track_a_authorization \
  --authorize .cache/track-a-m5-authorization.json
```

Verify:

```bash
venv/bin/python -m src.evaluation.run_track_a_authorization \
  --verify-published
```

M5 จะ Rebuild R4 v3 จาก Evidence ปัจจุบันก่อนอนุญาต และสร้าง:

```text
docs/TRACK_A_DECISION_RECORD_V2.json
docs/TRACK_A_DECISION_RECORD_V2.md
```

Decision Record ผูกกับ Exact source commit, Closure hash, Approved profile,
Accepted Risk IDs และ Tag candidate หาก Evidence หรือ Source เปลี่ยน
Authorization เดิมจะไม่ผ่าน Verification

## 7. Verification after every change

Focused tests ก่อน แล้วจึง Full gates:

```bash
SEARCH_MODE=keyword venv/bin/python -m unittest discover -s tests -v
SEARCH_MODE=keyword venv/bin/python -m src.evaluation.regression
SEARCH_MODE=keyword venv/bin/python -m unittest \
  tests.test_retriever_contract -v
venv/bin/python -m compileall -q src tests
git diff --check
```

หาก Gate ใดล้ม:

```text
Stop
→ เก็บ Failed version เป็น Historical evidence
→ กลับไป Root-cause/Remediation
→ สร้าง Evidence version ใหม่
→ ห้ามแก้ Artifact เดิมย้อนหลัง
```
