# Dependency, Model and License Inventory

สถานะ: `LOCAL_IMAGE_SCAN_VERIFIED — RELEASE_REMEDIATION/SIGNING_PENDING`
Version: `phase5-v1.1`

Runtime Python dependencies ถูก direct-pin ใน `requirements.txt`; security tooling แยกใน
`requirements-security.txt` เพื่อไม่ขยาย production image ทุก release ต้องสร้าง CycloneDX
SBOM จาก resolver inputs เดียวกับ image, รัน vulnerability audit และให้ Security triage CVE
ตาม exploitability/data exposure—not suppress ทั้ง package หรือ severity ทั้งนี้ repository
ยังไม่มี fully resolved, platform-specific transitive lock จึงเป็น High-priority reproducibility
backlog ก่อน production release

Local Phase 5 audit รอบ 2026-08-22 พบ GitPython 3.1.55 และ image tooling
pip 26.1.2/setuptools 82.0.1; remediation pin เป็น GitPython 3.1.58, pip 26.2 และ
setuptools 83.0.0 โดยไม่มี vulnerability suppression

Local image verification รอบ 2026-08-24 ใช้ image ID
`sha256:f9ccda03a11b20fb2c7a45279906f4feed4598abfccc5f2ac9a5c7d35aa0e54c`
และ Trivy `v0.74.0` พบ 5 Critical, 29 High, 0 fixable Critical, 0 fixable High ใน
19 packages การลบ runtime `pip`/bundled `ensurepip` ลดจาก baseline 31 High/2 fixable
เหลือ 29 High/0 fixable โดยไม่ suppress finding ส่วน `python:3.11.15-slim-trixie`
candidate ให้ผลแย่กว่า (3 Critical, 52 High, 38 fixable High) จึงคง Bookworm digest ที่
review แล้วไว้และ block production ต่อจน upstream fixed image/package หรือ Security อนุมัติ
documented exception ตาม policy

Trivy สร้าง local image-level CycloneDX 1.7 ได้ 257 components และ 258 dependency records;
SBOM ชั่วคราวมี SHA-256
`4651548eee01b7011e29e064650c0266cf7ca383d2965f56261082bd71a10fff` และ raw report
ถูกลบหลังสรุป aggregate เพื่อไม่สะสมข้อมูล/พื้นที่ Local Syft `v1.51.0` attempt ไม่สำเร็จ
เพราะ host disk ไม่พอสำหรับ image archive และ extracted layers จึงยังต้อง verify
`anchore/sbom-action` job บน CI runner จริง ห้ามนับ static workflow test เป็น artifact proof

## Model/runtime items requiring license review

| Component | Identity | Declared license/source | Required release decision |
|---|---|---|---|
| BAAI bge-reranker-v2-m3 | Full commit SHA ใน config | Model card declares Apache-2.0 | Verify model files/card at pinned revision |
| BAAI bge-reranker-base | Full commit SHA ใน config | Model card declares MIT | Verify model files/card at pinned revision |
| Qdrant | Container `v1.18.3-unprivileged` + reviewed digest | Apache-2.0 project | Re-scan digest and retain notices |
| PyThaiNLP | Python direct pin | Apache-2.0 code | Review each optional corpus/data license separately |
| OpenAI models/API | Configured model and provider terms | Commercial service terms | Legal/DPA/data-region approval; not an OSS license |

Python transitive licenses ให้ดึงจาก generated SBOM และ package metadata แล้ว review
`UNKNOWN`, custom, copyleft และ dual-license entries โดย Legal/Open Source Program Office
ก่อน release; metadata เป็นหลักฐานเริ่มต้น ไม่แทน LICENSE file ของ distribution

## Image integrity and release policy

- Base, Qdrant และ observability images ใน Compose ถูก pin nonzero digest แล้ว; release PR
  ต้อง re-scan digest ใหม่ก่อนอนุมัติ
- CI build ใช้ least-privilege token, isolated runner และไม่ expose production secret
- Release registry ต้องเก็บ SBOM, vulnerability result, image digest และ provenance attestation
- Production deploy ยอมรับเฉพาะ signed digest จาก approved workflow; admission policy fail closed
- Signing/attestation key ใช้ keyless workload identity หรือ organization KMS—not developer key

Environment gates: new container CI job, approved severity SLA/exceptions, registry signature
verification และ provenance attestation ยังต้องรันใน CI/registry จริง Current local image build,
least-privilege runtime, health endpoints, Trivy scan และ fallback CycloneDX evidence ผ่านแล้ว
แต่ unresolved Critical findings ทำให้ release gate ยัง fail closed
