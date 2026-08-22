# Dependency, Model and License Inventory

สถานะ: `BASELINE_REVIEWED — RELEASE_SCAN/SIGNING_PENDING`
Version: `phase5-v1`

Runtime Python dependencies ถูก direct-pin ใน `requirements.txt`; security tooling แยกใน
`requirements-security.txt` เพื่อไม่ขยาย production image ทุก release ต้องสร้าง CycloneDX
SBOM จาก lock/pin เดียวกับ image, รัน vulnerability audit และให้ Security triage CVE ตาม
exploitability/data exposure—not suppress ทั้ง package หรือ severity

Local Phase 5 audit รอบ 2026-08-22 พบ GitPython 3.1.55 และ image tooling
pip 26.1.2/setuptools 82.0.1; remediation pin เป็น GitPython 3.1.58, pip 26.2 และ
setuptools 83.0.0 โดยไม่มี vulnerability suppression

## Model/runtime items requiring license review

| Component | Identity | Declared license/source | Required release decision |
|---|---|---|---|
| BAAI bge-reranker-v2-m3 | Full commit SHA ใน config | Model card declares Apache-2.0 | Verify model files/card at pinned revision |
| BAAI bge-reranker-base | Full commit SHA ใน config | Model card declares MIT | Verify model files/card at pinned revision |
| Qdrant | Container `v1.18.3-unprivileged` | Apache-2.0 project | Pin image digest and retain notices |
| PyThaiNLP | Python direct pin | Apache-2.0 code | Review each optional corpus/data license separately |
| OpenAI models/API | Configured model and provider terms | Commercial service terms | Legal/DPA/data-region approval; not an OSS license |

Python transitive licenses ให้ดึงจาก generated SBOM และ package metadata แล้ว review
`UNKNOWN`, custom, copyleft และ dual-license entries โดย Legal/Open Source Program Office
ก่อน release; metadata เป็นหลักฐานเริ่มต้น ไม่แทน LICENSE file ของ distribution

## Image integrity and release policy

- Base image และ Qdrant image ต้อง pin digest หลัง vulnerability reviewใน release PR
- CI build ใช้ least-privilege token, isolated runner และไม่ expose production secret
- Release registry ต้องเก็บ SBOM, vulnerability result, image digest และ provenance attestation
- Production deploy ยอมรับเฉพาะ signed digest จาก approved workflow; admission policy fail closed
- Signing/attestation key ใช้ keyless workload identity หรือ organization KMS—not developer key

Environment gates: image build/scan, approved severity SLA/exceptions, digest selection,
registry signature verification และ provenance attestation ยังต้องรันใน CI/registry จริง
