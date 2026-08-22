# Service Account and Workload Identity Policy

สถานะ: `POLICY_TEMPLATE — SECURITY/PLATFORM_APPROVAL_PENDING`

- ใช้ workload identity/service account แยกสำหรับ API runtime, ingestion, backup/restore,
  deployment และ observability ห้ามแชร์ human account หรือ credential ข้าม environment
- API runtime มี read/search Qdrant permission; ingestion มี create/upsert/tombstone เฉพาะ
  approved collection/tenant scope; backup มี snapshot/read storage; restore แยก role และ
 ต้องได้รับ just-in-time elevation/change approval
- OpenAI credential จำกัด project/model/budget/rate ตาม environment และไม่ใช้ key ส่วนบุคคล
- OIDC application registration ใช้ audience เฉพาะระบบ; ingestion role map แบบ explicit;
  unknown role/group/tenant ไม่ได้รับสิทธิ์
- Secret มาจาก approved KMS/secret manager ผ่าน mounted file หรือ workload federation,
  rotate ตาม policy และทันทีเมื่อสงสัย compromise; ห้ามส่งผ่าน Git, image, ticket/chat,
  CI log, command argument หรือ artifact
- Break-glass account ต้องมี owner, MFA, expiry, alert และ post-use review; disabled by default
- อย่างน้อยรายไตรมาสตรวจ unused identity, stale key, excessive permission, failed auth,
  cross-environment access และ restore-role usage

Approval fields: Platform Owner `PENDING`; Security `PENDING`; Data Owner `PENDING`;
rotation SLA `PENDING`; access-review cadence/owner `PENDING`
