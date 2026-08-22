# Enterprise Backup, Restore and Disaster Recovery Runbook

สถานะ: `IMPLEMENTED_WITH_ENVIRONMENT_GATE`
Version: `phase5-v1`
Owner approval: `PENDING`

Runbook นี้ครอบคลุม Qdrant collection snapshot, document-source recovery และ
re-index procedure โดยไม่ถือว่า backup สำเร็จจนกว่าจะมี encrypted off-host copy
และ restore drill ใน staging ผ่านจริง

## 1. Business recovery decisions

ค่าต่อไปนี้ต้องได้รับอนุมัติจาก Business Owner, Data Owner และ SRE ก่อน production:

- RPO เป้าหมาย: `PENDING_OWNER_DECISION`
- RTO เป้าหมาย: `PENDING_OWNER_DECISION`
- Backup schedule/retention: `PENDING_OWNER_DECISION`
- Recovery owner และ deputy: `PENDING_OWNER_ASSIGNMENT`
- Incident communication owner/channel: `PENDING_OWNER_ASSIGNMENT`
- Backup encryption key/KMS และ key-rotation period: `PENDING_SECURITY_APPROVAL`
- Primary/secondary backup region และ cross-border basis: `PENDING_PDPA_REVIEW`

## 2. Backup procedure

1. ตรวจ Qdrant health, available capacity และ ingestion job ว่าไม่มี schema migration
   ที่กำลังทำงาน
2. สร้าง snapshot และดาวน์โหลดด้วย bounded CLI:

   ```bash
   venv/bin/python -m src.operations.qdrant_snapshots create \
     --collection enterprise_kb_v1 \
     --output-dir .cache/operations/qdrant_snapshots
   ```

3. ตรวจว่าได้ `.snapshot` และ `.manifest.json` permission `0600`; manifest ต้องมี
   SHA-256, byte count, collection, timestamp และ config version เท่านั้น
4. ส่งทั้งคู่ไป encrypted object storage ด้วย workload identity/KMS ขององค์กร
   ห้ามใช้ public bucket, personal drive หรือ commit เข้า Git
5. เปิด object lock/versioning ตาม retention ที่อนุมัติ และบันทึกเฉพาะ backup ID,
   checksum, encryption-key version, start/end time และ status ใน operations evidence
6. ลบ local staging copy ตาม retention หลังยืนยัน remote checksum แล้ว

คำสั่ง `list` แสดงเฉพาะ metadata ที่ไม่ใช่ document content:

```bash
venv/bin/python -m src.operations.qdrant_snapshots list \
  --collection enterprise_kb_v1
```

## 3. Restore validation และ execution

Restore ต้องทำไปยัง collection ใหม่เสมอ ห้ามทับ active source collection

1. ดาวน์โหลด snapshot และ manifest จาก encrypted storage มายัง owner-only directory
2. Validate checksum โดยไม่ mutate Qdrant (เป็น default):

   ```bash
   venv/bin/python -m src.operations.qdrant_snapshots restore \
     --manifest /secure/backup/enterprise_kb_v1.manifest.json \
     --target-collection enterprise_kb_restore_20260822
   ```

3. หลัง Change approval ให้ execute พร้อมพิมพ์ target ซ้ำแบบ exact match:

   ```bash
   venv/bin/python -m src.operations.qdrant_snapshots restore \
     --manifest /secure/backup/enterprise_kb_v1.manifest.json \
     --target-collection enterprise_kb_restore_20260822 \
     --execute-restore \
     --confirm-target enterprise_kb_restore_20260822
   ```

4. หาก target มีอยู่แล้ว CLI จะหยุด ต้องตรวจ scope และเพิ่ม
   `--allow-existing-target` เฉพาะเมื่อ Change record ระบุ destructive impact ชัดเจน
5. ตรวจ collection schema/vector size, point count, tenant/ACL payload fields,
   tombstones และรัน Enterprise Phase 2 security suite กับ restored collection
6. สลับ alias/traffic ได้หลัง Security, Data Owner และ SRE sign-off เท่านั้น

## 4. Source recovery และ re-index

Qdrant snapshot ไม่ทดแทน authoritative document source ให้เก็บ source version,
classification, ACL, effective dates และ ingestion manifest ในระบบเอกสารที่มี versioning
เมื่อ snapshot ใช้ไม่ได้ ให้ provision collection ใหม่แล้ว ingest source version ที่อนุมัติ
ด้วย explicit data-boundary flag จากนั้นเปรียบเทียบ chunk count/content hash และรัน ACL suite
ก่อน cutover

## 5. Failure scenarios

- Qdrant node/storage loss: restore snapshot ไป collection ใหม่และ validate ก่อน alias switch
- Snapshot corrupt/checksum mismatch: quarantine artifact และเลือก previous verified snapshot
- Source repository loss: invoke document-system DR ก่อน re-index; ห้ามใช้ local developer copy
- Credential compromise: revoke/rotate Qdrant key, KMS key และ workload identity ก่อน recovery
- Region outage: activate secondary approved region หลัง cross-border/PDPA gate ผ่าน
- Bad ingestion: stop jobs, preserve audit evidence, restore pre-change snapshot แล้ว replay เฉพาะงานที่อนุมัติ

## 6. Quarterly drill evidence

บันทึก `drill_id`, backup ID/checksum, source/target collection, start/end timestamps,
measured RPO/RTO, point/schema/ACL verification, security-suite result, deviations,
incident owner และ approvals ห้ามบันทึก document body, query, token, API key หรือ raw provider error

สถานะปัจจุบัน: `LIVE_RESTORE_DRILL_PENDING` เนื่องจาก local Docker daemon และ staging
Qdrant/KMS environment ยังไม่ได้ถูกจัดเตรียม
