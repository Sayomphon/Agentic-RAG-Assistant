# Enterprise Deployment and Rollback Runbook

สถานะ: `REFERENCE_IMPLEMENTED — PLATFORM_EXECUTION_PENDING`

Deployment ใช้ immutable image digest และ versioned Qdrant collection/alias เสมอ
ตัวอย่าง Kustomize base เป็น default-deny และ intentionally non-runnable จน platform overlay
แทน example host/digest, inject Secret, TLS ingress และ explicit egress policy

## Pre-deployment gates

1. Full tests/regression/ACL suite, dependency audit, SBOM, image scan/signature ผ่าน
2. OIDC issuer/audience/claim mappings ทดสอบกับ staging IdP
3. Secret mounts/KMS rotation, trusted hosts, TLS ingress และ network policy ผ่าน
4. Backup/restore drill และ rollback collection พร้อม
5. Phase 4 telemetry/alerts และ SLO thresholds พร้อม
6. Change owner, Security, Data Owner และ SRE approve release-readiness record

## Blue-green procedure

1. Build/sign image digest และ provision `green` Deployment โดยไม่รับ production traffic
2. Ingest/index ไป collection version ใหม่ ห้าม mutate active collection ระหว่าง validation
3. รัน health/readiness, synthetic query, OIDC negative tests, ACL leakage suite และ smoke load
4. ส่ง canary traffic แบบ bounded; เปรียบเทียบ error rate, p95/p99, not-found และ saturation
5. เปลี่ยน Service selector/traffic weight และ Qdrant alias ด้วย reviewed atomic change
6. คง `blue` image และ previous collection ตลอด rollback window; ห้ามลบทันทีหลัง cutover

## Rollback triggers and procedure

Trigger ได้แก่ auth/ACL leakage ใด ๆ, elevated error/timeout, SLO breach, corrupt citations,
ingestion mismatch หรือ security control unavailable จากนั้น freeze deploy/ingestion,
route traffic กลับ blue, restore previous collection alias, rotate credential หากเกี่ยวข้อง,
verify health + ACL suite และเปิด incident process ห้าม roll forward เพื่อกลบ leakage

Schema/API change ต้อง backward-compatible อย่างน้อยหนึ่ง rollback window; migration ที่
irreversible ต้องมี tested reverse/data-restore plan ก่อน deploy

## Platform-specific IaC boundary

Terraform/OpenTofu สำหรับ VPC/VNet, KMS, registry, cluster, WAF, DNS, database/storage และ
remote state จะสร้างได้หลัง owner เลือก cloud/region/topology เท่านั้น State ต้อง encrypt,
lock, version, restrict by workload identity และแยก environment ห้าม invent provider/region
หรือ apply infrastructure จาก reference นี้
