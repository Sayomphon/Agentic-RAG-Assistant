# PDPA and Enterprise Data Governance Template

สถานะ: `TEMPLATE_IMPLEMENTED — OWNER/LEGAL_APPROVAL_PENDING`
Version: `phase5-v1`

เอกสารนี้เป็น engineering control template สำหรับบริบทองค์กรไทย ไม่ใช่คำวินิจฉัยทางกฎหมาย
Production ต้องให้ Data Controller, DPO/Legal, Security และ Business Owner เติม/อนุมัติ
ก่อนเปิดข้อมูลจริง

## 1. Data inventory และ RoPA

| Data set / flow | Possible data subjects | Purpose | Controller / processor | Classification | Legal basis | Retention | System of record | Cross-border | Owner/status |
|---|---|---|---|---|---|---|---|---|---|
| Authoritative documents | Employee/customer/vendor ตาม use case | Enterprise knowledge retrieval | `PENDING` | `PENDING` | `PENDING_LEGAL_REVIEW` | `PENDING` | `PENDING` | `PENDING` | `PENDING` |
| Chunk/metadata/vector | Derived from approved documents | Search/indexing | `PENDING` | Inherit source, never lower | `PENDING_LEGAL_REVIEW` | Linked to source lifecycle | Qdrant | Provider/region decision pending | `PENDING` |
| User query and answer | Authenticated users; may contain personal data | Answer request | `PENDING` | `PENDING` | `PENDING_LEGAL_REVIEW` | No raw application log by default | None/approved conversation store | OpenAI path only after approval | `PENDING` |
| Identity claims | Workforce/customer identity | Authentication/authorization | `PENDING` | Restricted | `PENDING_LEGAL_REVIEW` | Token lifetime; no raw token persistence | IdP | IdP region pending | `PENDING` |
| Operations metadata | Operators/users in pseudonymous form | Reliability/security audit | `PENDING` | Internal | `PENDING_LEGAL_REVIEW` | `PENDING` | Approved telemetry store | `PENDING` | `PENDING` |
| Backup snapshot | Same sensitivity as indexed source | DR | `PENDING` | Inherit highest contained class | `PENDING_LEGAL_REVIEW` | `PENDING` | Encrypted object storage | `PENDING` | `PENDING` |

ห้ามถือว่า hash/pseudonymous identifier เป็น anonymous data โดยอัตโนมัติ การจัดประเภทต้องดู
ความสามารถในการเชื่อมกลับกับบุคคลและข้อมูลประกอบในองค์กร

## 2. Processing and data-flow decisions

1. Source owner อนุมัติ purpose, audience, tenant, classification, ACL, effective dates
2. Ingestion ตรวจ path, metadata, prompt/data-poisoning indicators ก่อน embedding
3. Corpus transfer ไป external embedding provider ต้องมี `--allow-corpus-embeddings`
4. Enterprise retrieval filter tenant/classification/ACL/lifecycle ก่อน candidate creation
5. Query/snippet/answer transfer ต้องผ่าน existing explicit evaluation/runtime boundaries
6. Logs, reports และ published artifacts ห้ามมี raw query, body, prompt, token, credential
   หรือ raw provider error
7. Backup inherit classification สูงสุดและต้อง encrypt ด้วย organization KMS

## 3. Retention and deletion schedule

Owner ต้องกำหนด period/event trigger แยกสำหรับ source, vector/chunk, query/answer,
job report, audit log และ backup โดยบันทึกเหตุผลทางธุรกิจ/กฎหมาย การลบ source ต้อง propagate:

1. Freeze/legal-hold check
2. Remove or version source in system of record
3. Ingest tombstone to Qdrant and verify protected retrieval returns no evidence
4. Invalidate local embedding/context/cache artifacts containing derived content
5. Expire backups ตาม approved retention; ห้ามแก้ immutable backup กลางรอบ
6. Record deletion evidence ด้วย IDs/counts/checksums เท่านั้น

`hard delete` ใช้เมื่อ policy/DSR กำหนดและได้รับ approval; default ingestion ยังคงเป็น
`tombstone` เพื่อ auditability

## 4. Data-subject request workflow

รับคำขอผ่าน approved privacy channel → verify identity/authority → ค้น system of record
และ derived stores → legal hold/exception review → correct/delete/restrict → re-index/verify →
ตอบภายใน SLA ที่ Legal กำหนด ห้ามใช้ RAG answer เป็นหลักฐานเดียวในการค้นข้อมูลของบุคคล

## 5. Cross-border and provider review

ก่อนส่ง query, snippet, corpus หรือ evaluation answer ไป provider ให้บันทึก region,
subprocessors, transfer mechanism, retention/training setting, encryption, deletion,
incident notification, contractual terms และ approved data classes หาก decision ยังไม่ครบ
ให้ใช้ keyword/local path หรือ deterministic not-found แทน

## 6. Approval record

- Business purpose owner: `PENDING`
- Data Controller/Data Owner: `PENDING`
- DPO/Legal: `PENDING`
- Security: `PENDING`
- Provider/data-boundary decision version: `PENDING`
- Retention/deletion schedule version: `PENDING`
- Approval date / next review: `PENDING`
