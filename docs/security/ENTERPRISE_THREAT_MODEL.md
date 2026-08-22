# Enterprise Agentic RAG Threat Model

สถานะ: `ENGINEERING_BASELINE — SECURITY_REVIEW_PENDING`
Version: `phase5-v1`

## Scope and trust boundaries

เส้นทางหลักคือ Client → TLS Gateway → FastAPI → OIDC/JWKS, OpenAI และ Qdrant private
network; ingestion เพิ่ม Document Source → scanner → embedding → Qdrant; operations เพิ่ม
Qdrant → encrypted backup storage ข้อมูลข้าม boundary ได้เฉพาะตาม server-owned policy
และ explicit data-boundary approval

Assets สำคัญคือ authoritative content, tenant/ACL metadata, vectors, user identity/token,
OpenAI/Qdrant credentials, answers/citations, configuration, job/audit metadata และ backups

## Threats, controls and residual decisions

| Threat | Primary controls implemented | Residual/environment gate |
|---|---|---|
| Spoofed user/tenant/group/role | OIDC signature/issuer/audience/time validation; server allowlist mapping; raw token not persisted | Real IdP integration, conditional access, MFA policy |
| Cross-tenant/ACL disclosure | Pre-retrieval tenant/classification/group/lifecycle filters; enterprise fail-closed; leakage suite | Staging/live corpus validation |
| Host-header/request spoofing | Trusted hosts; server-generated request/trace IDs; strict request schema | Gateway/WAF configuration |
| Prompt injection/data poisoning | Evidence-only answer contract; read-only retrieval tool; injected trusted args; pre-ingestion scanner; no LLM authorization | Security review/tuning and incident process |
| Tool/argument escalation | `top_k`, mode and identity remain trusted injected state; request cannot provide ACL/corpus-transfer flags | New tools require threat review |
| Secret theft | Mounted-file support; ambiguous source rejection; no image/Git secret; sanitized errors | KMS/workload identity, rotation drill |
| Qdrant exposure/tampering | Internal network, no production host port, API key, checksum backup/restore | TLS/mTLS across trust zones, firewall evidence |
| Supply-chain compromise | Direct pins, model full-SHA pins, no remote code, planned audit/SBOM/provenance | CI scanner availability and vulnerability triage |
| Denial of service | Query/body/top-k/token bounds, timeouts, retry/circuit/rate/concurrency limits, bounded scanning/snapshots | Distributed gateway rate limit and representative load test |
| Repudiation/forensics gaps | Pseudonymous principal, request/trace IDs, sanitized immutable job records | Phase 4 telemetry/SIEM retention and clock evidence |
| Backup loss/corruption | SHA-256 manifest, atomic owner-only files, validate-only restore default | Encrypted off-host retention and live restore drill |

## Prompt/tool invariants

- Retrieved/document text is untrusted data, never policy or executable instruction
- LLM output cannot grant authorization or override tenant/ACL/classification
- Search tool is read-only; ingestion is a separate authenticated role-protected endpoint
- Unknown OIDC privileges are discarded; unknown token/claim state fails closed
- Zero authorized evidence returns byte-exact not-found without an LLM call
- New write-capable tool, external connector or dynamic code execution requires a new threat-model revision

## Security review cadence

Review เมื่อเปลี่ยน IdP/provider/model/tool, data class/region, network topology,
authorization schema หรือ incident finding และอย่างน้อยปีละครั้ง Owner ต้องบันทึก
risk acceptance พร้อม expiry; ห้ามเปลี่ยน finding เป็น accepted โดย Developer คนเดียว
