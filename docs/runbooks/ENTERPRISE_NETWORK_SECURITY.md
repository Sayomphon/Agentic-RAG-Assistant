# Enterprise Network Security Runbook

สถานะ: `REFERENCE_IMPLEMENTED — ENVIRONMENT_VALIDATION_PENDING`

Production overlay ที่ `deploy/compose/docker-compose.production.yml` ไม่ publish API
หรือ Qdrant port: API อยู่ทั้ง `edge` และ internal `data` network ส่วน Qdrant อยู่ `data`
เท่านั้น External ingress/gateway จึงเป็นจุด TLS และ policy enforcement ที่องค์กรควบคุม

## Required controls

- Ingress: TLS 1.2+; certificate จากองค์กร; redirect/deny cleartext; request-body และ
  connection limits; ส่ง `Host` ที่อยู่ใน `API_TRUSTED_HOSTS`
- API: expose เฉพาะ gateway/security group; OIDC Bearer; no direct Internet ingress;
  health/metrics จำกัดเฉพาะ operations network
- Qdrant: ไม่มี public IP/host port; API key บังคับใช้; อนุญาต ingress จาก API/backup
  workload เท่านั้น; ใช้ TLS/mTLS เมื่อข้าม host, subnet หรือ trust zone
- Egress จาก API: allowlist เฉพาะ approved OpenAI endpoint, OIDC issuer/JWKS, Qdrant
  private endpoint, DNS/NTP และ approved telemetry endpoint; deny all อื่น
- Egress จาก Qdrant: deny by default ยกเว้น backup/monitoring control ที่จำเป็น
- Secrets: API รับผ่าน mounted files; Qdrant key ต้องมาจาก workload secret manager
  ห้ามเก็บใน image, Compose file, shell history หรือ CI artifact

## Deployment verification

1. Render merged Compose config แล้วตรวจว่าไม่มี Qdrant/API host port และไม่มี POC identity
2. ตรวจ network policy/security groups จาก deployed environment ไม่ใช่ YAML อย่างเดียว
3. ทดสอบ invalid Host, HTTP cleartext, expired/wrong-audience token, direct Qdrant access,
   blocked egress และ secret rotation
4. เก็บผลเป็น aggregate status/latency/error code เท่านั้น

Environment gates ที่ยังค้าง: TLS certificate/ingress, firewall/security-group evidence,
Qdrant TLS เมื่อข้าม trust zone และ production egress-deny test
